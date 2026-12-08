"""Předkontace banky a pokladny z účetního manuálu.

Default je jen návrh. Zápis do Flexi jen po ručním potvrzení a jen u pohybu,
který ještě nemá protiúčet / není plně spárovaný.
"""
from __future__ import annotations

import logging
import re
from decimal import Decimal

from django.db.models import Q

from .flexi_client import FlexiClient, FlexiError
from .models import NakladPolozka, is_bank_zdroj
from .secrets import get_flexi_config, is_flexi_sync_enabled
from .ucetni_pravidla import bez_diakritiky

logger = logging.getLogger(__name__)

# Účty z manuálu (Peníze – banka / pokladna).
COMGATE = '315920'
GLOBAL_PAYMENTS = '315800'
KASHUNG = '365040'
VYKUPKA = '504200'
CODARUINA_PREVOD = '261222'
VKLAD_POKLADNA = '261001'
PREVED_POKLADNY = '261444'
STORNO = '311001'

CESKE_DPH = '40-41'
CESKE_KH = 'B.2-3. AUTO'
EU_DPH = '03-04, 43-44'
EU_KH = 'A.2'
SPOTREBA_MD = '501'
REPRE_MD = '513'
ZBOZI_MD = '504001'


def _text(polozka: NakladPolozka) -> str:
    return bez_diakritiky(' '.join(
        part for part in (polozka.popis, polozka.zprava, polozka.protiucet, polozka.vs)
        if part
    ))


def klasifikuj_pohyb(polozka: NakladPolozka) -> dict:
    """Návrh předkontace. Nezapisuje."""
    folded = _text(polozka)
    zdroj = polozka.zdroj or ''
    evidence = 'pokladni-pohyb' if zdroj == NakladPolozka.ZDROJ_SYMPLIO_POKLADNA else 'banka'

    if 'comgate' in folded or re.search(r'\bcz\d{4,}', folded):
        return _navrh(
            kod='comgate',
            evidence=evidence,
            proti_ucet=COMGATE,
            popis='Comgate – platební brána',
            duvod='Manuál: Comgate / CZxxxxx → 315920. Párovat na vydané FA.',
        )
    if 'global payment' in folded or 'globalpayments' in folded or re.search(r'\bgp\b', folded):
        return _navrh(
            kod='global_payments',
            evidence=evidence,
            proti_ucet=GLOBAL_PAYMENTS,
            popis='Global payments – platební karty',
            duvod='Manuál: Global payments → 315800.',
        )
    if 'kashung' in folded:
        return _navrh(
            kod='kashung',
            evidence=evidence,
            proti_ucet=KASHUNG,
            popis='Kashung',
            duvod='Manuál: Kashung → 365040.',
        )
    if 'vykupka' in folded or (re.search(r'\bvykup', folded) and 'uhrad' in folded):
        return _navrh(
            kod='vykupka',
            evidence=evidence,
            proti_ucet=VYKUPKA,
            popis='Výkupka',
            duvod='Manuál: Výkupka → 504200.',
        )
    if 'codaruina' in folded and not any(w in folded for w in ('splatka', 'uver', 'najem')):
        return _navrh(
            kod='codaruina_prevod',
            evidence=evidence,
            proti_ucet=CODARUINA_PREVOD,
            popis='Převod mezi účty',
            duvod='Manuál: Codaruina = převod mezi účty → 261222.',
            interni=True,
        )
    if 'vklad' in folded and ('ucet' in folded or 'poklad' in folded):
        return _navrh(
            kod='vklad_pokladna',
            evidence=evidence,
            proti_ucet=VKLAD_POKLADNA,
            popis='Vklad pokladnou / vklad na účet',
            duvod='Manuál: Vklad pokladnou → 261001.',
            interni=True,
        )
    if 'odvod' in folded and 'poklad' in folded:
        return _navrh(
            kod='odvod_pokladna',
            evidence=evidence,
            proti_ucet=PREVED_POKLADNY,
            popis='Odvod do hlavní pokladny',
            duvod='Manuál: odvod do pokladny → 261444.',
            interni=True,
        )
    if 'prevod' in folded and 'poklad' in folded:
        return _navrh(
            kod='prevod_pokladen',
            evidence=evidence,
            proti_ucet=PREVED_POKLADNY,
            popis='Převod mezi pokladnami',
            duvod='Manuál: převody mezi pokladnami → 261444.',
            interni=True,
        )
    if 'storno' in folded:
        return _navrh(
            kod='storno',
            evidence=evidence,
            proti_ucet=STORNO,
            popis='Storno',
            duvod='Manuál: storno → 311001.',
        )

    if zdroj == NakladPolozka.ZDROJ_SYMPLIO_POKLADNA:
        if 'repre' in folded:
            return _navrh(
                kod='pokladna_repre',
                evidence=evidence,
                proti_ucet=REPRE_MD,
                popis='Reprezentace',
                duvod='Manuál pokladna: Repre 513, DPH 0, KH 0.',
                clen_dph='0',
                clen_kh='0',
            )
        if any(w in folded for w in ('spotreb', 'hygien', 'cistic', 'kancelarsk')):
            return _navrh(
                kod='pokladna_spotreba',
                evidence=evidence,
                proti_ucet=SPOTREBA_MD,
                popis='Spotřeba',
                duvod='Manuál pokladna: Spotřeba 501, DPH 40-41, KH B.2-3.AUTO.',
                clen_dph=CESKE_DPH,
                clen_kh=CESKE_KH,
            )
        if any(w in folded for w in (' eu', 'eu ', 'partner', 'polsko', ' pl ')):
            return _navrh(
                kod='pokladna_eu',
                evidence=evidence,
                proti_ucet=ZBOZI_MD,
                popis='Zboží EU',
                duvod='Manuál pokladna: Zboží EU 504001, DPH 03-04/43-44, KH A.2.',
                clen_dph=EU_DPH,
                clen_kh=EU_KH,
            )
        if any(w in folded for w in ('zbozi', 'servis', 'dil', 'dily')):
            return _navrh(
                kod='pokladna_tuz',
                evidence=evidence,
                proti_ucet=ZBOZI_MD,
                popis='Zboží tuzemské',
                duvod='Manuál pokladna: Zboží TUZEMSKÉ 504001, DPH 40-41, KH B.2-3.AUTO.',
                clen_dph=CESKE_DPH,
                clen_kh=CESKE_KH,
            )

    return {
        'akce': 'clovek',
        'kod': '',
        'evidence': evidence,
        'proti_ucet': '',
        'clen_dph': '',
        'clen_kh': '',
        'popis': '',
        'duvod': 'Žádné pravidlo z manuálu. Nechat člověku.',
        'lze_navrhnout': False,
        'interni': False,
        'flexi_fields': None,
    }


