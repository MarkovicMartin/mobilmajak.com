"""Rozhodnutí týdenního zakládání karet z !Import / PARTNER PL (kategorie 201)."""
from __future__ import annotations

import re
import unicodedata

from .automatizace_karet import DODAVATEL_PODLE_SLOZKY, ZDROJOVA_KATEGORIE, doplnit_dodavatele
from .kategorie_zbozi_zarazeni import je_k_zapisu, rozhodni

KE_KONTROLE = 15563
VYROBCE_FORCELL = '33'
VYROBCE_MG = '5'
PARAM_BARVA = '6'
PARAM_TYP = '35'

# Pokladna / e-shop podle řady (skill uprava-karet).
CENY_RADY = (
    (('luna book', 'tender book', 'tender'), 449, 199),
    (('frame circle', 'mag cover', 'electro mag', 'mag aurora', 'variete'), 399, 199),
    (('silicone', 'matt', 'carbon'), 349, 149),
    (('tactical', 'magforce'), 349, 299),
    (('mr.monkey', 'mr monkey', 'monkey'), 599, 299),
    (('flexible', 'nano'), 399, 199),
    (('5d', '6d'), 599, 199),
    (('9h',), 399, 149),
    (('kamera', 'cock', 'cocek', 'camera glass'), 299, 149),
)

BARVY = (
    ('cerven', 'červená', ('red', 'cerven', 'červen')),
    ('zlat', 'zlatá', ('gold', 'zlat')),
    ('cern', 'černá', ('black', 'cern', 'čern')),
    ('bil', 'bílá', ('white', 'bil', 'bíl')),
    ('modr', 'modrá', ('blue', 'modr')),
    ('zelen', 'zelená', ('green', 'zelen')),
    ('ruzov', 'růžová', ('pink', 'rose', 'ruzov', 'růž')),
    ('fial', 'fialová', ('purple', 'violet', 'fial')),
    ('sede', 'šedá', ('grey', 'gray', 'sed', 'šed')),
    ('oranz', 'oranžová', ('orange', 'oranz', 'oranž')),
    ('hned', 'hnědá', ('brown', 'hned', 'hněd')),
    ('stribr', 'stříbrná', ('silver', 'stribr', 'stříbr')),
    ('transparent', 'transparentní', ('transparent', 'clear', 'pruhled', 'průhled')),
    ('broskv', 'broskvová', ('peach', 'broskv')),
    ('kourov', 'kouřová', ('smoke', 'kourov', 'kouř')),
)

# Anglický token → český tvar barvy v názvu (mužský / střední podle druhu).
BARVA_V_NAZVU = {
    'červená': ('červený', 'červené'),
    'zlatá': ('zlatý', 'zlaté'),
    'černá': ('černý', 'černé'),
    'bílá': ('bílý', 'bílé'),
    'modrá': ('modrý', 'modré'),
    'zelená': ('zelený', 'zelené'),
    'růžová': ('růžový', 'růžové'),
    'fialová': ('fialový', 'fialové'),
    'šedá': ('šedý', 'šedé'),
    'oranžová': ('oranžový', 'oranžové'),
    'hnědá': ('hnědý', 'hnědé'),
    'stříbrná': ('stříbrný', 'stříbrné'),
    'transparentní': ('transparentní', 'transparentní'),
    'broskvová': ('broskvový', 'broskvové'),
    'kouřová': ('kouřový', 'kouřové'),
}

TYPY_OBALU = (
    ('luna book gold', 'Luna Book Gold'),
    ('luna book carbon', 'Luna Book Carbon'),
    ('luna book', 'Luna Book'),
    ('tender book', 'Tender Book'),
    ('tender', 'Tender'),
    ('mezzo book', 'Mezzo Book'),
    ('fancy book', 'Fancy Book'),
    ('smart case book', 'Smart Case Book'),
    ('variete mag cover', 'Variete Mag Cover'),
    ('variete', 'Variete'),
    ('frame circle', 'Frame Circle'),
    ('mag cover', 'Mag Cover'),
    ('electro mag', 'Electro Mag'),
    ('mag aurora', 'Mag Aurora'),
    ('magforce', 'MagForce'),
    ('tactical', 'Tactical'),
    ('silicone', 'Silicone'),
    ('carbon', 'Carbon'),
    ('matt', 'Matt'),
    ('rugged armor', 'Rugged Armor'),
    ('f-protect', 'F-Protect'),
    ('long lasting', 'Long Lasting'),
)


def _fold(text: str) -> str:
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower()


