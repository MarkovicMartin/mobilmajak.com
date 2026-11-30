"""Návrh přijaté faktury a zápis do Flexi až po potvrzení."""
from __future__ import annotations

import logging
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .flexi_client import FlexiClient, FlexiError
from .flexi_sync import _content_type_for
from .models import FinanceDoklad, NakladPolozka
from .secrets import get_flexi_config, get_ucetni_config, is_flexi_sync_enabled
from .ucetni_pravidla import bez_diakritiky, klasifikuj_prijatou

logger = logging.getLogger(__name__)


def _firma_z_nastaveni(doklad: FinanceDoklad, nastaveni: dict) -> dict | None:
    ico = re_ico(doklad.dodavatel_ico)
    nazev = bez_diakritiky(doklad.dodavatel_nazev)
    for raw in nastaveni.get('znami_dodavatele') or []:
        if not isinstance(raw, dict):
            continue
        cfg_ico = re_ico(raw.get('ico'))
        cfg_nazev = bez_diakritiky(str(raw.get('nazev') or ''))
        if ico and cfg_ico and ico == cfg_ico:
            return raw
        if nazev and cfg_nazev and cfg_nazev in nazev:
            return raw
    return None


def re_ico(value) -> str:
    return ''.join(ch for ch in str(value or '') if ch.isdigit())


def _historie(doklad: FinanceDoklad) -> FinanceDoklad | None:
    ico = re_ico(doklad.dodavatel_ico)
    nazev = (doklad.dodavatel_nazev or '').strip()
    qs = FinanceDoklad.objects.filter(stav=FinanceDoklad.STAV_ODESLANO_FLEXI)
    if doklad.pk:
        qs = qs.exclude(pk=doklad.pk)
    if ico:
        qs = qs.filter(dodavatel_ico=doklad.dodavatel_ico)
    elif nazev:
        qs = qs.filter(dodavatel_nazev__iexact=nazev)
    else:
        return None
    return qs.order_by('-id').first()


def _firma_z_historie(historie: FinanceDoklad | None) -> str:
    if not historie:
        return ''
    detail = historie.match_detail or {}
    zapis = detail.get('ucetni_zapis') or {}
    if isinstance(zapis, dict) and zapis.get('firma_kod'):
        return str(zapis['firma_kod']).strip()
    flexi = detail.get('flexi') or {}
    if isinstance(flexi, dict) and flexi.get('firma_kod'):
        return str(flexi['firma_kod']).strip()
    return ''


def _adresar_z_detailu(doklad: FinanceDoklad, ico: str) -> dict | None:
    detail = doklad.match_detail or {}
    cached = detail.get('flexi_adresar')
    if not isinstance(cached, dict):
        return None
    if re_ico(cached.get('ico')) != ico:
        return None
    return cached


def _vyber_firmu(rows: list, pocty_faktur: dict[str, int]) -> dict | None:
    """Jedna shoda, nebo z více ta, na kterou už jdou přijaté faktury."""
    platne = [row for row in rows if str(row.get('kod') or '').strip()]
    if len(platne) == 1:
        return platne[0]
    pouzite = [
        row for row in platne
        if pocty_faktur.get(str(row.get('kod') or '').strip(), 0) > 0
    ]
    if len(pouzite) == 1:
        return pouzite[0]
    return None


def najdi_firmu_ve_flexi(doklad: FinanceDoklad) -> dict | None:
    """Firma v adresáři Flexi se stejným IČ. Výsledek se uloží na doklad."""
    ico = re_ico(doklad.dodavatel_ico)
    if len(ico) != 8 or not is_flexi_sync_enabled():
        return None
    cached = _adresar_z_detailu(doklad, ico)
    if cached is not None and str(cached.get('kod') or '').strip():
        return cached
    if cached is not None and cached.get('pocet') == 0:
        return None
    try:
        client = FlexiClient(get_flexi_config())
        rows = client.find_adresar_by_ico(ico)
    except FlexiError:
        logger.warning('Flexi adresář IČ %s se nepodařilo načíst', ico)
        return None
    if not isinstance(rows, list):
        return None
    pocty: dict[str, int] = {}
    if len(rows) > 1:
        for row in rows:
            kod_radku = str(row.get('kod') or '').strip()
            if not kod_radku:
                continue
            safe = kod_radku.replace("'", "''")
            try:
                pocet = client.count_evidence('faktura-prijata', f"firma='code:{safe}'")
            except FlexiError:
                pocet = None
            pocty[kod_radku] = pocet or 0
    vybrana = _vyber_firmu(rows, pocty)
    kod = str((vybrana or {}).get('kod') or '').strip()
    nazev = str((vybrana or {}).get('nazev') or '').strip()
    detail = dict(doklad.match_detail or {})
    detail['flexi_adresar'] = {'ico': ico, 'kod': kod, 'nazev': nazev, 'pocet': len(rows)}
    doklad.match_detail = detail
    return detail['flexi_adresar'] if kod else None