def _navrh(
    *,
    kod: str,
    evidence: str,
    proti_ucet: str,
    popis: str,
    duvod: str,
    clen_dph: str = '',
    clen_kh: str = '',
    interni: bool = False,
) -> dict:
    fields = {'protiUcet': f'code:{proti_ucet}'}
    if clen_dph:
        fields['clenDph'] = f'code:{clen_dph}'
    if clen_kh:
        fields['clenKonVykDph'] = f'code:{clen_kh}'
    return {
        'akce': 'navrh',
        'kod': kod,
        'evidence': evidence,
        'proti_ucet': proti_ucet,
        'clen_dph': clen_dph,
        'clen_kh': clen_kh,
        'popis': popis,
        'duvod': duvod,
        'lze_navrhnout': True,
        'interni': interni,
        'flexi_fields': fields,
    }


def qs_neuplne_pohyby(*, rok: int | None = None, mesic: int | None = None):
    """
    Pohyby, které ještě nejsou plně hotové:
    - neignorované
    - banka/pokladna
    - bez spárované faktury, nebo nezařazené
    """
    qs = NakladPolozka.objects.filter(
        ignorovat=False,
    ).filter(
        Q(zdroj=NakladPolozka.ZDROJ_FIO)
        | Q(zdroj=NakladPolozka.ZDROJ_RAIFFEISEN)
        | Q(zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA)
    ).filter(
        Q(stav=NakladPolozka.STAV_NEZARAZENO)
        | Q(doklad__isnull=True)
        | Q(doklad__flexi_id='')
        | Q(doklad__stav__in=(
            'ceka_na_ocr', 'ke_kontrole', 'nova', 'schvaleno',
        ))
    )
    if rok:
        qs = qs.filter(rok=rok)
    if mesic:
        qs = qs.filter(mesic=mesic)
    return qs.select_related('doklad').order_by('-datum', '-id')