def _je_sklo(fold: str) -> bool:
    return bool(re.search(r'\b(sklo|skla|glass|tempered|nano|folie|fólie)\b', fold))


def _je_knizka(fold: str) -> bool:
    return bool(re.search(r'\b(book|flip|knížk|knizk|pouzdro)\b', fold)) and not _je_sklo(fold)


def _je_kryt(fold: str) -> bool:
    if _je_sklo(fold) or _je_knizka(fold):
        return False
    return bool(re.search(r'\b(case|kryt|cover|obal|magsafe)\b', fold))


def barva_z_nazvu(nazev: str) -> str | None:
    """Vrátí český název barvy (hodnota parametru), nebo None."""
    fold = f' {_fold(nazev)} '
    for _key, cesky, tokens in BARVY:
        for tok in tokens:
            # Celé slovo – „red“ nesmí sedět uvnitř tempered
            if re.search(rf'(?<![a-z0-9]){re.escape(tok)}', fold):
                return cesky
    return None


def typ_obalu_z_nazvu(nazev: str) -> str | None:
    """Řada v názvu karty (Variete, Luna Book Gold, …) – ne parametr Symplia."""
    fold = _fold(nazev)
    for token, label in TYPY_OBALU:
        if token in fold:
            return label
    if _je_knizka(fold):
        return 'knížkové'
    if _je_kryt(fold):
        return 'kryt'
    return None


def parametr_typ_z_nazvu(nazev: str) -> str | None:
    """Hodnota parametru TYP (35) ve Sympliu: Zadní / Knížkový / …"""
    fold = _fold(nazev)
    if _je_sklo(fold):
        return None
    if 'full cover' in fold:
        return 'Full cover'
    if 'vodeodol' in fold or 'waterproof' in fold:
        return 'Voděodolné'
    if _je_knizka(fold):
        return 'Knížkový'
    if _je_kryt(fold):
        return 'Zadní'
    if re.search(r'\bpouzdro\b', fold):
        return 'Pouzdro'
    return None


def barva_a_typ(nazev: str) -> dict:
    """BARVA + TYP (parametr Symplia) jen u knížky/krytu. Sklo a ostatní bez parametrů."""
    fold = _fold(nazev)
    if _je_sklo(fold) or (not _je_knizka(fold) and not _je_kryt(fold)):
        return {'barva': None, 'typ': None, 'potreba': False}
    barva = barva_z_nazvu(nazev)
    typ = parametr_typ_z_nazvu(nazev)
    return {'barva': barva, 'typ': typ, 'potreba': True}


def rada_a_ceny(nazev: str) -> dict:
    """Najde řadu a obě ceny. Neznámá řada → bez cen."""
    fold = _fold(nazev)
    for tokens, pokladna, eshop in CENY_RADY:
        if any(tok in fold for tok in tokens):
            return {'rada': tokens[0], 'pokladna': pokladna, 'eshop': eshop}
    return {'rada': None, 'pokladna': None, 'eshop': None}


def vaha_pro_nazev(nazev: str) -> str | None:
    fold = _fold(nazev)
    if _je_sklo(fold):
        return '50'
    if _je_knizka(fold) or _je_kryt(fold):
        return '100'
    return None


def vyrobce_pro_nazev(nazev: str) -> str:
    fold = _fold(nazev)
    if any(x in fold for x in (
        'luna book', 'tender', 'silicone', 'flexible', 'nano', '9h', '5d', 'forcell',
        'frame circle', 'mag cover', 'variete', 'roar',
    )):
        return VYROBCE_FORCELL
    return VYROBCE_MG


def _barva_v_nazvu(barva: str | None, knizka: bool) -> str:
    if not barva:
        return ''
    tvary = BARVA_V_NAZVU.get(barva)
    if not tvary:
        return barva
    return tvary[1] if knizka else tvary[0]


def _model_z_nazvu(nazev: str) -> str:
    """Hrubý model mezi for/na a barvou nebo pomlčkou."""
    text = re.sub(r'\s+', ' ', (nazev or '').strip())
    # \b u na/for/on – jinak „na“ uvnitř Luna
    m = re.search(
        r'\b(?:for|na|on)\b\s+(.+?)(?:\s*-\s*|\s+(?:black|white|red|blue|green|gold|peach|pink|grey|gray|silver|clear|transparent|purple|čern|bíl|modr|zelen|zlat|červen|růž|šed|oranž|broskv|fial)\w*\b|$)',
        text,
        re.I,
    )
    if m:
        model = m.group(1).strip(' -/')
        model = re.sub(
            r'\s+(?:luna book|tender|silicone|matt|carbon|variete|frame circle|mag cover).*$',
            '',
            model,
            flags=re.I,
        )
        return model.strip(' -/')
    # Už české šablony
    m = re.search(
        r'(?:kryt na|obal na|sklo(?: kamery)?)\s+(.+?)(?:\s+(?:čern|bíl|modr|zelen|zlat|červen|růž|šed|oranž|broskv)|$)',
        text,
        re.I,
    )
    if m:
        return m.group(1).strip(' -/')
    return text


