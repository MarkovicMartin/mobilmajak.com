"""Předpisy přijaté faktury z účetního manuálu. Bez zápisu do Flexi."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP

_MONEY = Decimal('0.01')
_ICO = re.compile(r'^\d{8}$')
_DIC = re.compile(r'^([A-Za-z]{2})')

# Účtování, které účetní opisuje z předpisu.
CESKE_DPH = '40-41'
CESKE_KH = 'B.2-3.AUTO'
ZBOZI_MD = '504001'
TUZ_ZBOZI_PREDPIS = '504001 TUZ ZBOŽÍ'
DPH_UCET_ZAKL = '343121'
DPH_UCET_SNIZ = '343115'
DPH_UCET_DRUHA = '343110'
ZAHRANICNI_DPH = '03-04, 43-44'
ZAHRANICNI_KH = 'A.2.'
EU_ZBOZI_PREDPIS = '504001 EU ZBOŽÍ'
EU_DPH_UCET = '343999'
SPOTREBA_OSTATNI_MD = '501400'
SPOTREBA_OSTATNI_PREDPIS = '501400 REŽIE'
KANCEL_MD = '501600'
KANCEL_PREDPIS = '501600 KANCEL'
HYGIEN_MD = '501610'
HYGIEN_PREDPIS = '501610 ČISTICÍ'
REPRE_MD = '513099'
REPRE_PREDPIS = '513099 REPRE'
REPRE_DPH = '000P'
REPRE_KH = '0.0.'
PRENESENA_DPH = '10-11'
PRENESENA_KH = 'B.1.'

_SLUZBY = (
    'najem', 'sluzb', 'energi', 'elektr', 'plyn', 'vodne', 'vodneho',
    'telefon', 'internet', 'pojist', 'mzda', 'software', 'hosting',
)
_PRENESENA = ('prenesena', 'reverse charge', 'dan odvede zakaznik')


def bez_diakritiky(value: str) -> str:
    text = unicodedata.normalize('NFKD', value or '')
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', text).strip().casefold()


def _money(value: Decimal) -> str:
    return f'{value.quantize(_MONEY, rounding=ROUND_HALF_UP):.2f}'


def _var_sym(vs: str, cislo: str) -> str:
    raw = (vs or '').strip()
    if raw:
        return raw[:30]
    digits = re.sub(r'\D', '', cislo or '')
    return (digits or re.sub(r'\s+', '', cislo or ''))[:30]


def klasifikuj_zpravu(text: str) -> dict:
    """Třídění pošty z manuálu. Nerozhoduje obsah datové schránky ani platbu."""
    folded = bez_diakritiky(text)
    if 'dovolen' in folded:
        return {
            'akce': 'preposlat',
            'komu': 'R. Bulandr',
            'duvod': 'Žádost o dovolenou se přeposílá R. Bulandrovi.',
        }
    if 'datov' in folded:
        return {
            'akce': 'datovka',
            'duvod': 'Přečíst datovou schránku. Pokutu předat R. Valouchové.',
        }
    if 'bakr' in folded:
        return {
            'akce': 'archiv',
            'duvod': 'Bakr se platí hotově. Nezadávat do přijatých faktur, jen archivovat.',
        }
    if 'comgate' in folded:
        return {'akce': 'archiv', 'duvod': 'Comgate jen archivovat.'}
    if 'upom' in folded:
        return {
            'akce': 'upominka',
            'duvod': 'Zkontrolovat, jestli už VS není zaplacené. Nezaplacené probrat s p. Bajtkem.',
        }
    if 'vypis' in folded:
        return {
            'akce': 'archiv',
            'duvod': 'Výpis archivovat. Pohyby jdou z Fio a Raiffeisen.',
        }
    if 'faktur' in folded or 'invoice' in folded:
        return {'akce': 'fronta', 'duvod': 'Fakturu zadat do fronty a archivovat.'}
    return {'akce': 'clovek', 'duvod': 'Zpráva nemá pravidlo z manuálu.'}


def _vyjimka(folded: str) -> dict | None:
    if 'valouch' in folded:
        return {
            'akce': 'pokladna',
            'typ': 'vyjimka',
            'duvod': 'Faktury od R. Valouchové jdou do korunové pokladny, ne do přijatých faktur.',
        }
    if 'bakr' in folded:
        return {
            'akce': 'archiv',
            'typ': 'vyjimka',
            'duvod': 'Bakr se platí hotově. Nezadávat do přijatých faktur, jen archivovat.',
        }
    if 'comgate' in folded:
        return {
            'akce': 'archiv',
            'typ': 'vyjimka',
            'duvod': 'Comgate jen archivovat.',
        }
    if 'senimo' in folded:
        return {
            'akce': 'fyzicky',
            'typ': 'vyjimka',
            'duvod': 'Senimo nájem a energie nechodí mailem. Doklad přinese sekretářka na prodejnu.',
        }
    return None


def _zeme(ico: str, dic: str) -> str:
    ico_text = re.sub(r'\s+', '', ico or '')
    dic_text = re.sub(r'\s+', '', dic or '').upper()
    if _ICO.fullmatch(ico_text):
        return 'cz'
    match = _DIC.match(dic_text)
    if not match:
        return ''
    return 'cz' if match.group(1) == 'CZ' else 'zahranicni'


def _je_sluzba(folded: str) -> bool:
    return any(word in folded for word in _SLUZBY)


def _je_zbozi_poznamka(folded: str) -> bool:
    """Zboží, díly i servisní díly. Stejný předpis."""
    return re.search(r'\b(zbozi|dily|dil|servis)\b', folded) is not None


def _je_zahranicni_zbozi(folded: str, zeme: str) -> bool:
    if zeme == 'cz':
        return False
    return zeme == 'zahranicni' or re.search(r'\bpartner\b', folded) is not None


SPOTREBA_DRUHY = ('kancel', 'hygien', 'ostatni')


def je_spotreba_poznamka(folded: str) -> bool:
    return re.search(r'hygien|cistic|kancelarsk|\bspotreb', folded) is not None


def uloz_volbu_spotreby(doklad, druh: str, *, potvrdit: bool) -> None:
    """Prodejce předvyplní, účetní potvrzením pustí zápis."""
    zvoleny = (druh or '').strip()
    if zvoleny not in SPOTREBA_DRUHY:
        zvoleny = ''
    detail = dict(doklad.match_detail or {})
    pred = detail.get('spotreba') if isinstance(detail.get('spotreba'), dict) else {}
    detail['spotreba'] = {
        'druh': zvoleny,
        'navrh': pred.get('navrh') or '',
        'potvrzeno': bool(potvrdit and zvoleny),
    }
    doklad.match_detail = detail


def spotreba_ceka_potvrzeni(popis: str, dodavatel: str, spotreba) -> bool:
    folded = bez_diakritiky(f'{popis} {dodavatel}')
    if not je_spotreba_poznamka(folded):
        return False
    return not (
        isinstance(spotreba, dict)
        and spotreba.get('potvrzeno')
        and spotreba.get('druh') in SPOTREBA_DRUHY
    )


def navrh_druhu_spotreby(folded: str) -> str:
    if re.search(r'hygien|cistic', folded):
        return 'hygien'
    if 'kancelarsk' in folded:
        return 'kancel'
    return ''


def _spotreba_ceka(navrh: str) -> dict:
    return {
        'typ': 'spotreba_ceka',
        'ucet_md': '',
        'clen_dph': '',
        'clen_kh': '',
        'popis_dokladu': '',
        'typ_uc_op': '',
        'dph_zakl': '',
        'dph_sniz': '',
        'dph_sniz2': '',
        'jasny_predpis': False,
        'spotreba_navrh': navrh,
    }


def _predpis_z_poznamky(
    folded: str,
    zeme: str,
    *,
    spotreba_druh: str = '',
    spotreba_potvrzena: bool = False,
) -> dict | None:
    """Účet a předpis podle poznámky výdeje. Bez shody se použije země dodavatele."""
    if re.search(r'\brepre\b', folded):
        return {
            'typ': 'repre',
            'ucet_md': REPRE_MD,
            'clen_dph': REPRE_DPH,
            'clen_kh': REPRE_KH,
            'popis_dokladu': 'Reprezentace',
            'typ_uc_op': REPRE_PREDPIS,
            'dph_zakl': '',
            'dph_sniz': '',
            'dph_sniz2': '',
            'jasny_predpis': True,
        }
    if je_spotreba_poznamka(folded):
        druh = (spotreba_druh or '').strip()
        if spotreba_potvrzena and druh in SPOTREBA_DRUHY:
            if druh == 'hygien':
                return _domaci_material(HYGIEN_MD, HYGIEN_PREDPIS, 'spotreba_hygien', 'Hygienické potřeby')
            if druh == 'kancel':
                return _domaci_material(KANCEL_MD, KANCEL_PREDPIS, 'spotreba_kancel', 'Kancelářské potřeby')
            return _domaci_material(
                SPOTREBA_OSTATNI_MD, SPOTREBA_OSTATNI_PREDPIS, 'spotreba_ostatni', 'Spotřeba',
            )
        return _spotreba_ceka(navrh_druhu_spotreby(folded) or druh)
    if _je_zbozi_poznamka(folded):
        if _je_zahranicni_zbozi(folded, zeme):
            return {
                'typ': 'zahranicni',
                'ucet_md': ZBOZI_MD,
                'clen_dph': ZAHRANICNI_DPH,
                'clen_kh': ZAHRANICNI_KH,
                'popis_dokladu': 'Zboží',
                'typ_uc_op': EU_ZBOZI_PREDPIS,
                'dph_zakl': EU_DPH_UCET,
                'dph_sniz': DPH_UCET_SNIZ,
                'dph_sniz2': DPH_UCET_DRUHA,
                'jasny_predpis': True,
            }
        return _domaci_material(ZBOZI_MD, TUZ_ZBOZI_PREDPIS, 'ceske_zbozi', 'Zboží')
    return None


def _domaci_material(ucet_md: str, predpis: str, typ: str, popis: str) -> dict:
    return {
        'typ': typ,
        'ucet_md': ucet_md,
        'clen_dph': CESKE_DPH,
        'clen_kh': CESKE_KH,
        'popis_dokladu': popis,
        'typ_uc_op': predpis,
        'dph_zakl': DPH_UCET_ZAKL,
        'dph_sniz': DPH_UCET_SNIZ,
        'dph_sniz2': DPH_UCET_DRUHA,
        'jasny_predpis': True,
    }


def _je_prenesena(folded: str) -> bool:
    return any(word in folded for word in _PRENESENA)


def _castky(bez, dph, celkem) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    def parse(value):
        if value is None or value == '':
            return None
        try:
            return Decimal(str(value))
        except Exception:
            return None

    base = parse(bez)
    vat = parse(dph)
    total = parse(celkem)
    if base is None and total is not None and vat is not None:
        base = total - vat
    if vat is None and base is not None and total is not None:
        vat = total - base
    if total is None and base is not None and vat is not None:
        total = base + vat
    return base, vat, total


def klasifikuj_prijatou(
    *,
    dodavatel: str = '',
    ico: str = '',
    dic: str = '',
    popis: str = '',
    cislo: str = '',
    vs: str = '',
    datum: str = '',
    splatnost: str = '',
    castka_bez_dph=None,
    dph_castka=None,
    castka_celkem=None,
    znamy: bool = False,
    firma_kod: str = '',
    typ_dokl: str = 'FAKTURA',
    prim_ucet: str = '321001',
    popis_override: str = '',
    spotreba_druh: str = '',
    spotreba_potvrzena: bool = False,
) -> dict:
    """
    Suchý návrh přijaté faktury.
    Zápis smí proběhnout jen u známého dodavatele a jasného předpisu.
    """
    folded = bez_diakritiky(f'{dodavatel} {popis}')
    vyjimka = _vyjimka(folded)
    base, vat, total = _castky(castka_bez_dph, dph_castka, castka_celkem)
    kod = (firma_kod or '').strip()
    if not znamy:
        kod = ''

    if vyjimka:
        return _vysledek(
            akce=vyjimka['akce'],
            typ=vyjimka['typ'],
            duvod=vyjimka['duvod'],
            znamy=znamy,
            firma_kod='',
            lze=False,
            blokuje=[vyjimka['duvod']],
            doplnit=[],
            base=base,
            vat=vat,
            total=total,
            fields=None,
            ucet_md='',
            clen_dph='',
            clen_kh='',
            popis_dokladu='',
        )

    zeme = _zeme(ico, dic)
    poznamka = _predpis_z_poznamky(
        folded,
        zeme,
        spotreba_druh=spotreba_druh,
        spotreba_potvrzena=spotreba_potvrzena,
    )
    typ_uc_op = ''
    dph_zakl = ''
    dph_sniz = ''
    dph_sniz2 = ''
    if _je_prenesena(folded):
        typ = 'prenesena'
        ucet_md = ''
        clen_dph = PRENESENA_DPH
        clen_kh = PRENESENA_KH
        popis_dokladu = 'Přenesená daňová povinnost'
        jasny_predpis = False
    elif poznamka:
        typ = poznamka['typ']
        ucet_md = poznamka['ucet_md']
        clen_dph = poznamka['clen_dph']
        clen_kh = poznamka['clen_kh']
        popis_dokladu = poznamka['popis_dokladu']
        typ_uc_op = poznamka['typ_uc_op']
        dph_zakl = poznamka['dph_zakl']
        dph_sniz = poznamka['dph_sniz']
        dph_sniz2 = poznamka['dph_sniz2']
        jasny_predpis = poznamka['jasny_predpis']
    elif zeme == 'zahranicni':
        typ = 'zahranicni'
        ucet_md = ZBOZI_MD
        clen_dph = ZAHRANICNI_DPH
        clen_kh = ZAHRANICNI_KH
        popis_dokladu = 'Zboží'
        typ_uc_op = EU_ZBOZI_PREDPIS
        dph_zakl = EU_DPH_UCET
        dph_sniz = DPH_UCET_SNIZ
        dph_sniz2 = DPH_UCET_DRUHA
        jasny_predpis = True
    elif zeme == 'cz' and _je_sluzba(folded):
        typ = 'ceska_sluzba'
        ucet_md = ''
        clen_dph = CESKE_DPH
        clen_kh = CESKE_KH
        popis_dokladu = 'Služby'
        jasny_predpis = False
    elif zeme == 'cz':
        typ = 'ceske_zbozi'
        ucet_md = ZBOZI_MD
        clen_dph = CESKE_DPH
        clen_kh = CESKE_KH
        popis_dokladu = 'Zboží'
        typ_uc_op = TUZ_ZBOZI_PREDPIS
        dph_zakl = DPH_UCET_ZAKL
        dph_sniz = DPH_UCET_SNIZ
        dph_sniz2 = DPH_UCET_DRUHA
        jasny_predpis = True
    else:
        typ = 'nejasny'
        ucet_md = ''
        clen_dph = ''
        clen_kh = ''
        popis_dokladu = ''
        jasny_predpis = False

    if popis_override.strip():
        popis_dokladu = popis_override.strip()[:255]

    blokuje: list[str] = []
    doplnit: list[str] = []
    if not jasny_predpis:
        if typ == 'nejasny':
            blokuje.append('Nejasný typ dokladu. Návrh bez zápisu.')
        elif typ == 'spotreba_ceka':
            blokuje.append('Spotřeba čeká na kategorii. Účetní vybere kancelář, hygienu nebo ostatní.')
        elif typ == 'prenesena':
            blokuje.append('Přenesená daňová povinnost zůstává ke kontrole.')
        else:
            blokuje.append('Nejasný účet MD. Návrh bez zápisu.')
    if not znamy:
        blokuje.append('Neznámý dodavatel. Návrh bez zápisu.')
    elif not kod:
        doplnit.append('firma_kod')
        blokuje.append('Chybí kód firmy ve Flexi.')
    if not (cislo or '').strip():
        blokuje.append('Chybí číslo došlé.')
    if not datum:
        blokuje.append('Chybí datum vystavení.')
    if base is None or vat is None or total is None:
        blokuje.append('Chybí základ, DPH nebo částka celkem.')
    elif total < 0 or base < 0:
        blokuje.append('Záporná částka patří do dobropisu, ne do přijaté faktury.')

    lze = jasny_predpis and znamy and bool(kod) and not any(
        item.startswith('Chybí') or item.startswith('Záporná') for item in blokuje
    )
    fields = None
    if jasny_predpis and base is not None and vat is not None and total is not None and total >= 0 and base >= 0:
        fields = _flexi_fields(
            cislo=cislo,
            vs=vs,
            datum=datum,
            splatnost=splatnost or datum,
            popis=popis_dokladu,
            base=base,
            vat=vat,
            total=total,
            firma_kod=kod,
            ico=ico,
            dodavatel=dodavatel,
            typ_dokl=typ_dokl,
            prim_ucet=prim_ucet,
            ucet_md=ucet_md,
            clen_dph=clen_dph,
            clen_kh=clen_kh,
            typ_uc_op=typ_uc_op,
            dph_zakl=dph_zakl,
            dph_sniz=dph_sniz,
            dph_sniz2=dph_sniz2,
        )
    duvod = blokuje[0] if blokuje else 'Lze založit přijatou fakturu.'
    akce = 'zapsat' if lze else 'navrh'
    doplnit_vystup = doplnit if znamy and jasny_predpis else []
    if typ == 'spotreba_ceka' and 'spotreba_druh' not in doplnit_vystup:
        doplnit_vystup = ['spotreba_druh', *doplnit_vystup]
    vysledek = _vysledek(
        akce=akce,
        typ=typ,
        duvod=duvod,
        znamy=znamy,
        firma_kod=kod,
        lze=lze,
        blokuje=blokuje,
        doplnit=doplnit_vystup,
        base=base,
        vat=vat,
        total=total,
        fields=fields,
        ucet_md=ucet_md,
        clen_dph=clen_dph,
        clen_kh=clen_kh,
        popis_dokladu=popis_dokladu,
    )
    if typ.startswith('spotreba'):
        potvrzeny = spotreba_potvrzena and (spotreba_druh or '') in SPOTREBA_DRUHY and typ != 'spotreba_ceka'
        vysledek['spotreba'] = {
            'druh': spotreba_druh if potvrzeny else '',
            'navrh': ((poznamka or {}).get('spotreba_navrh') or navrh_druhu_spotreby(folded) or spotreba_druh),
            'potvrzeno': potvrzeny,
            'ceka': typ == 'spotreba_ceka',
        }
    return vysledek


def _flexi_fields(
    *,
    cislo: str,
    vs: str,
    datum: str,
    splatnost: str,
    popis: str,
    base: Decimal,
    vat: Decimal,
    total: Decimal,
    firma_kod: str,
    ico: str,
    dodavatel: str,
    typ_dokl: str,
    prim_ucet: str,
    ucet_md: str,
    clen_dph: str,
    clen_kh: str,
    typ_uc_op: str = '',
    dph_zakl: str = '',
    dph_sniz: str = '',
    dph_sniz2: str = '',
) -> dict:
    den = (datum or '')[:10]
    splat = (splatnost or den)[:10]
    fields = {
        'typDokl': f'code:{typ_dokl}',
        'cisDosle': (cislo or '')[:40],
        'varSym': _var_sym(vs, cislo),
        'datVyst': den,
        'duzpPuv': den,
        'duzpUcto': den,
        'datUcto': den,
        'datSplat': splat,
        'popis': (popis or 'Zboží')[:255],
        'bezPolozek': True,
        'sumZklZakl': '0.00' if clen_dph == REPRE_DPH else _money(base),
        'sumDphZakl': '0.00' if clen_dph == REPRE_DPH else _money(vat),
        'sumCelkem': _money(total),
    }
    if clen_dph == REPRE_DPH:
        fields['sumOsv'] = _money(total)
    if firma_kod:
        fields['firma'] = f'code:{firma_kod}'
    if (ico or '').strip():
        fields['ic'] = re.sub(r'\s+', '', ico)[:20]
    if (dodavatel or '').strip():
        fields['nazFirmy'] = dodavatel.strip()[:255]
    if clen_dph:
        fields['clenDph'] = f'code:{clen_dph}'
    if clen_kh:
        fields['clenKonVykDph'] = f'code:{clen_kh}'
    if prim_ucet:
        fields['primUcet'] = f'code:{prim_ucet}'
    if ucet_md:
        fields['protiUcet'] = f'code:{ucet_md}'
    if typ_uc_op:
        fields['typUcOp'] = f'code:{typ_uc_op}'
    if dph_zakl:
        fields['dphZaklUcet'] = f'code:{dph_zakl}'
    if dph_sniz:
        fields['dphSnizUcet'] = f'code:{dph_sniz}'
    if dph_sniz2:
        fields['dphSniz2Ucet'] = f'code:{dph_sniz2}'
    return fields


def _text_castka(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return _money(value)


def _vysledek(
    *,
    akce: str,
    typ: str,
    duvod: str,
    znamy: bool,
    firma_kod: str,
    lze: bool,
    blokuje: list[str],
    doplnit: list[str],
    base: Decimal | None,
    vat: Decimal | None,
    total: Decimal | None,
    fields: dict | None,
    ucet_md: str,
    clen_dph: str,
    clen_kh: str,
    popis_dokladu: str,
) -> dict:
    return {
        'akce': akce,
        'typ': typ,
        'duvod': duvod,
        'lze_zapsat': lze,
        'znamy_dodavatel': znamy,
        'firma_kod': firma_kod,
        'doplnit': doplnit,
        'blokuje': blokuje,
        'ucet_md': ucet_md,
        'clen_dph': clen_dph,
        'clen_kon_vyk': clen_kh,
        'popis': popis_dokladu,
        'castka_bez_dph': _text_castka(base),
        'dph_castka': _text_castka(vat),
        'castka_celkem': _text_castka(total),
        'flexi_fields': fields,
    }