def sestav_navrh(doklad: FinanceDoklad, *, firma_kod: str = '', popis: str = '') -> dict:
    nastaveni = get_ucetni_config()
    nalezeny = _firma_z_nastaveni(doklad, nastaveni)
    historie = _historie(doklad)
    znamy = bool(nalezeny or historie)
    kod = ''
    if isinstance(nalezeny, dict):
        kod = str(nalezeny.get('firma_kod') or '').strip()
    if not kod:
        kod = _firma_z_historie(historie)
    adresar = _adresar_z_detailu(doklad, re_ico(doklad.dodavatel_ico))
    if adresar and str(adresar.get('kod') or '').strip():
        znamy = True
        if not kod:
            kod = str(adresar['kod']).strip()
    if (firma_kod or '').strip() and znamy:
        kod = firma_kod.strip()
    ocr = ((doklad.ocr_raw or {}).get('extracted') or {}) if doklad.ocr_raw else {}
    dic = str(ocr.get('dic') or ocr.get('dodavatel_dic') or '')
    poznamka = doklad.naklad_polozka.popis if doklad.naklad_polozka_id else ''
    text_popisu = ' '.join(
        part for part in (poznamka, str(ocr.get('popis') or '')) if part
    )
    return klasifikuj_prijatou(
        dodavatel=doklad.dodavatel_nazev,
        ico=doklad.dodavatel_ico,
        dic=dic,
        popis=text_popisu,
        cislo=doklad.cislo_faktury,
        vs=doklad.vs,
        datum=doklad.datum_vystaveni.isoformat() if doklad.datum_vystaveni else '',
        splatnost=doklad.datum_splatnosti.isoformat() if doklad.datum_splatnosti else '',
        castka_bez_dph=doklad.castka_bez_dph,
        dph_castka=doklad.dph_castka,
        castka_celkem=doklad.castka_celkem,
        znamy=znamy,
        firma_kod=kod,
        typ_dokl=nastaveni.get('typ_dokl') or 'FAKTURA',
        prim_ucet=nastaveni.get('prim_ucet') or '321001',
        popis_override=popis,
        spotreba_druh=str((doklad.match_detail or {}).get('spotreba', {}).get('druh') or '')
        if isinstance((doklad.match_detail or {}).get('spotreba'), dict) else '',
        spotreba_potvrzena=bool(
            isinstance((doklad.match_detail or {}).get('spotreba'), dict)
            and (doklad.match_detail or {}).get('spotreba', {}).get('potvrzeno')
        ),
    )


def dopln_ucetni_navrh(doklad: FinanceDoklad) -> dict:
    najdi_firmu_ve_flexi(doklad)
    navrh = sestav_navrh(doklad)
    detail = dict(doklad.match_detail or {})
    detail['ucetni_navrh'] = navrh
    doklad.match_detail = detail
    return navrh


def stav_upominky(vs: str) -> dict:
    """Upomínka: systém jen řekne, jestli VS už je v pohybech. Platbu schvaluje p. Bajtek."""
    symbol = (vs or '').strip()
    if not symbol:
        return {
            'vs': '',
            'zaplaceno': False,
            'k_bajtkovi': True,
            'pohybu': 0,
            'duvod': 'Chybí variabilní symbol.',
        }
    pocet = NakladPolozka.objects.filter(vs=symbol, ignorovat=False).count()
    if pocet:
        return {
            'vs': symbol,
            'zaplaceno': True,
            'k_bajtkovi': False,
            'pohybu': pocet,
            'duvod': 'VS už je na účtu nebo v pokladně.',
        }
    return {
        'vs': symbol,
        'zaplaceno': False,
        'k_bajtkovi': True,
        'pohybu': 0,
        'duvod': 'VS není zaplacené. Probrat s p. Bajtkem. Systém platbu neschvaluje.',
    }


