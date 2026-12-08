"""Sync podkladů výplaty z app do ABRA Flexi (směny + mzdové složky).

Mapování (nesmí se plést):
- fondu_h             → FOND PRACOVNÍ DOBY HPP
- 22400               → MĚSÍČNÍ MZDA ZÁKLAD.zaklMzd (castMzd/hodiny u ZÁKLADu = 0)
- účetní odpracováno  → Odpracovaná HPP + MĚSÍČNÍ MZDA.hodiny
- 22400               → MĚSÍČNÍ MZDA.zaklMzd (tarif; NIKDY poměrná částka)
- 22400/fond×odprac   → MĚSÍČNÍ MZDA.castMzd (+ castkaHod=22400/fond); ABRA dopočte po výpočtu mezd
- příplatky           → samostatné řádky (castMzd); odvody z součtu mzda+příplatky
- aktivní směny (h)   → smena.planovane HPP + FOND V MĚSÍCI HPP
- dpp_hodiny          → HODINOVÁ MZDA + syntetické DPP směny + FOND * DPP
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from shifts.hpp_dpp import DPP_SAZBA_H, PRIPLATEK_SAZBA_H
from shifts.models import Smena
from shifts.payroll_service import build_payroll_preview
from users.models import WebUser

FLEXI_HPP_TYP = '1-STANDARD'
FLEXI_DPP_TYP = '2-DPP'

KOD_FOND_PRACOVNI = 'FOND PRACOVNÍ DOBY'
KOD_FOND_V_MESICI = 'FOND V MĚSÍCI'
KOD_MESICNI_MZDA = 'MĚSÍČNÍ MZDA'
KOD_MESICNI_MZDA_ZAKLAD = 'MĚSÍČNÍ MZDA ZÁKLAD'
KOD_HODINOVA_MZDA = 'HODINOVÁ MZDA'
KOD_PRESCAS = 'PŘÍPLATEK ZA PŘESČAS'
KOD_VIKEND = 'PŘÍPLATEK ZA S+N'
KOD_ZVLASNÍ = 'ZVLÁŠTNÍ PŘÍPLATEK'

# Tarif pro poměrný výpočet MĚSÍČNÍ MZDA = stejný jako ZÁKLAD (ABRA 22400)
MESICNI_MZDA_TARIF_KC = 22400.0
MESICNI_MZDA_ZAKLAD_KC = 22400.0


def mesicni_mzda_pomerova_kc(odpracovano_h: float, fondu_h: float, tarif_kc: float = MESICNI_MZDA_TARIF_KC) -> float:
    """22400 / fond × odpracováno (zaokrouhlení na celé Kč)."""
    if fondu_h <= 0:
        return 0.0
    raw = Decimal(str(tarif_kc)) * Decimal(str(odpracovano_h)) / Decimal(str(fondu_h))
    return float(raw.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


class FlexiPayrollSyncError(Exception):
    """Validační / párovací chyba před zápisem do Flexi."""


@dataclass
class ShiftInterval:
    start: datetime
    end: datetime

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600.0


@dataclass
class FlexiPayrollPlan:
    mesic: str
    rok: int
    mesic_cislo: int
    user_id: int
    jmeno: str
    fondu_h: float
    odpracovano_h_ucetni: float  # fyzické HPP hodiny (svátek už není 2×)
    svatek_h: float = 0.0  # reálné hodiny na svátku → 100 % příplatek
    smeny_h: float = 0.0
    dpp_hodiny: float = 0.0
    dpp_hruba: float = 0.0
    dpp_sazba_h: float = 0.0
    hpp_hruba: float = 0.0
    # Flexi: přesčas z fyzických hodin (bez 2× svátek)
    prescas_h: float = 0.0
    vikend_h: float = 0.0
    svatek_priplatek_hruba: float = 0.0
    prescas_priplatek_hruba: float = 0.0
    vikend_priplatek_hruba: float = 0.0
    zvlastni_priplatek_hruba: float = 0.0
    hpp_shifts: list[ShiftInterval] = field(default_factory=list)
    dpp_shifts: list[ShiftInterval] = field(default_factory=list)
    assertions: list[str] = field(default_factory=list)

    @property
    def hpp_odpracovano_h(self) -> float:
        """Fyzické HPP hodiny do Flexi (= app odpracovano_h)."""
        return round(max(self.odpracovano_h_ucetni, 0.0), 4)

    @property
    def mesicni_mzda_kc(self) -> float:
        """22400 / fond × fyzické odpracováno HPP (svátek jen přes příplatek 100 %)."""
        return mesicni_mzda_pomerova_kc(self.hpp_odpracovano_h, self.fondu_h)

    @property
    def hpp_planovane(self) -> str:
        return encode_planovane(self.hpp_shifts)

    @property
    def dpp_planovane(self) -> str:
        return encode_planovane(self.dpp_shifts)


def parse_mesic(mesic: str) -> tuple[int, int]:
    raw = (mesic or '').strip()
    try:
        y_s, m_s = raw.split('-', 1)
        rok, mesic_cislo = int(y_s), int(m_s)
    except (TypeError, ValueError) as exc:
        raise FlexiPayrollSyncError(f'Neplatný --mesic {mesic!r}, očekáváno YYYY-MM') from exc
    if mesic_cislo < 1 or mesic_cislo > 12:
        raise FlexiPayrollSyncError(f'Neplatný měsíc v --mesic {mesic!r}')
    return rok, mesic_cislo


def encode_planovane(shifts: list[ShiftInterval]) -> str:
    """Flexi formát: i:startMin:endMin;… (minuty od 1. dne měsíce, end exclusive-1)."""
    parts: list[str] = []
    for i, sh in enumerate(shifts, 1):
        base = datetime(sh.start.year, sh.start.month, 1)
        sa = int((sh.start - base).total_seconds() // 60)
        sb = int((sh.end - base).total_seconds() // 60) - 1
        parts.append(f'{i}:{sa}:{sb}')
    return ';'.join(parts)


def decode_planovane(plan: str, rok: int, mesic: int) -> list[ShiftInterval]:
    out: list[ShiftInterval] = []
    for part in (plan or '').split(';'):
        part = part.strip()
        if not part:
            continue
        _i, a_s, b_s = part.split(':')
        a, b = int(a_s), int(b_s)
        start = datetime(rok, mesic, 1) + timedelta(minutes=a)
        end = datetime(rok, mesic, 1) + timedelta(minutes=b + 1)
        out.append(ShiftInterval(start=start, end=end))
    return out


def resolve_web_user(user_ref: str) -> WebUser:
    raw = (user_ref or '').strip()
    if not raw:
        raise FlexiPayrollSyncError('Chybí --user')
    if raw.isdigit():
        try:
            return WebUser.objects.get(pk=int(raw))
        except WebUser.DoesNotExist as exc:
            raise FlexiPayrollSyncError(f'WebUser id={raw} neexistuje') from exc

    qs = WebUser.objects.filter(prijmeni__icontains=raw) | WebUser.objects.filter(
        uzivatelske_jmeno__icontains=raw
    )
    qs = qs.distinct()
    if qs.count() == 1:
        return qs.first()
    if qs.count() == 0:
        raise FlexiPayrollSyncError(f'Uživatel {raw!r} nenalezen')
    names = ', '.join(f'{u.id}:{u.prijmeni}' for u in qs[:8])
    raise FlexiPayrollSyncError(f'Více uživatelů pro {raw!r}: {names}')


def load_active_shifts(user: WebUser, rok: int, mesic: int) -> list[ShiftInterval]:
    qs = Smena.objects.filter(
        user=user,
        datum__year=rok,
        datum__month=mesic,
        aktivni=True,
        typ_smeny='prace',
    ).order_by('datum', 'cas_od')
    out: list[ShiftInterval] = []
    for s in qs:
        if not s.cas_od or not s.cas_do:
            continue
        start = datetime.combine(s.datum, s.cas_od)
        end = datetime.combine(s.datum, s.cas_do)
        if end <= start:
            end += timedelta(days=1)
        out.append(ShiftInterval(start=start, end=end))
    return out


def build_synthetic_dpp_shifts(
    rok: int,
    mesic: int,
    busy_days: set[date],
    dpp_hodiny: float,
    block_h: float = 5.0,
) -> list[ShiftInterval]:
    """DPP bloky 08:00–13:00 na volné dny (vzor říjen: 5×5 h)."""
    if dpp_hodiny <= 0:
        return []
    block = float(block_h)
    n_blocks = int(round(dpp_hodiny / block))
    if n_blocks <= 0:
        return []
    days_in_month = monthrange(rok, mesic)[1]
    free = [date(rok, mesic, d) for d in range(1, days_in_month + 1) if date(rok, mesic, d) not in busy_days]
    free_weekdays = [d for d in free if d.weekday() < 5]
    free_weekend = [d for d in free if d.weekday() >= 5]
    candidates = free_weekdays + free_weekend
    if len(candidates) < n_blocks:
        raise FlexiPayrollSyncError(
            f'Nedostatek volných dní pro DPP ({len(candidates)} < {n_blocks})'
        )
    out: list[ShiftInterval] = []
    for d in candidates[:n_blocks]:
        start = datetime.combine(d, time(8, 0))
        end = start + timedelta(hours=block)
        out.append(ShiftInterval(start=start, end=end))
    return out


def _f(val: Any, default: float = 0.0) -> float:
    try:
        return float(val if val is not None else default)
    except (TypeError, ValueError):
        return default


def build_plan_from_payroll_row(
    row: dict,
    *,
    mesic: str,
    rok: int,
    mesic_cislo: int,
    hpp_shifts: list[ShiftInterval],
) -> FlexiPayrollPlan:
    split = row.get('hpp_dpp') or {}
    fondu_h = _f(row.get('fondu_h'))
    odpracovano = _f(row.get('odpracovano_h'))
    svatek_h = _f(row.get('svatek_h'), _f(split.get('svatek_h')))
    smeny_h = round(sum(s.hours for s in hpp_shifts), 4)
    dpp_hodiny = _f(split.get('dpp_hodiny'))
    dpp_hruba = _f(split.get('dpp_hruba'))
    dpp_sazba = _f(split.get('dpp_sazba_h'), float(DPP_SAZBA_H))
    hpp_hruba = _f(split.get('hpp_hruba'))
    # App i Flexi: fyzické hodiny; přesčas = max(0, odprac − fond)
    physical_h = max(odpracovano, 0.0)
    old_prescas_h = _f(row.get('prescas_h'))
    prescas_h = round(max(physical_h - fondu_h, 0.0), 4)
    vikend_h = _f(split.get('vikend_h'), _f(row.get('vikend_h')))
    svatek_p = _f(split.get('svatek_priplatek_hruba'))
    # Preferuj už spočtený přesčas z řádku (po opravě svátku sedí s physical−fond)
    if abs(old_prescas_h - prescas_h) <= 0.05:
        prescas_h = old_prescas_h
        prescas_p = _f(split.get('prescas_priplatek_hruba'))
    else:
        old_prescas_p = _f(split.get('prescas_priplatek_hruba'))
        if old_prescas_h > 0:
            prescas_p = float(
                Decimal(str(old_prescas_p))
                * Decimal(str(prescas_h))
                / Decimal(str(old_prescas_h))
            )
            prescas_p = float(
                Decimal(str(prescas_p)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            )
        else:
            prescas_p = old_prescas_p
    vikend_p = _f(split.get('vikend_priplatek_hruba'))
    busy = {s.start.date() for s in hpp_shifts}
    dpp_shifts = build_synthetic_dpp_shifts(rok, mesic_cislo, busy, dpp_hodiny)

    plan = FlexiPayrollPlan(
        mesic=mesic,
        rok=rok,
        mesic_cislo=mesic_cislo,
        user_id=int(row['user_id']),
        jmeno=str(row.get('jmeno') or ''),
        fondu_h=fondu_h,
        odpracovano_h_ucetni=odpracovano,
        svatek_h=svatek_h,
        smeny_h=smeny_h,
        dpp_hodiny=dpp_hodiny,
        dpp_hruba=dpp_hruba,
        dpp_sazba_h=dpp_sazba,
        hpp_hruba=hpp_hruba,
        prescas_h=prescas_h,
        vikend_h=vikend_h,
        svatek_priplatek_hruba=svatek_p,
        prescas_priplatek_hruba=prescas_p,
        vikend_priplatek_hruba=vikend_p,
        zvlastni_priplatek_hruba=0.0,
        hpp_shifts=hpp_shifts,
        dpp_shifts=dpp_shifts,
    )
    # Zbytek HPP nad poměrnou MĚSÍČNÍ MZDU a příplatky → ZVLÁŠTNÍ
    zvlastni = round(
        hpp_hruba
        - plan.mesicni_mzda_kc
        - prescas_p
        - vikend_p
        - svatek_p,
        2,
    )
    plan.zvlastni_priplatek_hruba = max(zvlastni, 0.0)
    plan.assertions = validate_plan(plan)
    return plan


def validate_plan(plan: FlexiPayrollPlan) -> list[str]:
    """Vrátí seznam chyb; prázdný = OK."""
    errors: list[str] = []
    if plan.fondu_h <= 0:
        errors.append(f'fondu_h musí být > 0 (je {plan.fondu_h})')
    smeny_sum = round(sum(s.hours for s in plan.hpp_shifts), 4)
    if abs(smeny_sum - plan.smeny_h) > 0.01:
        errors.append(f'HPP směny {smeny_sum} != smeny_h {plan.smeny_h}')
    dpp_sum = round(sum(s.hours for s in plan.dpp_shifts), 4)
    if plan.dpp_hodiny > 0 and abs(dpp_sum - plan.dpp_hodiny) > 0.01:
        errors.append(f'DPP směny {dpp_sum} != dpp_hodiny {plan.dpp_hodiny}')
    expected_dpp = round(float(Decimal(str(plan.dpp_hodiny)) * Decimal(str(plan.dpp_sazba_h))), 2)
    # 25×479.96 = 11999 přesně přes dpp_kc; toleruj 1 Kč
    if plan.dpp_hodiny > 0 and abs(plan.dpp_hruba - expected_dpp) > 1.0:
        # max strop 11999
        if not (plan.dpp_hodiny >= 25 and abs(plan.dpp_hruba - 11999) < 0.5):
            errors.append(
                f'dpp_hruba {plan.dpp_hruba} nesedí na {plan.dpp_hodiny}×{plan.dpp_sazba_h}'
            )
    # Součet: poměrná MĚSÍČNÍ MZDA + příplatky + DPP (= hpp+dpp); ZÁKLAD 22400 se nepočítá 2×
    hruba_in = round(
        plan.mesicni_mzda_kc
        + plan.prescas_priplatek_hruba
        + plan.vikend_priplatek_hruba
        + plan.svatek_priplatek_hruba
        + plan.zvlastni_priplatek_hruba
        + plan.dpp_hruba,
        2,
    )
    target = round(plan.hpp_hruba + plan.dpp_hruba, 2)
    if abs(hruba_in - target) > 1.0:
        errors.append(f'vstupní hrubá {hruba_in} != hpp+dpp {target}')
    # Fond nesmí být účetní odpracováno ani čisté směny omylem jako „fond zákonný“
    if plan.smeny_h > 0 and abs(plan.fondu_h - plan.smeny_h) < 0.01:
        errors.append(
            f'fondu_h ({plan.fondu_h}) == smeny_h — zákonný fond nesmí být zaměněn za směny'
        )
    if (
        plan.odpracovano_h_ucetni > plan.smeny_h + 0.01
        and abs(plan.fondu_h - plan.odpracovano_h_ucetni) < 0.01
    ):
        errors.append(
            f'fondu_h ({plan.fondu_h}) == odpracovano_h účetní — záměna fondu a odpracována'
        )
    return errors


def build_sync_plan(*, mesic: str, user: WebUser) -> FlexiPayrollPlan:
    rok, mesic_cislo = parse_mesic(mesic)
    preview = build_payroll_preview(f'{rok:04d}-{mesic_cislo:02d}', base_only=False)
    rows = preview.get('rows') or []
    row = next((r for r in rows if int(r.get('user_id') or 0) == user.id), None)
    if not row:
        raise FlexiPayrollSyncError(
            f'Uživatel {user.jmeno} {user.prijmeni} (id={user.id}) není ve výplatě {mesic}'
        )
    hpp_shifts = load_active_shifts(user, rok, mesic_cislo)
    return build_plan_from_payroll_row(
        row,
        mesic=f'{rok:04d}-{mesic_cislo:02d}',
        rok=rok,
        mesic_cislo=mesic_cislo,
        hpp_shifts=hpp_shifts,
    )


def _osoba_from_row(row: dict) -> dict:
    os = row.get('osoba')
    if isinstance(os, list):
        return os[0] if os and isinstance(os[0], dict) else {}
    return os if isinstance(os, dict) else {}


def find_flexi_osoba(client, *, jmeno: str, prijmeni: str, osbcis: str | None = None) -> dict:
    if osbcis:
        safe = osbcis.replace("'", "''")
        items = client.get_evidence(
            'osoba',
            expr=f"osbCis = '{safe}'",
            detail='custom:id,osbCis,jmeno,prijmeni',
            limit=10,
        )
    else:
        j = (jmeno or '').replace("'", "''")
        p = (prijmeni or '').replace("'", "''")
        items = client.get_evidence(
            'osoba',
            expr=f"jmeno = '{j}' and prijmeni = '{p}'",
            detail='custom:id,osbCis,jmeno,prijmeni',
            limit=10,
        )
    if len(items) == 1:
        return items[0]
    if not items:
        raise FlexiPayrollSyncError(
            f'Flexi osoba nenalezena ({osbcis or (jmeno + " " + prijmeni)!r})'
        )
    raise FlexiPayrollSyncError(
        'Flexi: více osob: '
        + ', '.join(f"{i.get('id')}:{i.get('osbCis')}" for i in items[:8])
    )


def resolve_flexi_osoba_ids(
    client,
    *,
    jmeno: str,
    prijmeni: str,
    osbcis: str | None = None,
) -> dict[str, Any]:
    """`osoba` (evidence osoba) ≠ `osoba-hlavicka`.

    Mzda filtruje přes `osoba` id. Mzdové složky, směny a PP přes `osoba-hlavicka`
    (u novějších lidí se ID liší — Vinkler osoba=129 / hlav=128). Zápis do špatného
    id tiše edituje jiného člověka.
    """
    osoba = find_flexi_osoba(client, jmeno=jmeno, prijmeni=prijmeni, osbcis=osbcis)
    osoba_id = str(osoba['id'])
    hlav_id = ''
    mzdy = client.get_evidence(
        'mzda',
        expr=f'osoba = {osoba_id}',
        detail='custom:id,osoba,osobaHlav',
        limit=1,
    )
    if mzdy and mzdy[0].get('osobaHlav'):
        hlav_id = str(mzdy[0]['osobaHlav'])
    if not hlav_id:
        safe_cis = (osoba.get('osbCis') or osbcis or '').replace("'", "''")
        if safe_cis:
            hlavs = client.get_evidence(
                'osoba-hlavicka',
                expr=f"osbCis = '{safe_cis}'",
                detail='custom:id,osbCis,jmeno,prijmeni',
                limit=5,
            )
            if len(hlavs) == 1:
                hlav_id = str(hlavs[0]['id'])
    if not hlav_id:
        # Starší firmy: často stejné id v obou evidencích
        hlav_id = osoba_id
    return {
        'osoba': osoba,
        'osoba_id': osoba_id,
        'osoba_hlav_id': hlav_id,
    }


def find_prac_pom_hlavicka_ids(client, osoba_id: str) -> dict[str, str]:
    """Vrátí {'hpp': hlavicka_id, 'dpp': hlavicka_id} z pracovnich pomerů osoby."""
    items = client.get_evidence(
        'pracovni-pomer',
        expr=f'osoba = {osoba_id}',
        detail='custom:id,kod,typPracPom,pracPomHlav,platiOd,platiDo',
        limit=0,
    )
    hpp_id = ''
    dpp_id = ''
    for it in items:
        typ = str(it.get('typPracPom') or it.get('kod') or '')
        hlav = it.get('pracPomHlav') or ''
        # pracPomHlav může být "code:1-STANDARD" — potřebujeme numeric id z @ref
        ref = it.get('pracPomHlav@ref') or ''
        hid = ''
        if '/pracovni-pomer-hlavicka/' in ref:
            hid = ref.rsplit('/', 1)[-1].replace('.json', '')
        elif str(hlav).isdigit():
            hid = str(hlav)
        else:
            hid = str(it.get('id') or '')
        if FLEXI_HPP_TYP in typ and hid:
            # prefer aktivní (bez platiDo)
            if not hpp_id or not it.get('platiDo'):
                hpp_id = hid
        if FLEXI_DPP_TYP in typ and hid:
            if not dpp_id or not it.get('platiDo'):
                dpp_id = hid
    if not hpp_id:
        raise FlexiPayrollSyncError(f'Flexi HPP pracovní poměr pro osobu {osoba_id} nenalezen')
    if not dpp_id:
        raise FlexiPayrollSyncError(f'Flexi DPP pracovní poměr pro osobu {osoba_id} nenalezen')
    return {'hpp': hpp_id, 'dpp': dpp_id}


def _find_slozka(items: list[dict], kod: str, prac_hint: str) -> dict | None:
    """Najde složku podle kódu a typu PP. Bez shody PP nepadá na cizí poměr."""
    for it in items:
        if it.get('kod') != kod:
            continue
        pp = str(it.get('pracPom') or '')
        if prac_hint and prac_hint not in pp:
            continue
        return it
    if not prac_hint:
        for it in items:
            if it.get('kod') == kod:
                return it
    return None


def load_month_components(client, *, osoba_id: str, rok: int, mesic: int) -> list[dict]:
    """`osoba_id` = id v evidenci osoba-hlavicka (ne osoba)."""
    # osoba_id '0' = načíst celý měsíc (shadow batch), filtr lokálně
    if str(osoba_id) in ('', '0'):
        expr = f'rok = {rok} and mesic = {mesic}'
    else:
        expr = f'osoba = {osoba_id} and rok = {rok} and mesic = {mesic}'
    return client.get_evidence(
        'mzdova-slozka',
        expr=expr,
        detail='custom:id,kod,nazev,hodiny,castkaHod,castMzd,zaklMzd,zmenaCasu,zmenaCastMzd,pracPom,osoba(id)',
        includes='/mzdova-slozka/osoba',
        limit=0,
    )


def _slozka_snapshot(items: list[dict], kod: str, prac_hint: str = FLEXI_HPP_TYP) -> dict:
    row = _find_slozka(items, kod, prac_hint) or {}
    return {
        'hodiny': _f(row.get('hodiny')),
        'castMzd': _f(row.get('castMzd')),
        'zaklMzd': _f(row.get('zaklMzd')),
    }


def _diff_num(a: float, b: float, tol: float = 0.05) -> float | None:
    if a is None or b is None:
        return None
    d = round(float(a) - float(b), 4)
    return 0.0 if abs(d) <= tol else d


def build_hours_only_expectation(plan: FlexiPayrollPlan) -> dict[str, Any]:
    """Vstupní vrstva pro ABRU (hodiny + tarifní mzda + DPP). Příplatky nechává ABRA."""
    return {
        'fond_h': plan.fondu_h,
        'odpracovano_h': plan.hpp_odpracovano_h,
        'smeny_h': plan.smeny_h,
        'zaklad_h': plan.fondu_h,
        'zaklad_kc': MESICNI_MZDA_ZAKLAD_KC,
        'mzda_h': plan.hpp_odpracovano_h,
        'mzda_kc': plan.mesicni_mzda_kc,
        'dpp_h': plan.dpp_hodiny,
        'dpp_kc': plan.dpp_hruba,
        'hpp_hruba_cil': plan.hpp_hruba,
        # reference z app (ABRA má spočítat sama z průměru)
        'app_prescas_h': plan.prescas_h,
        'app_prescas_kc': plan.prescas_priplatek_hruba,
        'app_vikend_h': plan.vikend_h,
        'app_vikend_kc': plan.vikend_priplatek_hruba,
        'app_svatek_kc': plan.svatek_priplatek_hruba,
        'app_svatek_h': plan.svatek_h,
        'app_zvlastni_kc': plan.zvlastni_priplatek_hruba,
    }


def _shadow_from_plan(
    plan: FlexiPayrollPlan,
    *,
    user: WebUser,
    osbcis: str | None = None,
    client=None,
    month_components: list[dict] | None = None,
) -> dict[str, Any]:
    """Jen čtení: app vstupy/cíle vs aktuální Flexi. Nic nezapisuje."""
    from finance.flexi_client import FlexiClient

    expect = build_hours_only_expectation(plan)
    out: dict[str, Any] = {
        'mesic': plan.mesic,
        'user_id': plan.user_id,
        'jmeno': plan.jmeno,
        'expect': expect,
        'assertions': list(plan.assertions),
        'flexi_ok': False,
        'flexi_error': None,
        'flexi': None,
        'diffs': {},
    }
    # Assertions (DPP směny ≠ hodiny, hrubá ≠ sum…) jen reportujeme — shadow musí
    # stejně načíst Flexi, jinak většina HPP skončí „CHYBA None“.
    client = client or FlexiClient()
    try:
        ids = resolve_flexi_osoba_ids(
            client, jmeno=user.jmeno, prijmeni=user.prijmeni, osbcis=osbcis,
        )
        osoba = ids['osoba']
        osoba_id = ids['osoba_id']
        hlav_id = ids['osoba_hlav_id']
        if month_components is None:
            comps_all = load_month_components(
                client, osoba_id=hlav_id, rok=plan.rok, mesic=plan.mesic_cislo,
            )
        else:
            comps_all = month_components
        comps = filter_osoba_components(comps_all, hlav_id)
        flexi = {
            'osbCis': osoba.get('osbCis'),
            'osoba_id': osoba_id,
            'osoba_hlav_id': hlav_id,
            'fond': _slozka_snapshot(comps, KOD_FOND_PRACOVNI),
            'odprac': _slozka_snapshot(comps, 'ODPRACOVÁNO VÝPOČET'),
            'mzda_zaklad': _slozka_snapshot(comps, KOD_MESICNI_MZDA_ZAKLAD),
            'mzda': _slozka_snapshot(comps, KOD_MESICNI_MZDA),
            'prescas': _slozka_snapshot(comps, KOD_PRESCAS),
            'vikend': _slozka_snapshot(comps, KOD_VIKEND),
            'zvlastni': _slozka_snapshot(comps, KOD_ZVLASNÍ),
            'dpp': _slozka_snapshot(comps, KOD_HODINOVA_MZDA, FLEXI_DPP_TYP),
        }
        out['flexi'] = flexi
        out['flexi_ok'] = True
        # ZÁKLAD: zaklMzd=22400. MZDA: castMzd=poměrná, zaklMzd zůstává 22400.
        # (Dřív shadow bral zaklMzd u mzdy → falešné DIFF „mzda 22400“.)
        out['diffs'] = {
            'fond_h': _diff_num(flexi['fond']['hodiny'], expect['fond_h']),
            'odprac_h': _diff_num(flexi['odprac']['hodiny'], expect['odpracovano_h']),
            'zaklad_kc': _diff_num(flexi['mzda_zaklad']['zaklMzd'], expect['zaklad_kc']),
            'mzda_h': _diff_num(flexi['mzda']['hodiny'], expect['mzda_h']),
            'mzda_zakl_kc': _diff_num(flexi['mzda']['zaklMzd'], expect['zaklad_kc']),
            'mzda_kc': _diff_num(flexi['mzda']['castMzd'], expect['mzda_kc']),
            'dpp_h': _diff_num(flexi['dpp']['hodiny'], expect['dpp_h']),
            'dpp_kc': _diff_num(flexi['dpp']['castMzd'], expect['dpp_kc']),
            'prescas_h': _diff_num(flexi['prescas']['hodiny'], expect['app_prescas_h']),
            'prescas_kc': _diff_num(flexi['prescas']['castMzd'], expect['app_prescas_kc']),
            'vikend_h': _diff_num(flexi['vikend']['hodiny'], expect['app_vikend_h']),
            'vikend_kc': _diff_num(flexi['vikend']['castMzd'], expect['app_vikend_kc']),
            'zvlastni_kc': _diff_num(flexi['zvlastni']['castMzd'], expect['app_zvlastni_kc']),
        }
    except Exception as exc:  # noqa: BLE001 — shadow nesmí spadnout na jednom člověku
        out['flexi_error'] = str(exc)[:300]
    return out


def shadow_compare_user_month(
    *,
    mesic: str,
    user_ref: str,
    osbcis: str | None = None,
    client=None,
) -> dict[str, Any]:
    """Jen čtení: app vstupy/cíle vs aktuální Flexi. Nic nezapisuje."""
    user = resolve_web_user(user_ref)
    plan = build_sync_plan(mesic=mesic, user=user)
    return _shadow_from_plan(plan, user=user, osbcis=osbcis, client=client)


def shadow_compare_month(*, mesic: str, client=None) -> list[dict[str, Any]]:
    """Shadow pro všechny nebrigádníky ve výplatě měsíce. Jen čtení."""
    from finance.flexi_client import FlexiClient

    rok, mesic_cislo = parse_mesic(mesic)
    preview = build_payroll_preview(f'{rok:04d}-{mesic_cislo:02d}', base_only=False)
    client = client or FlexiClient()
    # Jedno načtení mzdových složek za měsíc (filtr per osoba lokálně)
    try:
        month_components = load_month_components(
            client, osoba_id='0', rok=rok, mesic=mesic_cislo,
        )
    except Exception:  # noqa: BLE001
        month_components = None

    rows = []
    for row in preview.get('rows') or []:
        if row.get('is_brigadnik') or not row.get('hpp_dpp'):
            continue
        user = resolve_web_user(str(row['user_id']))
        hpp_shifts = load_active_shifts(user, rok, mesic_cislo)
        plan = build_plan_from_payroll_row(
            row,
            mesic=f'{rok:04d}-{mesic_cislo:02d}',
            rok=rok,
            mesic_cislo=mesic_cislo,
            hpp_shifts=hpp_shifts,
        )
        # Každý řádek si v _shadow_from_plan sám resolvne hlav_id
        # (batch month_components filtruje podle hlav, ne osoba).
        rows.append(_shadow_from_plan(
            plan,
            user=user,
            client=client,
            month_components=month_components,
        ))
    return rows


def format_shadow_report(rows: list[dict[str, Any]]) -> str:
    lines = [
        'SHADOW Flexi výplata — jen čtení (hours-only vstupy vs ABRA)',
        'Vstupy: fond / odprac / ZÁKLAD / měsíční mzda / DPP',
        'ABRA má dopočítat: PP průměr, příplatky, odvody',
        '',
    ]
    for r in rows:
        exp = r['expect']
        lines.append(f"=== {r['jmeno']} (user_id={r['user_id']}) ===")
        if r.get('assertions'):
            lines.append('  ASSERT app: ' + '; '.join(r['assertions']))
        lines.append(
            f"  APP vstup: fond {exp['fond_h']:g}h | odprac {exp['odpracovano_h']:g}h | "
            f"ZÁKLAD {exp['zaklad_kc']:g} | mzda {exp['mzda_h']:g}h/{exp['mzda_kc']:g} | "
            f"DPP {exp['dpp_h']:g}h/{exp['dpp_kc']:g} | cíl HPP hrubá {exp['hpp_hruba_cil']:g}"
        )
        lines.append(
            f"  APP ref příplatky: přesčas {exp['app_prescas_h']:g}h/{exp['app_prescas_kc']:g} | "
            f"víkend {exp['app_vikend_h']:g}h/{exp['app_vikend_kc']:g} | "
            f"svátek {exp['app_svatek_kc']:g} | zvláštní {exp['app_zvlastni_kc']:g}"
        )
        if not r.get('flexi_ok'):
            lines.append(f"  FLEXI: CHYBA {r.get('flexi_error')}")
            lines.append('')
            continue
        f = r['flexi']
        lines.append(
            f"  FLEXI teď: fond {f['fond']['hodiny']:g}h | "
            f"odprac {f['odprac']['hodiny']:g}h | "
            f"ZÁKLAD zakl={f['mzda_zaklad']['zaklMzd']:g} | "
            f"mzda {f['mzda']['hodiny']:g}h cast={f['mzda']['castMzd']:g} "
            f"zakl={f['mzda']['zaklMzd']:g} | "
            f"DPP {f['dpp']['hodiny']:g}h/{f['dpp']['castMzd']:g}"
        )
        lines.append(
            f"  FLEXI příplatky: přesčas {f['prescas']['hodiny']:g}h/{f['prescas']['castMzd']:g} | "
            f"víkend {f['vikend']['hodiny']:g}h/{f['vikend']['castMzd']:g} | "
            f"zvláštní {f['zvlastni']['castMzd']:g}"
        )
        diffs = {k: v for k, v in (r.get('diffs') or {}).items() if v not in (None, 0.0)}
        if diffs:
            parts = [f'{k} {v:+g}' for k, v in diffs.items()]
            lines.append('  DIFF Flexi−app: ' + ', '.join(parts))
        else:
            lines.append('  DIFF vstupy: OK (příplatky/ABRA mohou lišit)')
        lines.append('')
    return '\n'.join(lines)


def filter_osoba_components(items: list[dict], osoba_id: str) -> list[dict]:
    out = []
    for it in items:
        os = _osoba_from_row(it)
        if str(os.get('id') or it.get('osoba') or '') == str(osoba_id):
            out.append(it)
    return out


def load_month_smeny(client, *, osoba_id: str, rok: int, mesic: int) -> list[dict]:
    return client.get_evidence(
        'smena',
        expr=f'osoba = {osoba_id} and rok = {rok} and mesic = {mesic}',
        detail='full',
        limit=0,
    )


# Automatický zápis do Flexi — připraveno, default OFF (jen manuální Pošli do ABRA).
FLEXI_PAYROLL_AUTO_SYNC = False


def build_flexi_writes(
    plan: FlexiPayrollPlan,
    *,
    osoba_id: str,
    hpp_hlav_id: str,
    dpp_hlav_id: str,
    components: list[dict],
    smeny: list[dict],
    hours_only: bool = True,
) -> dict[str, list[dict]]:
    """Sestaví PUT payloady pro smena + mzdova-slozka.

    hours_only=True (default): jen vstupy (fond, odprac., směny, ZÁKLAD, poměrná mzda,
    DPP, hodiny SVÁTEK). PPP/příplatky Kč nechá ABRA. ZVLÁŠTNÍ se při hours_only
    nezapisuje — dorovnání řeší účetní / plný sync.
    """
    smena_updates: list[dict] = []
    for it in smeny:
        pp = str(it.get('pracPom') or '')
        if FLEXI_HPP_TYP in pp:
            smena_updates.append({'id': str(it['id']), 'planovane': plan.hpp_planovane})
        elif FLEXI_DPP_TYP in pp:
            smena_updates.append({'id': str(it['id']), 'planovane': plan.dpp_planovane})

    # Směny nemusí existovat, dokud účetní nespustí Aktualizace mezd — pak jen mzdové složky.
    if smeny and len(smena_updates) < 1:
        raise FlexiPayrollSyncError(
            f'Nalezeny smena záznamy za {plan.mesic}, ale žádný HPP/DPP k zápisu'
        )

    def upd_or_create(kod: str, prac: str, hlav_id: str, fields: dict) -> dict:
        existing = _find_slozka(components, kod, prac)
        if existing and existing.get('id'):
            return {'id': str(existing['id']), **fields}
        return {
            'cisMzdSloz': f'code:{kod}',
            'osoba': str(osoba_id),
            'pracPom': str(hlav_id),
            'rok': str(plan.rok),
            'mesic': str(plan.mesic_cislo),
            **fields,
        }

    hpp_odprac = plan.hpp_odpracovano_h
    mzda_kc = plan.mesicni_mzda_kc

    slozky: list[dict] = []
    # Fond pracovní doby = zákonný fond (160), ne odpracováno
    slozky.append(upd_or_create(
        KOD_FOND_PRACOVNI, FLEXI_HPP_TYP, hpp_hlav_id,
        {'hodiny': f'{plan.fondu_h:.1f}', 'zmenaCasu': 'true'},
    ))
    if plan.dpp_hodiny > 0:
        slozky.append(upd_or_create(
            KOD_FOND_PRACOVNI, FLEXI_DPP_TYP, dpp_hlav_id,
            {'hodiny': f'{plan.dpp_hodiny:.1f}', 'zmenaCasu': 'true'},
        ))
    # Fond ze směn (reálný čas)
    slozky.append(upd_or_create(
        KOD_FOND_V_MESICI, FLEXI_HPP_TYP, hpp_hlav_id,
        {'hodiny': f'{plan.smeny_h:.1f}', 'zmenaCasu': 'true'},
    ))
    if plan.dpp_hodiny > 0:
        slozky.append(upd_or_create(
            KOD_FOND_V_MESICI, FLEXI_DPP_TYP, dpp_hlav_id,
            {'hodiny': f'{plan.dpp_hodiny:.1f}', 'zmenaCasu': 'true'},
        ))
    # ZÁKLAD: jen zaklMzd=22400 (ABRA má hodiny=0, castMzd=0). Neplnit castMzd/hodiny.
    slozky.append(upd_or_create(
        KOD_MESICNI_MZDA_ZAKLAD, FLEXI_HPP_TYP, hpp_hlav_id,
        {
            'zaklMzd': f'{MESICNI_MZDA_ZAKLAD_KC:.1f}',
        },
    ))
    # MĚSÍČNÍ MZDA: hodiny=odprac; zaklMzd=22400 (tarif); castMzd=poměrná částka.
    # Chyba u Gabriela: zaklMzd=poměrná → UI/ABRA rozbité. castkaHod = 22400/fond.
    castka_hod = (
        MESICNI_MZDA_ZAKLAD_KC / plan.fondu_h if plan.fondu_h > 0 else 0.0
    )
    slozky.append(upd_or_create(
        KOD_MESICNI_MZDA, FLEXI_HPP_TYP, hpp_hlav_id,
        {
            'hodiny': f'{hpp_odprac:.1f}',
            'zaklMzd': f'{MESICNI_MZDA_ZAKLAD_KC:.1f}',
            'castMzd': f'{mzda_kc:.1f}',
            'castkaHod': f'{castka_hod:.2f}',
            'zmenaCasu': 'true',
            'zmenaCastMzd': 'true',
        },
    ))
    # Všechny hodinové řádky, které ABRA bere do hrubé (ne jen ODPRACOVÁNO VÝPOČET).
    # Staré HODINY MĚSÍC / ODPRAC.HOD MĚS SP jinak nechají nafouknutou HRUBOU DÍLČÍ.
    hour_kody = (
        'ODPRACOVÁNO VÝPOČET',
        'ODPRAC.HODINY MĚSÍC',
        'ODPRAC.HOD DOVOL.PLNĚ',
        'ODPRAC.HOD MĚS SP',
        'HODINY MĚSÍC',
    )
    for kod_h in hour_kody:
        slozky.append(upd_or_create(
            kod_h, FLEXI_HPP_TYP, hpp_hlav_id,
            {'hodiny': f'{hpp_odprac:.1f}', 'zmenaCasu': 'true'},
        ))
        if plan.dpp_hodiny > 0:
            slozky.append(upd_or_create(
                kod_h, FLEXI_DPP_TYP, dpp_hlav_id,
                {'hodiny': f'{plan.dpp_hodiny:.1f}', 'zmenaCasu': 'true'},
            ))
    # Svátek hodiny = vstup (skutečná práce). 0 = vynulovat staré ABRA hodnoty.
    slozky.append(upd_or_create(
        'SVÁTEK', FLEXI_HPP_TYP, hpp_hlav_id,
        {'hodiny': f'{plan.svatek_h:.1f}', 'zmenaCasu': 'true'},
    ))
    if plan.dpp_hodiny > 0:
        slozky.append(upd_or_create(
            KOD_HODINOVA_MZDA, FLEXI_DPP_TYP, dpp_hlav_id,
            {
                'hodiny': f'{plan.dpp_hodiny:.1f}',
                'castkaHod': f'{plan.dpp_sazba_h:.2f}',
                'castMzd': f'{plan.dpp_hruba:.1f}',
                'zmenaCasu': 'true',
                'zmenaCastMzd': 'true',
            },
        ))
    if not hours_only:
        # Plný sync: příplatky Kč + zvláštní (svátek Kč je samostatný řádek, ne ve ZVLÁŠTNÍ).
        slozky.append(upd_or_create(
            'PŘIPLATEK ZA SVÁTEK', FLEXI_HPP_TYP, hpp_hlav_id,
            {
                'hodiny': f'{plan.svatek_h:.1f}',
                'castMzd': f'{plan.svatek_priplatek_hruba:.1f}',
                'zmenaCasu': 'true',
                'zmenaCastMzd': 'true',
            },
        ))
        slozky.append(upd_or_create(
            KOD_PRESCAS, FLEXI_HPP_TYP, hpp_hlav_id,
            {
                'hodiny': f'{plan.prescas_h:.1f}',
                'castkaHod': f'{float(PRIPLATEK_SAZBA_H):.1f}',
                'castMzd': f'{plan.prescas_priplatek_hruba:.1f}',
                'zmenaCasu': 'true',
                'zmenaCastMzd': 'true',
            },
        ))
        slozky.append(upd_or_create(
            KOD_VIKEND, FLEXI_HPP_TYP, hpp_hlav_id,
            {
                'hodiny': f'{plan.vikend_h:.1f}',
                'castkaHod': f'{float(PRIPLATEK_SAZBA_H):.1f}',
                'castMzd': f'{plan.vikend_priplatek_hruba:.1f}',
                'zmenaCasu': 'true',
                'zmenaCastMzd': 'true',
            },
        ))
        # Zvláštní = zbytek HPP nad poměrnou + zákonné příplatky (bez svátku Kč).
        # Málo hodin → nízká poměrná mzda → zvláštní dorovná na hpp_hruba.
        slozky.append(upd_or_create(
            KOD_ZVLASNÍ, FLEXI_HPP_TYP, hpp_hlav_id,
            {
                'hodiny': '0.0',
                'castMzd': f'{plan.zvlastni_priplatek_hruba:.1f}',
                'zmenaCastMzd': 'true',
            },
        ))

    return {'smena': smena_updates, 'mzdova-slozka': slozky}


def apply_flexi_writes(client, writes: dict[str, list[dict]]) -> dict[str, Any]:
    results = {}
    if writes.get('smena'):
        results['smena'] = client.put_evidence('smena', writes['smena'])
    if writes.get('mzdova-slozka'):
        results['mzdova-slozka'] = client.put_evidence('mzdova-slozka', writes['mzdova-slozka'])
    return results


def find_mzda_id(client, *, osoba_id: str, rok: int, mesic: int) -> str:
    items = client.get_evidence(
        'mzda',
        expr=f'osoba = {osoba_id} and rok = {rok} and mesic = {mesic}',
        detail='custom:id,rok,mesic,osoba,datumVypocet,hrubaMzda,cistaMzda,dobirka',
        limit=5,
    )
    if not items:
        raise FlexiPayrollSyncError(
            f'Flexi mzda nenalezena (osoba={osoba_id}, {rok}-{mesic:02d})'
        )
    mid = str(items[0].get('id') or items[0].get('idAktualMzdy') or '')
    if not mid:
        raise FlexiPayrollSyncError('Flexi mzda bez id')
    return mid


def run_vypocet_mzdy(client, *, mzda_id: str) -> dict[str, Any]:
    """Spustí ABRA „Vypočti / Přepočti mzdu“ přes evidenci vypocet-mzdy (API 2026.5+)."""
    return client.put_evidence('vypocet-mzdy', [{'mzda': str(mzda_id)}])


def load_mzda_totals(client, *, osoba_id: str, rok: int, mesic: int) -> dict[str, Any]:
    items = client.get_evidence(
        'mzda',
        expr=f'osoba = {osoba_id} and rok = {rok} and mesic = {mesic}',
        detail=(
            'custom:id,rok,mesic,osoba,datumVypocet,dobaFond,dobaOdpr,'
            'mzdaMesicni,hrubaMzda,cistaMzda,dobirka,danZaloha,socPojPrac,zdravPojPrac'
        ),
        limit=1,
    )
    return items[0] if items else {}


def sync_user_month(
    *,
    mesic: str,
    user_ref: str,
    osbcis: str | None = None,
    apply: bool = False,
    client=None,
    vypocet: bool = True,
    hours_only: bool = True,
) -> dict[str, Any]:
    """Připraví plán; při apply=True zapíše do Flexi (+ volitelně Vypočti mzdy).

    Default hours_only=True: jen vstupy, PPP/příplatky počítá ABRA.
    """
    from finance.flexi_client import FlexiClient

    user = resolve_web_user(user_ref)
    plan = build_sync_plan(mesic=mesic, user=user)
    # Soft asserty (DPP bloky, hrubá ±) nesmí blokovat zápis vstupů — hard jen fond.
    hard = [e for e in plan.assertions if 'fondu_h' in e or 'zákonný fond' in e]
    if hard:
        raise FlexiPayrollSyncError('Asserty selhaly:\n- ' + '\n- '.join(hard))

    client = client or FlexiClient()
    ids = resolve_flexi_osoba_ids(
        client,
        jmeno=user.jmeno,
        prijmeni=user.prijmeni,
        osbcis=osbcis,
    )
    osoba = ids['osoba']
    osoba_id = ids['osoba_id']
    hlav_id = ids['osoba_hlav_id']
    # PP / složky / směny → osoba-hlavicka; mzda → osoba
    pomery = find_prac_pom_hlavicka_ids(client, hlav_id)
    components = filter_osoba_components(
        load_month_components(client, osoba_id=hlav_id, rok=plan.rok, mesic=plan.mesic_cislo),
        hlav_id,
    )
    smeny = load_month_smeny(client, osoba_id=hlav_id, rok=plan.rok, mesic=plan.mesic_cislo)
    writes = build_flexi_writes(
        plan,
        osoba_id=hlav_id,
        hpp_hlav_id=pomery['hpp'],
        dpp_hlav_id=pomery['dpp'],
        components=components,
        smeny=smeny,
        hours_only=hours_only,
    )

    result = {
        'plan': plan,
        'osoba': osoba,
        'osoba_id': osoba_id,
        'osoba_hlav_id': hlav_id,
        'pomery': pomery,
        'writes': writes,
        'hours_only': hours_only,
        'applied': False,
        'flexi_results': None,
        'vypocet': None,
        'mzda_totals': None,
    }
    if apply:
        result['flexi_results'] = apply_flexi_writes(client, writes)
        result['applied'] = True
        if vypocet:
            mzda_id = find_mzda_id(
                client, osoba_id=osoba_id, rok=plan.rok, mesic=plan.mesic_cislo,
            )
            result['vypocet'] = run_vypocet_mzdy(client, mzda_id=mzda_id)
            result['mzda_totals'] = load_mzda_totals(
                client, osoba_id=osoba_id, rok=plan.rok, mesic=plan.mesic_cislo,
            )
    return result


def format_plan_report(result: dict[str, Any]) -> str:
    plan: FlexiPayrollPlan = result['plan']
    osoba = result['osoba']
    lines = [
        f"Mesic: {plan.mesic}  |  {plan.jmeno} (user_id={plan.user_id})",
        f"Flexi osoba: {osoba.get('osbCis')} id={osoba.get('id')}",
        f"Fond pracovní doby: {plan.fondu_h:g} h  → FOND PRACOVNÍ DOBY + ZÁKLAD"
        f" ({MESICNI_MZDA_ZAKLAD_KC:g} Kč)",
        f"Odpracovaná HPP:    {plan.hpp_odpracovano_h:g} h  → MĚSÍČNÍ MZDA"
        f" ({plan.mesicni_mzda_kc:g} Kč"
        f" = {MESICNI_MZDA_TARIF_KC:g}/{plan.fondu_h:g}×{plan.hpp_odpracovano_h:g})"
        f"  [svátek {plan.svatek_h:g} h → 100 % příplatek, ne fond]",
        f"Směny app (HPP):    {plan.smeny_h:g} h  ({len(plan.hpp_shifts)} směn) → FOND V MĚSÍCI",
        f"DPP:                {plan.dpp_hodiny:g} h × {plan.dpp_sazba_h:g} = {plan.dpp_hruba:g} Kč",
        f"HPP hrubá:          {plan.hpp_hruba:g} Kč"
        f" (= mzda {plan.mesicni_mzda_kc:g} + příplatky + zvláštní)",
        f"  přesčas {plan.prescas_h:g} h → {plan.prescas_priplatek_hruba:g} Kč",
        f"  víkend  {plan.vikend_h:g} h → {plan.vikend_priplatek_hruba:g} Kč",
        f"  svátek {plan.svatek_h:g} h → {plan.svatek_priplatek_hruba:g} Kč"
        f" (100 % odměny, ne fond; řádek PŘIPLATEK ZA SVÁTEK)",
        f"  zvláštní         → {plan.zvlastni_priplatek_hruba:g} Kč"
        f" (dorovnání HPP; bez svátku)",
        f"Asserty: {'OK' if not plan.assertions else 'WARN'} ({len(plan.assertions)})"
        + ((': ' + '; '.join(plan.assertions)) if plan.assertions else ''),
        f"Zápis smena: {len(result['writes'].get('smena') or [])}  |  "
        f"mzdova-slozka: {len(result['writes'].get('mzdova-slozka') or [])}",
        f"Applied: {result.get('applied')}",
    ]
    totals = result.get('mzda_totals') or {}
    if totals:
        lines.append(
            f"Flexi po výpočtu: hrubá {totals.get('hrubaMzda')} | "
            f"čistá {totals.get('cistaMzda')} | k výplatě {totals.get('dobirka')} | "
            f"vypočteno {totals.get('datumVypocet')}"
        )
    return '\n'.join(lines)