def serialize_navrh(polozka: NakladPolozka, navrh: dict | None = None) -> dict:
    navrh = navrh or klasifikuj_pohyb(polozka)
    return {
        'polozka_id': polozka.id,
        'datum': polozka.datum.isoformat(),
        'zdroj': polozka.zdroj,
        'castka': str(polozka.castka),
        'popis': polozka.popis,
        'zprava': (polozka.zprava or '')[:200],
        'vs': polozka.vs or '',
        'protiucet_banky': polozka.protiucet or '',
        'stav': polozka.stav,
        'doklad_id': polozka.doklad_id,
        'doklad_flexi_id': (polozka.doklad.flexi_id if polozka.doklad_id else '') or '',
        'navrh': navrh,
    }


def seznam_navrhu(*, rok: int | None = None, mesic: int | None = None, limit: int = 50) -> list[dict]:
    rows = []
    for polozka in qs_neuplne_pohyby(rok=rok, mesic=mesic)[: max(1, min(limit, 200))]:
        navrh = klasifikuj_pohyb(polozka)
        if not navrh.get('lze_navrhnout'):
            continue
        rows.append(serialize_navrh(polozka, navrh))
    return rows


def _castka_flexi(value) -> Decimal | None:
    if value in (None, ''):
        return None
    try:
        return abs(Decimal(str(value).replace(',', '.').replace(' ', '')))
    except Exception:
        return None


def _hledani_vyrazy(polozka: NakladPolozka, evidence: str) -> list[str]:
    """Filtry jen pro čtení Flexi. Pořadí: VS, pak popis."""
    from .flexi_client import flexi_filter_expr
    from .flexi_sync import _symplio_poznamka_for_flexi

    exprs: list[str] = []
    vs = (polozka.vs or '').strip()
    if vs and re.fullmatch(r'\d{4,}', vs):
        exprs.append(f"varSym eq '{vs.replace(chr(39), chr(39) + chr(39))}'")
    popis = (polozka.popis or '').strip()
    if evidence == 'pokladni-pohyb':
        popis = _symplio_poznamka_for_flexi(popis)
    if popis:
        like = flexi_filter_expr('popis', popis[:120], 'like_words')
        if like:
            exprs.append(f"({like}) and datVyst eq '{polozka.datum.isoformat()}'")
        safe = popis.replace("'", "''")[:80]
        if safe:
            exprs.append(f"popis like '{safe}' and datVyst eq '{polozka.datum.isoformat()}'")
    return exprs


def najdi_flexi_pohyb(client: FlexiClient, polozka: NakladPolozka, navrh: dict) -> dict:
    """
    Najde existující pohyb ve Flexi. Nic nemění.
    Vrací {ok, candidates, matched, duvod}.
    """
    evidence = navrh.get('evidence') or 'banka'
    detail = 'custom:id,kod,popis,varSym,sumCelkem,protiUcet,typUcOp,datVyst'
    candidates: list[dict] = []
    seen_ids: set[str] = set()

    for expr in _hledani_vyrazy(polozka, evidence):
        try:
            found = client.get_evidence(evidence, expr=expr, detail=detail, limit=5)
        except FlexiError as exc:
            return {'ok': False, 'error': exc.message, 'candidates': [], 'matched': None}
        for row in found:
            rid = str(row.get('id') or '')
            if rid and rid in seen_ids:
                continue
            if rid:
                seen_ids.add(rid)
            candidates.append(row)
        if candidates:
            break

    # Odfiltruj už plně zaúčtované (mají protiúčet shodný s návrhem).
    cil = navrh.get('proti_ucet') or ''
    neuplne = []
    for row in candidates:
        current = str(row.get('protiUcet') or '')
        code = current.split(':')[-1] if current else ''
        if code and cil and code == cil:
            continue  # už sedí – netýkat se
        neuplne.append(row)

    if len(neuplne) == 1:
        return {
            'ok': True,
            'matched': neuplne[0],
            'candidates': neuplne,
            'duvod': 'Jedna neúplná shoda ve Flexi.',
        }
    if not neuplne and candidates:
        return {
            'ok': False,
            'matched': None,
            'candidates': candidates[:5],
            'duvod': 'Ve Flexi už má protiúčet podle návrhu. Nic neměnit.',
            'uz_hotovo': True,
        }
    if not neuplne:
        return {
            'ok': False,
            'matched': None,
            'candidates': [],
            'duvod': 'Ve Flexi nenalezen pohyb. Jen lokální návrh.',
        }
    return {
        'ok': False,
        'matched': None,
        'candidates': neuplne[:5],
        'duvod': f'Vícenásobná shoda ({len(neuplne)}). Ruční výběr.',
    }