def _uloz_vysledek(doklad: FinanceDoklad, result: dict, *, schvalit: bool, user_id: int | None) -> None:
    detail = dict(doklad.match_detail or {})
    detail['flexi'] = result
    if result.get('firma_kod'):
        detail['ucetni_zapis'] = {
            'firma_kod': result['firma_kod'],
            'typ': (detail.get('ucetni_navrh') or {}).get('typ') or '',
        }
    doklad.match_detail = detail
    doklad.upraveno = timezone.now()
    fields = ['match_detail', 'upraveno']
    if result.get('flexi_id'):
        doklad.flexi_id = str(result['flexi_id'])[:32]
        fields.append('flexi_id')
    if schvalit and result.get('ok'):
        doklad.stav = FinanceDoklad.STAV_ODESLANO_FLEXI
        doklad.schvalil_user_id = user_id
        doklad.schvaleno = timezone.now()
        fields.extend(['stav', 'schvalil_user_id', 'schvaleno'])
    doklad.save(update_fields=fields)


def _priloha(client: FlexiClient, doklad: FinanceDoklad, flexi_id: str) -> dict:
    if not doklad.soubor:
        return {'ok': False, 'error': 'Chybí soubor dokladu', 'flexi_id': flexi_id}
    path = Path(settings.MEDIA_ROOT) / doklad.soubor
    if not path.is_file():
        return {'ok': False, 'error': f'Soubor nenalezen: {doklad.soubor}', 'flexi_id': flexi_id}
    upload = client.upload_priloha(
        flexi_id,
        filename=path.name,
        content=path.read_bytes(),
        content_type=_content_type_for(path),
    )
    return {
        'ok': True,
        'flexi_id': flexi_id,
        'priloha_id': upload.get('priloha_id'),
        'filename': path.name,
    }


def _existujici_prijata(client: FlexiClient, doklad: FinanceDoklad) -> dict | None:
    """Stejné číslo došlé, nebo stejný VS bez jiného čísla. Jinak nic."""
    cislo = (doklad.cislo_faktury or '').strip()
    vs = (doklad.vs or '').strip()
    if cislo:
        rows = client.find_faktura_prijata(field='cisDosle', value=cislo, limit=5)
        if isinstance(rows, list) and len(rows) == 1 and rows[0].get('id'):
            return rows[0]
        if isinstance(rows, list) and len(rows) > 1:
            return None
    if not vs:
        return None
    rows = client.find_faktura_prijata(field='varSym', value=vs, limit=5)
    if not isinstance(rows, list) or len(rows) != 1 or not rows[0].get('id'):
        return None
    dosle = str(rows[0].get('cisDosle') or '').strip()
    if cislo and dosle and dosle != cislo:
        return None
    return rows[0]


def _pripoj_k_pokladne(doklad: FinanceDoklad, *, user_id: int | None) -> dict:
    """Příloha a DPH jdou na existující pokladní pohyb. Nová přijatá FA se nezakládá."""
    from .flexi_sync import sync_doklad_to_flexi

    if not is_flexi_sync_enabled():
        return {
            'ok': False,
            'skipped': True,
            'fronta': True,
            'pokladna': True,
            'reason': 'flexi_disabled',
            'error': 'Flexi sync je vypnutý. Doklad zůstává ve frontě.',
        }
    try:
        result = sync_doklad_to_flexi(doklad)
    except Exception as exc:
        logger.exception('Flexi pokladna doklad=%s', doklad.id)
        result = {'ok': False, 'error': str(exc)[:500]}
    result['pokladna'] = True
    hotovo = bool(result.get('ok') and result.get('flexi_id'))
    _uloz_vysledek(doklad, result, schvalit=hotovo, user_id=user_id)
    if not hotovo:
        result['fronta'] = True
        result.setdefault('error', 'Ve Flexi není pokladní pohyb, kam fakturu přiložit.')
    return result


