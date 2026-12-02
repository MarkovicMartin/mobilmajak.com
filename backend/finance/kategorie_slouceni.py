"""Sloučení podkategorií nákladů – migrace + testy.

Mzdy + odvody → Mzdy
Nájmy / IT / Energie / Doprava / Spotřeba → jedna kategorie
Nákup zboží + výkup → Nákup zboží / výkup
"""

MERGE_GROUPS = [
    {
        'target': 'Mzdy',
        'poradi': 100,
        'typ_dph': 'bez',
        'parent': None,
        'sources': [
            'Mzdy – zaměstnanci',
            'Mzdy – bonusy',
            'Odvody',
            'Odvody – sociální',
            'Odvody – zdravotní',
            'Odvody – daň z příjmu',
        ],
    },
    {
        'target': 'Nájmy',
        'poradi': 300,
        'typ_dph': 'z_faktury',
        'parent': None,
        'sources': [
            'Nájem – Globus (GL)',
            'Nájem – Šternberk (ŠT)',
            'Nájem – Zlín (ZL)',
            'Nájem – Přerov (PŘE)',
            'Nájem – Vsetín (VSE)',
            'Nájem – Senimo (SEN)',
            'Nájem – sklad / kancelář',
        ],
    },
    {
        'target': 'Energie',
        'poradi': 400,
        'typ_dph': 'z_faktury',
        'parent': None,
        'sources': [
            'Energie – elektřina',
            'Energie – plyn',
            'Energie – voda',
            'Energie – teplo',
        ],
    },
    {
        'target': 'IT a e-shop',
        'poradi': 500,
        'typ_dph': 'z_faktury',
        'parent': None,
        'sources': [
            'IT – software / licence',
            'IT – hardware',
            'IT – hosting / domény',
            'E-shop – provize / služby',
        ],
    },
    {
        'target': 'Doprava',
        'poradi': 600,
        'typ_dph': 'z_faktury',
        'parent': None,
        'sources': [
            'Doprava – Zásilkovna / kurýr',
            'Doprava – palivo',
            'Doprava – servis vozidel',
        ],
    },
    {
        'target': 'Spotřeba prodejny',
        'poradi': 800,
        'typ_dph': 'z_faktury',
        'parent': None,
        'sources': [
            'Spotřeba – úklid',
            'Spotřeba – kancelář',
            'Spotřeba – občerstvení',
        ],
    },
    {
        'target': 'Nákup zboží / výkup',
        'poradi': 901,
        'typ_dph': 'z_faktury',
        'parent': 'Zboží / sklad',
        'rename_from': 'Zboží – nákup sklad',
        'sources': [
            'Zboží – nákup sklad',
            'Výkup',
        ],
    },
]


def _presun_a_deaktivuj(NakladKategorie, NakladPolozka, FioPravidlo, source_nazev, target):
    source = NakladKategorie.objects.filter(nazev=source_nazev).first()
    if source is None or source.pk == target.pk:
        return
    NakladPolozka.objects.filter(kategorie_id=source.pk).update(kategorie_id=target.pk)
    FioPravidlo.objects.filter(kategorie_id=source.pk).update(kategorie_id=target.pk)
    source.aktivni = False
    source.save(update_fields=['aktivni'])


def sloucit_energie_a_zbozi_sklad(NakladKategorie, NakladPolozka, FioPravidlo):
    """Energie → Nájmy; Zboží / sklad → Nákup zboží / výkup (bez parenta)."""
    najmy, _ = NakladKategorie.objects.get_or_create(
        nazev='Nájmy',
        defaults={'poradi': 300, 'typ_dph': 'z_faktury', 'aktivni': True},
    )
    _presun_a_deaktivuj(NakladKategorie, NakladPolozka, FioPravidlo, 'Energie', najmy)

    nakup, _ = NakladKategorie.objects.get_or_create(
        nazev='Nákup zboží / výkup',
        defaults={'poradi': 901, 'typ_dph': 'z_faktury', 'aktivni': True, 'parent': None},
    )
    if nakup.parent_id is not None:
        nakup.parent_id = None
        nakup.save(update_fields=['parent_id'])
    _presun_a_deaktivuj(NakladKategorie, NakladPolozka, FioPravidlo, 'Zboží / sklad', nakup)
    # starý název ze seedu
    _presun_a_deaktivuj(
        NakladKategorie, NakladPolozka, FioPravidlo, 'Zboží – nákup sklad', nakup,
    )


def sloucit_kategorie(NakladKategorie, NakladPolozka, FioPravidlo):
    """Přesune položky a pravidla na cílové kategorie, zdroje deaktivuje."""
    for group in MERGE_GROUPS:
        parent_id = None
        parent_nazev = group.get('parent')
        if parent_nazev:
            parent = NakladKategorie.objects.filter(nazev=parent_nazev).first()
            parent_id = parent.pk if parent else None

        target = NakladKategorie.objects.filter(nazev=group['target']).first()
        if target is None:
            rename_from = group.get('rename_from')
            if rename_from:
                target = NakladKategorie.objects.filter(nazev=rename_from).first()
            if target is None:
                target = NakladKategorie.objects.create(
                    nazev=group['target'],
                    poradi=group['poradi'],
                    typ_dph=group['typ_dph'],
                    aktivni=True,
                    parent_id=parent_id,
                )
            else:
                target.nazev = group['target']

        target.poradi = group['poradi']
        target.typ_dph = group['typ_dph']
        target.aktivni = True
        target.parent_id = parent_id
        target.save()

        for source_nazev in group['sources']:
            source = NakladKategorie.objects.filter(nazev=source_nazev).first()
            if source is None or source.pk == target.pk:
                continue
            NakladPolozka.objects.filter(kategorie_id=source.pk).update(kategorie_id=target.pk)
            FioPravidlo.objects.filter(kategorie_id=source.pk).update(kategorie_id=target.pk)
            source.aktivni = False
            source.save(update_fields=['aktivni'])