def navrh_nazvu(nazev: str) -> str | None:
    """Česká šablona. Když druh nerozpozná, None."""
    fold = _fold(nazev)
    barva = barva_z_nazvu(nazev)
    typ = typ_obalu_z_nazvu(nazev)
    model = _model_z_nazvu(nazev)
    if not model:
        return None
    # Apple / Samsung prefixy
    model_cz = model
    model_cz = re.sub(r'\bIPHONE\b', 'iPhone', model_cz, flags=re.I)
    model_cz = re.sub(r'\bSAMSUNG\b', 'Samsung', model_cz, flags=re.I)
    model_cz = re.sub(r'\bGALAXY\b', 'Galaxy', model_cz, flags=re.I)
    model_cz = re.sub(r'\bXIAOMI\b', 'Xiaomi', model_cz, flags=re.I)
    model_cz = re.sub(r'\bREDMI\b', 'Redmi', model_cz, flags=re.I)
    if not re.search(r'\b(Apple|Samsung|Xiaomi|Honor|Huawei|Nokia|Motorola)\b', model_cz, re.I):
        if re.search(r'\biphone\b', fold):
            model_cz = f'Apple {model_cz}'
        elif re.search(r'\b(galaxy|xcover|s\d{1,2}|a\d{1,2})\b', fold) or re.search(r'\bsamsung\b', fold):
            if not re.search(r'\bsamsung\b', fold) and not re.search(r'\bgalaxy\b', _fold(model_cz)):
                if re.search(r'\b[as]\d', _fold(model_cz)):
                    model_cz = f'Samsung Galaxy {model_cz}'
                else:
                    model_cz = f'Samsung {model_cz}'
            elif not re.search(r'\bsamsung\b', _fold(model_cz)):
                model_cz = f'Samsung {model_cz}'
        elif re.search(r'\b(redmi|poco|xiaomi)\b', fold):
            if not re.search(r'\bxiaomi\b', fold):
                model_cz = f'Xiaomi {model_cz}'

    if _je_sklo(fold):
        if 'kamera' in fold or 'cock' in fold or 'camera' in fold:
            ozn = typ or 'sklo kamery'
        elif '9h' in fold:
            ozn = '9H'
        elif '5d' in fold:
            ozn = '5D'
        elif '6d' in fold:
            ozn = '6D'
        elif 'nano' in fold or 'flexible' in fold:
            ozn = 'Flexible Nano'
        elif 'tempered' in fold or 'glass' in fold or 'sklo' in fold:
            ozn = '9H'
        else:
            ozn = typ
        if not ozn:
            return None
        barva_txt = f' {_barva_v_nazvu(barva, True)}' if barva and 'kamera' not in fold else ''
        if 'kamera' in fold or 'cock' in fold or 'camera' in fold:
            return f'Tvrzené / ochranné sklo kamery {model_cz} - {ozn}'
        return f'Tvrzené / ochranné sklo {model_cz}{barva_txt} - {ozn}'.replace('  ', ' ')

    if _je_knizka(fold):
        if not typ:
            return None
        barva_txt = _barva_v_nazvu(barva, True)
        mid = f' {barva_txt}' if barva_txt else ''
        return f'Pouzdro / obal na {model_cz}{mid} - knížkové {typ}'

    if _je_kryt(fold):
        if not typ:
            return None
        barva_txt = _barva_v_nazvu(barva, False)
        mid = f' {barva_txt}' if barva_txt else ''
        return f'Obal / kryt na {model_cz}{mid} - {typ}'

    return None


def navrh_popisu(nazev_cz: str, druh: str) -> tuple[str, str]:
    """Jednoduchý krátký + dlouhý popis z českého názvu."""
    if druh == 's':
        kratky = f'<p>{nazev_cz}. Lepí po celé ploše.</p>'
    elif druh == 'p' and 'knížkové' in (nazev_cz or '').lower():
        kratky = f'<p>{nazev_cz}. Kryje displej i záda telefonu.</p>'
    else:
        kratky = f'<p>{nazev_cz}.</p>'
    popis = kratky + f'<p>Výrobek je určený podle názvu karty.</p>'
    return kratky, popis