def _shadow_stav(flexi: dict, navrh: dict) -> str:
    if not navrh.get('lze_navrhnout'):
        return 'bez_navrhu'
    if flexi.get('skipped'):
        return 'flexi_vypnuto'
    if flexi.get('error'):
        return 'flexi_chyba'
    if flexi.get('uz_hotovo'):
        return 'uz_hotovo'
    if flexi.get('ok') and flexi.get('matched'):
        return 'lze_zapsat'
    if flexi.get('candidates'):
        return 'vice_shod'
    return 'nenalezeno'


def shadow_report(*, rok: int | None = None, mesic: int | None = None, limit: int = 40) -> dict:
    """
    Hromadný shadow test: návrh + čtení Flexi, žádný zápis.
    Výsledek je checklist: co už sedí, co by šlo zapsat, co potřebuje člověka.
    """
    souhrn = {
        'uz_hotovo': 0,
        'lze_zapsat': 0,
        'vice_shod': 0,
        'nenalezeno': 0,
        'flexi_chyba': 0,
        'flexi_vypnuto': 0,
        'bez_navrhu': 0,
    }
    items = []
    client = None
    if is_flexi_sync_enabled():
        try:
            client = FlexiClient(get_flexi_config())
        except FlexiError:
            client = None

    for polozka in qs_neuplne_pohyby(rok=rok, mesic=mesic)[: max(1, min(limit, 100))]:
        navrh = klasifikuj_pohyb(polozka)
        if not navrh.get('lze_navrhnout'):
            continue
        row = serialize_navrh(polozka, navrh)
        if client is None:
            flexi = {'ok': False, 'skipped': True, 'duvod': 'Flexi nedostupné'}
        else:
            try:
                flexi = najdi_flexi_pohyb(client, polozka, navrh)
            except FlexiError as exc:
                flexi = {'ok': False, 'error': exc.message}
        stav = _shadow_stav(flexi, navrh)
        souhrn[stav] = souhrn.get(stav, 0) + 1
        matched = flexi.get('matched') if isinstance(flexi.get('matched'), dict) else None
        row['shadow'] = {
            'stav': stav,
            'duvod': flexi.get('duvod') or flexi.get('error') or '',
            'flexi_id': str(matched.get('id') or '') if matched else '',
            'flexi_protiUcet': str(matched.get('protiUcet') or '') if matched else '',
            'candidates': [
                {
                    'id': c.get('id'),
                    'kod': c.get('kod'),
                    'protiUcet': c.get('protiUcet'),
                    'popis': c.get('popis'),
                }
                for c in (flexi.get('candidates') or [])[:5]
            ],
            'lze_apply': stav == 'lze_zapsat',
        }
        items.append(row)

    return {
        'dry_run': True,
        'zapsano': False,
        'obdobi': {
            'rok': rok,
            'mesic': mesic,
        },
        'souhrn': souhrn,
        'pocet': len(items),
        'items': items,
    }