def zalozit_prijatou_ve_flexi(
    doklad: FinanceDoklad,
    *,
    firma_kod: str = '',
    popis: str = '',
    user_id: int | None = None,
) -> dict:
    """
    Založí přijatou FA a přiloží PDF.
    Neznámý dodavatel a nejasný předpis zůstanou ve frontě, bez změny stavu.
    """
    if doklad.druh == FinanceDoklad.DRUH_DOBROPIS:
        return {'ok': False, 'fronta': True, 'error': 'Dobropis se zakládá jinou cestou.'}

    from .ucetni_pravidla import spotreba_ceka_potvrzeni
    polozka_spotreby = doklad.naklad_polozka
    if spotreba_ceka_potvrzeni(
        polozka_spotreby.popis if polozka_spotreby else '',
        doklad.dodavatel_nazev or '',
        (doklad.match_detail or {}).get('spotreba'),
    ):
        return {
            'ok': False,
            'fronta': True,
            'error': 'Nejdřív vyberte kategorii spotřeby.',
        }

    polozka = doklad.naklad_polozka
    if polozka is not None and polozka.zdroj == NakladPolozka.ZDROJ_SYMPLIO_POKLADNA:
        return _pripoj_k_pokladne(doklad, user_id=user_id)

    najdi_firmu_ve_flexi(doklad)
    navrh = sestav_navrh(doklad, firma_kod=firma_kod, popis=popis)
    detail = dict(doklad.match_detail or {})
    detail['ucetni_navrh'] = navrh
    doklad.match_detail = detail

    if doklad.flexi_id:
        if not is_flexi_sync_enabled():
            doklad.save(update_fields=['match_detail', 'upraveno'])
            return {'ok': False, 'skipped': True, 'fronta': True, 'reason': 'flexi_disabled', 'ucetni_navrh': navrh}
        try:
            client = FlexiClient(get_flexi_config())
            uploaded = _priloha(client, doklad, doklad.flexi_id)
        except FlexiError as exc:
            uploaded = {'ok': False, 'error': exc.message, 'flexi_id': doklad.flexi_id}
        uploaded['firma_kod'] = navrh.get('firma_kod') or ''
        uploaded['ucetni_navrh'] = navrh
        _uloz_vysledek(doklad, uploaded, schvalit=uploaded.get('ok'), user_id=user_id)
        return uploaded

    if not navrh.get('lze_zapsat'):
        doklad.upraveno = timezone.now()
        doklad.save(update_fields=['match_detail', 'upraveno'])
        return {
            'ok': False,
            'fronta': True,
            'error': navrh.get('duvod') or 'Návrh nelze zapsat.',
            'ucetni_navrh': navrh,
        }

    if not is_flexi_sync_enabled():
        doklad.save(update_fields=['match_detail', 'upraveno'])
        return {
            'ok': False,
            'skipped': True,
            'fronta': True,
            'reason': 'flexi_disabled',
            'error': 'Flexi sync je vypnutý. Doklad zůstává ve frontě.',
            'ucetni_navrh': navrh,
        }

    fields = dict(navrh.get('flexi_fields') or {})
    if not fields:
        return {'ok': False, 'fronta': True, 'error': 'Chybí pole pro Flexi.', 'ucetni_navrh': navrh}

    try:
        client = FlexiClient(get_flexi_config())
        existing = _existujici_prijata(client, doklad)
        if existing:
            flexi_id = str(existing.get('id') or '')
            try:
                uploaded = _priloha(client, doklad, flexi_id)
            except FlexiError as exc:
                uploaded = {'ok': False, 'error': exc.message, 'flexi_id': flexi_id}
            uploaded.update({
                'flexi_id': flexi_id,
                'flexi_kod': existing.get('kod') or '',
                'firma_kod': navrh.get('firma_kod') or '',
                'uz_existovala': True,
                'ucetni_navrh': navrh,
            })
            _uloz_vysledek(doklad, uploaded, schvalit=uploaded.get('ok'), user_id=user_id)
            return uploaded
        created = client.create_faktura_prijata(fields)
    except FlexiError as exc:
        logger.warning('Flexi přijatá FA doklad=%s: %s', doklad.id, exc.message)
        failed = {
            'ok': False,
            'error': exc.message,
            'firma_kod': navrh.get('firma_kod') or '',
            'ucetni_navrh': navrh,
        }
        _uloz_vysledek(doklad, failed, schvalit=False, user_id=user_id)
        return failed

    flexi_id = created['flexi_id']
    try:
        uploaded = _priloha(client, doklad, flexi_id)
    except FlexiError as exc:
        uploaded = {'ok': False, 'error': exc.message, 'flexi_id': flexi_id}
    uploaded.update({
        'flexi_id': flexi_id,
        'flexi_kod': created.get('flexi_kod') or '',
        'firma_kod': navrh.get('firma_kod') or '',
        'vytvoreno': True,
        'ucetni_navrh': navrh,
    })
    _uloz_vysledek(doklad, uploaded, schvalit=uploaded.get('ok'), user_id=user_id)
    return uploaded
