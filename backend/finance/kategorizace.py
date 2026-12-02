"""Vestavěná kategorizace Fio + Symplio pokladna (doplňuje DB pravidla)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .models import NakladKategorie, NakladPolozka, is_bank_zdroj

# Zásilkovna suffix v poznámce: „prepravne - Glo“
_ZASILKOVNA_SUFFIX = {
    'glo': 1,
    'ste': 6,
    'sen': 2,
    'vse': 5,
    'zl': 3,
    'zli': 3,
    'pre': 4,
    'prer': 4,
}

_NAJEM_KEYWORDS = (
    ('globus', 1),
    ('senimo', 2),
    ('galerie prerov', 4),
    ('prerov', 4),
    ('vset', 5),
    ('tesco', 3),
    ('kaufland', 3),
    ('zlin', 3),
    ('sternberk', 6),
)

KAT_MZDY = 'Mzdy'
KAT_NAJMY = 'Nájmy'
KAT_IT = 'IT a e-shop'
KAT_DOPRAVA = 'Doprava'
KAT_SPOTREBA = 'Spotřeba prodejny'
KAT_ZBOZI_NAKUP = 'Nákup zboží / výkup'
KAT_ZBOZI_NAKUP_LEGACY = 'Zboží – nákup sklad'
KAT_REKLAMA = 'Reklama'
KAT_REKLAMA_ONLINE = 'Reklama – firma / online'
KAT_UCETNICTVI = 'Účetnictví'
KAT_VICENAKLADY = 'Vícenáklady'
KAT_UVERY = 'Úvěry'
KAT_STORNO = 'Storno objednávky'

# Účty, u kterých už stejná protistrana spadla do jedné kategorie.
_UCET_KATEGORIE = (
    ('10014-1703621', KAT_NAJMY, 'ucet:eon'),
    ('40002-50404011', KAT_VICENAKLADY, 'ucet:kooperativa'),
    ('7200150267', KAT_ZBOZI_NAKUP, 'ucet:sapakova'),
    ('2502741916', KAT_MZDY, 'ucet:bajtek'),
    ('270640235', KAT_MZDY, 'ucet:polednova'),
    ('713-47623811', KAT_MZDY, 'ucet:financni_urad'),
    ('705-47623811', KAT_UCETNICTVI, 'ucet:dph'),
    ('864864869', KAT_REKLAMA, 'ucet:freelance'),
    ('3207621369', KAT_REKLAMA, 'ucet:algraf'),
    ('115-7055940237', KAT_UCETNICTVI, 'ucet:notar'),
    ('10204402', KAT_VICENAKLADY, 'ucet:rema_battery'),
    ('10198292', KAT_VICENAKLADY, 'ucet:rema_system'),
    ('700135002', KAT_VICENAKLADY, 'ucet:pojisteni_prodejen'),
    ('6430040122/5500', KAT_UVERY, 'ucet:splatkovy'),
    ('499921', KAT_ZBOZI_NAKUP, 'ucet:mobil_pro_vas'),
    ('1260500939', KAT_IT, 'ucet:domena'),
)

# Text po _ascii_cz. První shoda vyhrává.
# Vratky a dobropisy musí být před „servis/díl“, jinak refundace spadne do zboží.
_REFUND_PRAVIDLA = (
    (r'\bdobropis\b', KAT_STORNO, 'dobropis'),
    (r'vratka zalohy|vraceni zalohy|storno zakazk', KAT_STORNO, 'vratka_storno'),
)
_TEXT_PRAVIDLA = (
    # DPH z pokladny („Vratka DPH“) sem nepatří – jen bankovní odvod DPH.
    (r'\burok\b', KAT_UVERY, 'urok'),
    (r'souhrnna polozka|poplatek za pravo', KAT_VICENAKLADY, 'banka_poplatek'),
    (r'inkaso prp|splatkovy ucet', KAT_UVERY, 'splatkovy_ucet'),
    (r'freelance core|reklamni agentura|\balgraf\b', KAT_REKLAMA, 'reklama_agentura'),
    (r'\bnotar', KAT_UCETNICTVI, 'notar'),
    (r'recyklac', KAT_VICENAKLADY, 'recyklace'),
    (r'kooperativa', KAT_VICENAKLADY, 'kooperativa'),
    (r'financni urad', KAT_MZDY, 'financni_urad'),
    (r'\bdomena\b|platba za vp\d', KAT_IT, 'domena'),
    (r'teambuild', KAT_VICENAKLADY, 'teambuilding'),
    (r'kvetin', KAT_SPOTREBA, 'kvetiny'),
    (r'kavovar|espresso emergency', KAT_SPOTREBA, 'kavovar'),
    (r'pojisteni prodej', KAT_VICENAKLADY, 'pojisteni_prodejny'),
    (r'eva sapakova', KAT_ZBOZI_NAKUP, 'sapakova'),
    # Kartové „Nákup:“ – dřív padalo všechno na VS 1999 → IT
    (r'megaknihy|\bdpd\b|joom,|gamers.outlet|top-obaly', KAT_ZBOZI_NAKUP, 'karta_zbozi'),
    (r'baselinker|smartsupp|google\*workspace|workspace.?mobil', KAT_IT, 'karta_it'),
    (r'google\*ads', KAT_REKLAMA_ONLINE, 'karta_reklama'),
    (
        r'fixed zone|\bksix\b|mironet|smart stores|vsp data|mobilni telefony'
        r'|express[- ]servis|mobil pro vas',
        KAT_ZBOZI_NAKUP,
        'dodavatel_zbozi',
    ),
)

# Stejná logika pro DB, aby ji uměl i server bez nového kódu.
# Texty jsou literály (s diakritikou i bez) – DB neskládá ASCII.
DOPLNKOVA_DB = (
    ('10014-1703621', '', KAT_NAJMY, False),
    ('40002-50404011', '', KAT_VICENAKLADY, False),
    ('7200150267', '', KAT_ZBOZI_NAKUP, False),
    ('2502741916', '', KAT_MZDY, False),
    ('270640235', '', KAT_MZDY, False),
    ('713-47623811', '', KAT_MZDY, False),
    ('705-47623811', '', KAT_UCETNICTVI, False),
    ('864864869', '', KAT_REKLAMA, False),
    ('3207621369', '', KAT_REKLAMA, False),
    ('115-7055940237', '', KAT_UCETNICTVI, False),
    ('10204402', '', KAT_VICENAKLADY, False),
    ('10198292', '', KAT_VICENAKLADY, False),
    ('700135002', '', KAT_VICENAKLADY, False),
    ('6430040122/5500', '', KAT_UVERY, False),
    ('499921', '', KAT_ZBOZI_NAKUP, False),
    ('1260500939', '', KAT_IT, False),
    ('', 'dobropis', KAT_STORNO, False),
    ('', 'vratka zálohy', KAT_STORNO, False),
    ('', 'vratka zalohy', KAT_STORNO, False),
    ('', 'vracení zálohy', KAT_STORNO, False),
    ('', 'vraceni zalohy', KAT_STORNO, False),
    ('', 'storno zakázky', KAT_STORNO, False),
    ('', 'storno zakazky', KAT_STORNO, False),
    ('', 'úrok', KAT_UVERY, False),
    ('', 'urok', KAT_UVERY, False),
    ('', 'souhrnná položka', KAT_VICENAKLADY, False),
    ('', 'souhrnna polozka', KAT_VICENAKLADY, False),
    ('', 'poplatek za právo', KAT_VICENAKLADY, False),
    ('', 'poplatek za pravo', KAT_VICENAKLADY, False),
    ('', 'INKASO PRP', KAT_UVERY, False),
    ('', 'Splátkový účet', KAT_UVERY, False),
    ('', 'Freelance Core', KAT_REKLAMA, False),
    ('', 'reklamni agentura', KAT_REKLAMA, False),
    ('', 'Algraf', KAT_REKLAMA, False),
    ('', 'notar', KAT_UCETNICTVI, False),
    ('', 'recyklac', KAT_VICENAKLADY, False),
    ('', 'Kooperativa', KAT_VICENAKLADY, False),
    ('', 'Financni urad', KAT_MZDY, False),
    ('', 'Finanční úřad', KAT_MZDY, False),
    ('', 'domena', KAT_IT, False),
    ('', 'doména', KAT_IT, False),
    ('', 'teambuild', KAT_VICENAKLADY, False),
    ('', 'květin', KAT_SPOTREBA, False),
    ('', 'kvetin', KAT_SPOTREBA, False),
    ('', 'kávovar', KAT_SPOTREBA, False),
    ('', 'kavovar', KAT_SPOTREBA, False),
    ('', 'espresso emergency', KAT_SPOTREBA, False),
    ('', 'pojisteni prodejen', KAT_VICENAKLADY, False),
    ('', 'pojištění prodejen', KAT_VICENAKLADY, False),
    ('', 'eva sapakova', KAT_ZBOZI_NAKUP, False),
    ('', 'fixed zone', KAT_ZBOZI_NAKUP, False),
    ('', 'ksix', KAT_ZBOZI_NAKUP, False),
    ('', 'mironet', KAT_ZBOZI_NAKUP, False),
    ('', 'smart stores', KAT_ZBOZI_NAKUP, False),
    ('', 'vsp data', KAT_ZBOZI_NAKUP, False),
    ('', 'mobilní telefony', KAT_ZBOZI_NAKUP, False),
    ('', 'mobilni telefony', KAT_ZBOZI_NAKUP, False),
    ('', 'express-servis', KAT_ZBOZI_NAKUP, False),
    ('', 'mobil pro vás', KAT_ZBOZI_NAKUP, False),
    ('', 'mobil pro vas', KAT_ZBOZI_NAKUP, False),
    ('', 'náhradní díl', KAT_ZBOZI_NAKUP, False),
    ('', 'nahradni dil', KAT_ZBOZI_NAKUP, False),
    ('', 'krytoland', KAT_ZBOZI_NAKUP, False),
    ('', 'alza.cz', KAT_ZBOZI_NAKUP, False),
    ('', 'ALZA.CZ', KAT_ZBOZI_NAKUP, False),
    ('', 'servisnidily', KAT_ZBOZI_NAKUP, False),
    ('', 'impacto', KAT_ZBOZI_NAKUP, False),
    ('', 'gsm-market', KAT_ZBOZI_NAKUP, False),
    ('', 'tvrzenaskla', KAT_ZBOZI_NAKUP, False),
    ('', 'PT-MOBIL', KAT_ZBOZI_NAKUP, False),
    ('', 'platba za zbozi', KAT_ZBOZI_NAKUP, False),
    ('', 'platba za zboží', KAT_ZBOZI_NAKUP, False),
    ('', 'megaknihy', KAT_ZBOZI_NAKUP, False),
    ('', 'DPD preje', KAT_ZBOZI_NAKUP, False),
    ('', 'BASELINKER', KAT_IT, False),
    ('', 'SMARTSUPP', KAT_IT, False),
    ('', 'GOOGLE*WORKSPACE', KAT_IT, False),
    ('', 'GOOGLE*ADS', KAT_REKLAMA_ONLINE, False),
    ('', 'spotřební', KAT_SPOTREBA, False),
    ('', 'spotrebni', KAT_SPOTREBA, False),
    ('', 'oprava stavu pokladny', '', True),
    ('', 'vyrovnání kasy', '', True),
    ('', 'vyrovnani kasy', '', True),
)

# K těmto pohybům se faktura nedokládá. Výkup se přitom počítá do nákladů.
# Převod a vklad na účet jsou navíc celé mimo náklady.
# Fakturu chceme jen u výdajů od tohoto dne dál.
FAKTURA_OD = date(2026, 10, 23)
BEZ_FAKTURY_PRAVIDLA = frozenset({
    'symplio:vykup',
    'symplio:prevod_pokladna',
    'symplio:vklad_na_ucet',
    'fio:prevod_vlastni',
})


@dataclass(frozen=True)
class KategorizaceVysledek:
    stav: str
    kategorie_id: int | None
    prodejna_id: int | None
    ignorovat: bool
    zarazeno_automaticky: bool
    pravidlo: str = ''


def _text_blob(row: dict) -> str:
    return f'{row.get("popis") or ""} {row.get("zprava") or ""}'.strip().lower()


def _ascii_cz(text: str) -> str:
    """Pro porovnání klíčových slov bez ohledu na diakritiku."""
    for src, dst in (
        ('á', 'a'), ('č', 'c'), ('ď', 'd'), ('é', 'e'), ('ě', 'e'), ('í', 'i'),
        ('ň', 'n'), ('ó', 'o'), ('ř', 'r'), ('š', 's'), ('ť', 't'), ('ú', 'u'),
        ('ů', 'u'), ('ý', 'y'), ('ž', 'z'),
    ):
        text = text.replace(src, dst)
    return text


def _is_vykup(text: str) -> bool:
    """Výkup z kasy / Fio – Úhrada výkupky, bazar, Manuální výdej V26… Výkup."""
    t = _ascii_cz(text)
    if any(k in t for k in ('vykupka', 'uhrada vykupky', 'bazar')):
        return True
    if re.search(r'\bvykup\b', t):
        return True
    return False


def _kat(nazev: str) -> int | None:
    return NakladKategorie.objects.filter(nazev=nazev, aktivni=True).values_list('id', flat=True).first()


def _kat_zbozi_nakup() -> int | None:
    existing = _kat(KAT_ZBOZI_NAKUP) or _kat(KAT_ZBOZI_NAKUP_LEGACY)
    if existing:
        return existing
    row, _ = NakladKategorie.objects.get_or_create(
        nazev=KAT_ZBOZI_NAKUP,
        defaults={
            'poradi': 901,
            'typ_dph': NakladKategorie.TYP_DPH_Z_FAKTURY,
            'parent': None,
            'aktivni': True,
        },
    )
    return row.id


def _zasilkovna_prodejna(text: str) -> int | None:
    m = re.search(r'prepravne\s*-\s*(\w+)', text, re.I)
    if not m:
        return None
    return _ZASILKOVNA_SUFFIX.get(m.group(1).lower()[:4])


def _najem_match(text: str) -> tuple[int | None, bool]:
    """Nájem jen když je ve zprávě nájem/nájemné, nebo energie/služby od pronajímatele.

    V popisu často je jen značka prodejny (sternberk objednavka, vsetin alza) –
    to není nájem. „pronájem ntb“ taky ne (IT / leasing).
    Energie od Tesco/Globus/Senimo/Galerie je součást nájmu → Nájmy.
    """
    folded = _ascii_cz(text.lower())
    is_najem = bool(re.search(r'(?<![a-z])najem', folded))
    # Fio u Kauflandu ořezává text na „… - n“ (= nájemné)
    if not is_najem and 'kaufland' in folded and re.search(r'-\s*n\s*$', folded):
        is_najem = True
    # energie / voda od nákupního centra = součást nájmu
    if not is_najem and 'energi' in folded and any(
        k in folded for k in ('globus', 'tesco', 'senimo', 'galerie', 'kaufland')
    ):
        is_najem = True
    # E.ON elektřina = také Nájmy (kategorie Energie zrušena)
    if not is_najem and ('e.on' in folded or 'eon energie' in folded):
        is_najem = True
    if not is_najem:
        return None, False
    for needle, prodejna_id in _NAJEM_KEYWORDS:
        if needle in folded:
            return prodejna_id, True
    return None, True


def _is_eshop_objednavka(folded: str) -> bool:
    if 'krytoland' in folded or 'megaknihy' in folded:
        return True
    if 'alza.cz' in folded or (re.search(r'\balza\b', folded) and 'objednavka' in folded):
        return True
    if re.search(r'\balza\b', folded) and 'nakup:' in folded:
        return True
    if re.search(r'\bdpd\b', folded):
        return True
    if any(
        k in folded
        for k in (
            'servisnidily', 'atcmobile', 'impacto', 'gsm-market',
            'tvrzenaskla', 'pt-mobil', 'rajnaplni', 'top-obaly',
        )
    ):
        return True
    return False


def _mzdy_admin(text: str) -> bool:
    needles = (
        'martin markovic', 'radek bulandra', 'bajtek', 'michaela smrck',
        'polednov',
    )
    return any(n in text for n in needles)


def _is_mzda_vyplata(text: str) -> bool:
    """DPP, jména adminů, externí výplaty (Daňková, Staštný…)."""
    if _mzdy_admin(text):
        return True
    if re.search(r'\bdpp\b', text):
        return True
    if 'daňková' in text or 'dankova' in text:
        return True
    if 'poradenstv' in text and ('účetnictv' in text or 'ucetnictv' in text):
        return True
    if 'staštn' in text or 'stastny' in text or 'stastný' in text:
        return True
    if 'marketingov' in text and 'sluzb' in text:
        return True
    return False


def _apply_fio_builtin(text: str) -> KategorizaceVysledek | None:
    if 'prevod' in text and 'vlastn' in text:
        return KategorizaceVysledek(
            NakladPolozka.STAV_IGNOROVAT, None, None, True, True, 'fio:prevod_vlastni',
        )
    if _is_mzda_vyplata(text):
        kid = _kat(KAT_MZDY)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:mzdy_vyplata',
            )
    if 'facebk' in text or 'facebook' in text:
        kid = _kat('Reklama – firma / online')
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:facebook',
            )
    if 'eska posta' in text or 'ceska posta' in text or 'česká pošta' in text:
        kid = _kat(KAT_DOPRAVA)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:ceska_posta',
            )
    if 'seznam.cz' in text or ('seznam' in text and ('kredit' in text or 'proklik' in text)):
        kid = _kat('Reklama – firma / online')
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:seznam',
            )
    if 'webglobe' in text:
        kid = _kat(KAT_IT)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:hosting',
            )
    if 'pikola' in text or ('promo' in text and 'olomouc' in text):
        kid = _kat(KAT_SPOTREBA)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:porada_kava',
            )
    if 'aswo' in text and 'zbozi' in text:
        kid = _kat_zbozi_nakup()
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:aswo',
            )
    if 'moneylive' in text or ('ucetni' in text and 'uzaver' in text):
        kid = _kat('Účetnictví a právní') or _kat(KAT_UCETNICTVI)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'fio:ucetnictvi',
            )
    return None


def _is_prevod_pokladny(text: str) -> bool:
    """Jen přesun mezi pokladnami. Odvod a výdej do hlavní pokladny je náklad, necháme ho nezařazený."""
    return any(
        p in text
        for p in (
            'převod do pokladny',
            'prevod do pokladny',
            'převod z pokladny',
            'prevod z pokladny',
            'převod mezi pokladnami',
            'prevod mezi pokladnami',
        )
    )


def _is_vyrovnani_kasy(text: str) -> bool:
    folded = _ascii_cz(text)
    return 'oprava stavu pokladny' in folded or 'vyrovnani kasy' in folded


def _is_vklad_na_ucet(text: str) -> bool:
    """Výdej z kasy = vklad na účet / bankomat – ne náklad, páruje se s Fio."""
    return any(
        p in text
        for p in (
            'vklad hotovosti na účet',
            'vklad hotovosti na ucet',
            'převod na účet',
            'prevod na ucet',
            'vklad na účet',
            'vklad na ucet',
        )
    )


def _is_nakup_zbozi(text: str) -> bool:
    """Dodavatel + servis / díl / zboží. „servisu“ a „náhradní díl“ dřív propadly."""
    folded = _ascii_cz(text.lower())
    return bool(re.search(r'\b(servis\w*|dil|dily|dilu|zbozi)\b', folded))


def _is_spotreba_prodejny(text: str) -> bool:
    folded = _ascii_cz(text.lower())
    return bool(re.search(r'\bspotreb(a\b|n)', folded))


def _folded(text: str) -> str:
    return _ascii_cz(text.lower())


def _vysledek(kat_nazev: str, kod: str, prodejna_id: int | None = None) -> KategorizaceVysledek | None:
    if kat_nazev == KAT_ZBOZI_NAKUP:
        kid = _kat_zbozi_nakup()
    else:
        kid = _kat(kat_nazev)
    if not kid:
        return None
    return KategorizaceVysledek(
        NakladPolozka.STAV_ZARAZENO, kid, prodejna_id, False, True, kod,
    )


def _apply_ucet_rules(row: dict) -> KategorizaceVysledek | None:
    ucet = (row.get('protiucet') or '').strip()
    if not ucet:
        return None
    for needle, kat, kod in _UCET_KATEGORIE:
        if ucet == needle:
            return _vysledek(kat, kod)
    return None


def _first_text_rule(folded: str, rules, prodejna_id: int | None = None) -> KategorizaceVysledek | None:
    for pattern, kat, kod in rules:
        if re.search(pattern, folded):
            return _vysledek(kat, kod, prodejna_id)
    return None


def seed_doplnkova_pravidla(Pravidlo, Kategorie) -> int:
    """Doplní DB pravidla, která starý server umí i bez nového kódu. Idempotentní."""
    by_name = {k.nazev: k.id for k in Kategorie.objects.all()}
    created = 0
    for protiucet, text, kat_name, ignorovat in DOPLNKOVA_DB:
        kat_id = None
        if not ignorovat:
            kat_id = by_name.get(kat_name)
            if kat_id is None:
                continue
        _, was_created = Pravidlo.objects.get_or_create(
            protiucet=protiucet,
            vs='',
            zprava_obsahuje=text,
            defaults={
                'kategorie_id': kat_id,
                'ignorovat': ignorovat,
                'aktivni': True,
                'text_shoda': 'obsahuje',
            },
        )
        if was_created:
            created += 1
    return created


def apply_builtin_rules(row: dict, zdroj: str = '', prodejna_id: int | None = None) -> KategorizaceVysledek | None:
    """Vrátí výsledek nebo None (= žádné vestavěné pravidlo)."""
    text = _text_blob(row)
    folded = _folded(text)

    if is_bank_zdroj(zdroj):
        fio = _apply_fio_builtin(text)
        if fio:
            return fio
        ucet = _apply_ucet_rules(row)
        if ucet:
            return ucet
        # „dph zari/srpen“ na FU – ne „Vratka DPH“ z kasy
        if re.search(r'\bdph\b', folded):
            hit = _vysledek(KAT_UCETNICTVI, 'dph')
            if hit:
                return hit

    if zdroj == NakladPolozka.ZDROJ_SYMPLIO_POKLADNA:
        if _is_prevod_pokladny(text):
            return KategorizaceVysledek(
                NakladPolozka.STAV_IGNOROVAT, None, prodejna_id, True, True, 'symplio:prevod_pokladna',
            )
        if _is_vklad_na_ucet(text):
            return KategorizaceVysledek(
                NakladPolozka.STAV_IGNOROVAT, None, prodejna_id, True, True, 'symplio:vklad_na_ucet',
            )
        if _is_vyrovnani_kasy(text):
            return KategorizaceVysledek(
                NakladPolozka.STAV_IGNOROVAT, None, prodejna_id, True, True, 'symplio:vyrovnani_kasy',
            )
        if text.startswith('storno '):
            return KategorizaceVysledek(
                NakladPolozka.STAV_IGNOROVAT, None, prodejna_id, True, True, 'symplio:storno',
            )
        if _is_vykup(text):
            kid = _kat_zbozi_nakup()
            if kid:
                return KategorizaceVysledek(
                    NakladPolozka.STAV_ZARAZENO, kid, prodejna_id, False, True, 'symplio:vykup',
                )
        if _is_spotreba_prodejny(text):
            kid = _kat(KAT_SPOTREBA)
            if kid:
                return KategorizaceVysledek(
                    NakladPolozka.STAV_ZARAZENO, kid, prodejna_id, False, True, 'symplio:spotreba',
                )
        refund = _first_text_rule(folded, _REFUND_PRAVIDLA, prodejna_id)
        if refund:
            return refund
        if _is_nakup_zbozi(text):
            kid = _kat_zbozi_nakup()
            if kid:
                return KategorizaceVysledek(
                    NakladPolozka.STAV_ZARAZENO, kid, prodejna_id, False, True, 'symplio:zbozi',
                )

    if _is_vykup(text):
        kid = _kat_zbozi_nakup()
        return KategorizaceVysledek(
            NakladPolozka.STAV_ZARAZENO, kid, prodejna_id, False, True, 'vykup',
        )

    if 's e t o s' in text or 'setos' in text:
        kid = _kat_zbozi_nakup()
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'setos',
            )

    if 'zasilkovna' in text or 'zásilkovna' in text:
        kid = _kat(KAT_DOPRAVA)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, _zasilkovna_prodejna(text), False, True, 'zasilkovna',
            )

    if 'ossz' in text or 'socia' in text and 'pojist' in text:
        kid = _kat(KAT_MZDY)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'ossz',
            )

    if re.search(r'\bhpp\b', text) or 'zdravotn' in text and 'pojist' in text:
        kid = _kat(KAT_MZDY)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'hpp',
            )

    if _is_mzda_vyplata(text):
        kid = _kat(KAT_MZDY)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'mzdy_vyplata',
            )

    if 'codaruina' in text and ('splátka' in text or 'splatka' in text or 'úvěr' in text or 'uver' in text):
        kid = _kat('Leasing – technika') or _kat('Ostatní')
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'codaruina_splatka',
            )

    if 'alza' in folded and 'pronajem' in folded:
        kid = _kat(KAT_IT)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, None, False, True, 'alza_pronajem',
            )

    refund = _first_text_rule(folded, _REFUND_PRAVIDLA)
    if refund:
        return refund

    if _is_eshop_objednavka(folded) or (is_bank_zdroj(zdroj) and _is_nakup_zbozi(text)):
        hit = _vysledek(KAT_ZBOZI_NAKUP, 'nakup_zbozi')
        if hit:
            return hit

    najem_prodejna, is_najem = _najem_match(text)
    if is_najem:
        kid = _kat(KAT_NAJMY)
        if kid:
            return KategorizaceVysledek(
                NakladPolozka.STAV_ZARAZENO, kid, najem_prodejna, False, True, 'najem',
            )

    return _first_text_rule(folded, _REFUND_PRAVIDLA) or _first_text_rule(folded, _TEXT_PRAVIDLA)


def apply_all_rules(row: dict, zdroj: str = '', prodejna_id: int | None = None) -> dict:
    """Stejné rozhraní jako apply_categorization_rules – builtin + DB pravidla."""
    from .services import apply_categorization_rules

    builtin = apply_builtin_rules(row, zdroj=zdroj, prodejna_id=prodejna_id)
    if builtin:
        return {
            'stav': builtin.stav,
            'kategorie_id': builtin.kategorie_id,
            'prodejna_id': builtin.prodejna_id if builtin.prodejna_id is not None else prodejna_id,
            'ignorovat': builtin.ignorovat,
            'zarazeno_automaticky': builtin.zarazeno_automaticky,
            'auto_pravidlo': builtin.pravidlo or '',
        }
    db = apply_categorization_rules(row)
    if db.get('prodejna_id') is None and prodejna_id is not None:
        db['prodejna_id'] = prodejna_id
    if db.get('zarazeno_automaticky'):
        db['auto_pravidlo'] = 'db_pravidlo'
    return db


def polozka_as_row(p: NakladPolozka) -> dict:
    return {
        'popis': p.popis,
        'zprava': p.zprava,
        'protiucet': p.protiucet,
        'vs': p.vs,
        'castka': p.castka,
    }


def apply_rules_to_polozka(p: NakladPolozka, dry_run: bool = False) -> str | None:
    """Zařadí nezařazenou položku. Vrátí název pravidla nebo None."""
    if p.stav not in (NakladPolozka.STAV_NEZARAZENO,):
        return None
    row = polozka_as_row(p)
    builtin = apply_builtin_rules(row, zdroj=p.zdroj, prodejna_id=p.prodejna_id)
    if not builtin:
        from .services import apply_categorization_rules

        db = apply_categorization_rules(row)
        if db['stav'] == NakladPolozka.STAV_NEZARAZENO:
            return None
        builtin = KategorizaceVysledek(
            db['stav'], db['kategorie_id'], db['prodejna_id'], db['ignorovat'],
            db['zarazeno_automaticky'], 'db_pravidlo',
        )

    if dry_run:
        return builtin.pravidlo or 'db_pravidlo'

    p.stav = builtin.stav
    p.kategorie_id = builtin.kategorie_id
    p.prodejna_id = builtin.prodejna_id if builtin.prodejna_id is not None else p.prodejna_id
    p.ignorovat = builtin.ignorovat
    p.zarazeno_automaticky = True
    p.auto_pravidlo = (builtin.pravidlo or 'db_pravidlo')[:64]
    from .services import resolve_dph_stav

    p.dph_stav = resolve_dph_stav(p.kategorie_id, p.typ_platby)
    p.save(update_fields=[
        'stav', 'kategorie_id', 'prodejna_id', 'ignorovat',
        'zarazeno_automaticky', 'auto_pravidlo', 'dph_stav',
    ])
    return builtin.pravidlo or 'db_pravidlo'