def dry_run_jeden(polozka_id: int, *, lookup_flexi: bool = True) -> dict:
    """Jeden reálný případ: návrh + volitelně čtení Flexi. Bez zápisu."""
    try:
        polozka = NakladPolozka.objects.select_related('doklad').get(pk=polozka_id)
    except NakladPolozka.DoesNotExist:
        return {'ok': False, 'error': 'Položka nenalezena'}

    if polozka.ignorovat:
        return {'ok': False, 'error': 'Položka je ignorovaná'}
    if not (
        is_bank_zdroj(polozka.zdroj)
        or polozka.zdroj == NakladPolozka.ZDROJ_SYMPLIO_POKLADNA
    ):
        return {'ok': False, 'error': 'Jen banka nebo pokladna'}

    navrh = klasifikuj_pohyb(polozka)
    payload = serialize_navrh(polozka, navrh)
    payload['ok'] = True
    payload['dry_run'] = True
    payload['zapsano'] = False

    if not navrh.get('lze_navrhnout'):
        payload['flexi'] = {'ok': False, 'duvod': navrh.get('duvod')}
        return payload

    if not lookup_flexi:
        payload['flexi'] = {'ok': False, 'skipped': True, 'duvod': 'Bez Flexi lookup'}
        return payload

    if not is_flexi_sync_enabled():
        payload['flexi'] = {'ok': False, 'skipped': True, 'duvod': 'Flexi sync vypnutý'}
        return payload

    try:
        client = FlexiClient(get_flexi_config())
        payload['flexi'] = najdi_flexi_pohyb(client, polozka, navrh)
    except FlexiError as exc:
        payload['flexi'] = {'ok': False, 'error': exc.message}
    return payload


def apply_jeden(polozka_id: int, *, flexi_id: str = '', user_id: int | None = None) -> dict:
    """
    Zapíše protiúčet na JEDEN existující Flexi pohyb.
    Podmínky: jednoznačná shoda nebo explicitní flexi_id, pohyb ještě nemá cílový protiúčet.
    """
    preview = dry_run_jeden(polozka_id, lookup_flexi=True)
    if not preview.get('ok'):
        return preview
    navrh = preview.get('navrh') or {}
    if not navrh.get('lze_navrhnout'):
        return {**preview, 'ok': False, 'error': navrh.get('duvod') or 'Nelze zapsat'}

    flexi = preview.get('flexi') or {}
    if flexi.get('uz_hotovo'):
        return {**preview, 'ok': False, 'error': 'Už zaúčtováno, nic neměnit', 'zapsano': False}

    target_id = (flexi_id or '').strip()
    matched = flexi.get('matched') if isinstance(flexi.get('matched'), dict) else None
    if not target_id and matched:
        target_id = str(matched.get('id') or '')
    if not target_id:
        return {
            **preview,
            'ok': False,
            'error': 'Chybí jednoznačný Flexi pohyb. Zadej flexi_id po ruční kontrole.',
            'zapsano': False,
        }

    fields = dict(navrh.get('flexi_fields') or {})
    if not fields:
        return {**preview, 'ok': False, 'error': 'Chybí pole pro Flexi', 'zapsano': False}

    # Bezpečnost: znovu načti cílový řádek a ověř, že ještě nemá cílový účet.
    try:
        client = FlexiClient(get_flexi_config())
        evidence = navrh.get('evidence') or 'banka'
        rows = client.get_evidence(
            evidence,
            expr=f"id eq '{target_id}'",
            detail='custom:id,kod,protiUcet,typUcOp,popis,varSym,sumCelkem',
            limit=1,
        )
        if not rows:
            return {**preview, 'ok': False, 'error': f'Flexi id {target_id} nenalezeno', 'zapsano': False}
        current = str(rows[0].get('protiUcet') or '')
        code = current.split(':')[-1] if current else ''
        if code and code == navrh.get('proti_ucet'):
            return {
                **preview,
                'ok': False,
                'error': 'Protiúčet už sedí. Nic neměnit.',
                'zapsano': False,
                'uz_hotovo': True,
            }
        client.update_record(evidence, target_id, fields)
    except FlexiError as exc:
        logger.warning('Flexi předkontace polozka=%s: %s', polozka_id, exc.message)
        return {**preview, 'ok': False, 'error': exc.message, 'zapsano': False}

    polozka = NakladPolozka.objects.get(pk=polozka_id)
    note = (polozka.poznamka_admin or '').strip()
    tag = f'prekontace:{navrh.get("kod")}->{navrh.get("proti_ucet")} flexi={target_id}'
    if tag not in note:
        polozka.poznamka_admin = f'{note}\n{tag}'.strip() if note else tag
        polozka.upravil_user_id = user_id
        polozka.save(update_fields=['poznamka_admin', 'upravil_user_id', 'upraveno'])

    return {
        **preview,
        'ok': True,
        'dry_run': False,
        'zapsano': True,
        'flexi_id': target_id,
        'zapsana_pole': fields,
        'duvod': f'Zapsán protiúčet {navrh.get("proti_ucet")} na Flexi {target_id}.',
    }