def priprav_kartu(raw: dict, katalog=None) -> dict:
    """Z raw detailu Symplia sestaví plán zápisu nebo seznam problémů.

    raw: id, kod, nazev, dodavatel, fotky, sklad (volitelně)
    """
    kod = (raw.get('kod') or '').strip()
    zbozi_id = raw.get('id')
    nazev_raw = (raw.get('nazev') or '').strip()
    fotky = int(raw.get('fotky') or 0)
    base = {
        'id': str(zbozi_id or ''),
        'kod': kod,
        'nazev_raw': nazev_raw,
    }
    if not kod or not nazev_raw:
        return {
            **base,
            'stav': 'nejiste',
            'problemy': [{'typ': 'jine', 'text': 'Karta skladem nemá kód nebo název.'}],
        }

    nazev_cz = navrh_nazvu(nazev_raw) or (
        nazev_raw if nazev_raw.startswith(('Pouzdro', 'Obal', 'Tvrzené')) else None
    )
    if not nazev_cz:
        return {
            **base,
            'stav': 'nejiste',
            'problemy': [{'typ': 'nejasna_rada', 'text': f'Nejde sestavit český název z „{nazev_raw[:80]}“.'}],
        }

    rozhod = rozhodni(nazev_cz, kod, katalog)
    if not je_k_zapisu(rozhod):
        typ = 'chybejici_kategorie' if rozhod.get('duvod') in ('chybi_list', 'nepokryty_model') else 'nejasna_rada'
        return {
            **base,
            'stav': 'nejiste',
            'nazev': nazev_cz,
            'problemy': [{
                'typ': typ,
                'text': f"Karta skladem, list/řada není jistá ({rozhod.get('duvod')}).",
            }],
        }

    ceny = rada_a_ceny(nazev_cz)
    if not ceny.get('pokladna'):
        ceny = rada_a_ceny(nazev_raw)
    if not ceny.get('pokladna'):
        return {
            **base,
            'stav': 'nejiste',
            'nazev': nazev_cz,
            'problemy': [{'typ': 'nezname_ceny', 'text': f'Řada bez ceníku: {nazev_cz[:80]}'}],
        }

    if fotky <= 0:
        return {
            **base,
            'stav': 'nejiste',
            'nazev': nazev_cz,
            'problemy': [{'typ': 'chybejici_fotka', 'text': 'Karta skladem a nemá vlastní fotku.'}],
        }

    parametry = barva_a_typ(nazev_cz)
    if parametry['potreba'] and (not parametry['barva'] or not parametry['typ']):
        return {
            **base,
            'stav': 'nejiste',
            'nazev': nazev_cz,
            'problemy': [{
                'typ': 'jine',
                'text': 'U knížky/krytu chybí BARVA nebo TYP odvozené z názvu.',
            }],
        }

    druh = rozhod['duvod']
    vaha = vaha_pro_nazev(nazev_cz)
    kratky, popis = navrh_popisu(nazev_cz, druh)
    dod = doplnit_dodavatele(raw.get('dodavatel'), ZDROJOVA_KATEGORIE)
    pole = {
        'CZbozi.nazev': nazev_cz,
        'CZbozi.vyrobce_id': (raw.get('vyrobce') or '').strip() or vyrobce_pro_nazev(nazev_raw),
        'CPolozka.prodejni': str(ceny['pokladna']),
        'CPolozka.cena': str(ceny['eshop']),
        'CPolozka.vaha': vaha,
        'CZbozi.popis': kratky,
        'CZbozi.popis2': popis,
    }
    if dod:
        pole['CZbozi.dodavatel_id'] = str(dod['id'])
    elif not (raw.get('dodavatel') in (None, '', '0', 0)):
        pass  # už vyplněný dodavatel zůstává
    else:
        # složka 201 musí dostat Partner
        pole['CZbozi.dodavatel_id'] = str(DODAVATEL_PODLE_SLOZKY[ZDROJOVA_KATEGORIE]['id'])

    return {
        **base,
        'stav': 'jiste',
        'nazev': nazev_cz,
        'druh': druh,
        'listy': [k['id'] for k in rozhod['kategorie']],
        'pole': pole,
        'parametry': (
            [{'name': PARAM_BARVA, 'text': parametry['barva']},
             {'name': PARAM_TYP, 'text': parametry['typ']}]
            if parametry['potreba'] else []
        ),
        'ke_kontrole': KE_KONTROLE,
        'problemy': [],
    }
