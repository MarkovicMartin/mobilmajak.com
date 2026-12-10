"""Rozhodnutí týdenního zakládání PARTNER PL: barva, typ, ceny, plán karty."""
from django.test import SimpleTestCase

from plans.zakladani_partner import (
    KE_KONTROLE,
    PARAM_BARVA,
    PARAM_TYP,
    barva_a_typ,
    barva_z_nazvu,
    navrh_nazvu,
    parametr_typ_z_nazvu,
    priprav_kartu,
    rada_a_ceny,
    typ_obalu_z_nazvu,
)

KATALOG = [
    {'id': 12566, 'v': 'p', 'n': 'Galaxy A23'},
    {'id': 12572, 'v': 'p', 'n': 'Galaxy S23'},
    {'id': 13133, 'v': 'p', 'n': 'iPhone 15'},
    {'id': 10181, 'v': 's', 'n': 'iPhone 13 Pro Max'},
    {'id': 15234, 'v': 's', 'n': 'iPhone 17 Pro Max'},
]


class BarvaTypTests(SimpleTestCase):
    def test_luna_book_cervena(self):
        nazev = 'Pouzdro / obal na Samsung Galaxy A23 5G červené - knížkové Luna Book Gold'
        self.assertEqual(barva_z_nazvu(nazev), 'červená')
        self.assertEqual(typ_obalu_z_nazvu(nazev), 'Luna Book Gold')
        self.assertEqual(parametr_typ_z_nazvu(nazev), 'Knížkový')
        info = barva_a_typ(nazev)
        self.assertTrue(info['potreba'])
        self.assertEqual(info['barva'], 'červená')
        self.assertEqual(info['typ'], 'Knížkový')

    def test_luna_book_zlata_z_anglictiny(self):
        nazev = 'Book Case Luna Book Gold for Samsung Galaxy S23 gold'
        self.assertEqual(barva_z_nazvu(nazev), 'zlatá')
        self.assertEqual(typ_obalu_z_nazvu(nazev), 'Luna Book Gold')
        self.assertEqual(parametr_typ_z_nazvu(nazev), 'Knížkový')

    def test_silicone_kryt(self):
        nazev = 'SILICONE Case for IPHONE 15 peach'
        info = barva_a_typ(nazev)
        self.assertTrue(info['potreba'])
        self.assertEqual(info['barva'], 'broskvová')
        self.assertEqual(info['typ'], 'Zadní')
        self.assertEqual(typ_obalu_z_nazvu(nazev), 'Silicone')

    def test_sklo_nemá_parametry(self):
        nazev = 'Tvrzené / ochranné sklo Apple iPhone 13 Pro Max černé - 5D Flexible Hybrid Glass'
        info = barva_a_typ(nazev)
        self.assertFalse(info['potreba'])
        self.assertIsNone(info['barva'])
        self.assertIsNone(info['typ'])

    def test_tempered_neni_cervena(self):
        self.assertIsNone(barva_z_nazvu('Tempered Glass - for Motorola E13'))


class CenyNazevTests(SimpleTestCase):
    def test_ceny_luna_a_silicone(self):
        self.assertEqual(
            rada_a_ceny('… Luna Book Gold …')['pokladna'],
            449,
        )
        self.assertEqual(rada_a_ceny('Silicone Case peach')['eshop'], 149)

    def test_navrh_nazvu_luna_a_kryt(self):
        luna = navrh_nazvu('Book Case Luna Book Gold for Samsung Galaxy S23 gold')
        self.assertIn('Pouzdro / obal na', luna)
        self.assertIn('Luna Book Gold', luna)
        self.assertIn('zlaté', luna)
        kryt = navrh_nazvu('SILICONE Case for IPHONE 15 peach')
        self.assertIn('Obal / kryt na', kryt)
        self.assertIn('Silicone', kryt)
        self.assertIn('broskvový', kryt)


class PripravKartuTests(SimpleTestCase):
    def test_jista_luna_book(self):
        plan = priprav_kartu(
            {
                'id': '96731',
                'kod': 'P96980',
                'nazev': 'Book Case Luna Book Gold for Samsung Galaxy A23 5G red',
                'dodavatel': '',
                'fotky': 9,
                'vyrobce': '',
            },
            KATALOG,
        )
        self.assertEqual(plan['stav'], 'jiste')
        self.assertEqual(plan['ke_kontrole'], KE_KONTROLE)
        self.assertEqual(plan['pole']['CZbozi.dodavatel_id'], '2')
        self.assertEqual(plan['pole']['CPolozka.prodejni'], '449')
        self.assertEqual(plan['pole']['CPolozka.vaha'], '100')
        names = {p['name']: p['text'] for p in plan['parametry']}
        self.assertEqual(names[PARAM_BARVA], 'červená')
        self.assertEqual(names[PARAM_TYP], 'Knížkový')
        self.assertIn(12566, plan['listy'])

    def test_bez_fotky_je_problem(self):
        plan = priprav_kartu(
            {
                'id': '1',
                'kod': 'P1',
                'nazev': 'SILICONE Case for IPHONE 15 peach',
                'dodavatel': '2',
                'fotky': 0,
            },
            KATALOG,
        )
        self.assertEqual(plan['stav'], 'nejiste')
        self.assertEqual(plan['problemy'][0]['typ'], 'chybejici_fotka')

    def test_vyplneny_dodavatel_se_neprepisuje(self):
        plan = priprav_kartu(
            {
                'id': '114235',
                'kod': 'P114501',
                'nazev': 'SILICONE Case for IPHONE 15 peach',
                'dodavatel': '39',
                'fotky': 3,
                'vyrobce': '5',
            },
            KATALOG,
        )
        self.assertEqual(plan['stav'], 'jiste')
        self.assertNotIn('CZbozi.dodavatel_id', plan['pole'])
