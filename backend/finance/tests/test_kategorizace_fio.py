"""Testy Fio pravidel kategorizace."""
from django.test import TestCase

from finance.kategorizace import apply_builtin_rules
from finance.models import NakladKategorie, NakladPolozka


class FioKategorizaceTests(TestCase):
    def setUp(self):
        NakladKategorie.objects.get_or_create(
            nazev='Mzdy', defaults={'poradi': 100, 'typ_dph': 'bez'},
        )
        NakladKategorie.objects.get_or_create(
            nazev='Reklama – firma / online', defaults={'poradi': 207, 'typ_dph': 'z_faktury'},
        )
        NakladKategorie.objects.get_or_create(
            nazev='IT a e-shop', defaults={'poradi': 500, 'typ_dph': 'z_faktury'},
        )
        for nazev, poradi in (
            ('Účetnictví a právní', 950),
            ('Účetnictví', 60),
            ('Energie', 400),
            ('Reklama', 200),
            ('Vícenáklady', 906),
            ('Úvěry', 903),
            ('Storno objednávky', 980),
        ):
            NakladKategorie.objects.get_or_create(
                nazev=nazev, defaults={'poradi': poradi, 'typ_dph': 'z_faktury'},
            )
        parent, _ = NakladKategorie.objects.get_or_create(
            nazev='Zboží / sklad', defaults={'poradi': 900, 'typ_dph': 'z_faktury'},
        )
        NakladKategorie.objects.get_or_create(
            nazev='Nákup zboží / výkup',
            defaults={'poradi': 901, 'typ_dph': 'z_faktury', 'parent': parent},
        )

    def _fio(self, zprava):
        return apply_builtin_rules(
            {'popis': '', 'zprava': zprava},
            zdroj=NakladPolozka.ZDROJ_FIO,
        )

    def test_dpp(self):
        r = self._fio('DPP 68 - Monika Krizkova - Dobirka')
        self.assertEqual(r.pravidlo, 'fio:mzdy_vyplata')

    def test_facebook(self):
        r = self._fio('Nákup: FACEBK *YD8FGQHBT2, FACEBOOK.COM')
        self.assertEqual(r.pravidlo, 'fio:facebook')

    def test_aswo(self):
        r = self._fio('ASWO Czech s.r.o. - zbozi')
        self.assertEqual(r.pravidlo, 'fio:aswo')

    def test_moneylive(self):
        r = self._fio('Moneylive s.r.o. - ucetni uzaverka')
        self.assertEqual(r.pravidlo, 'fio:ucetnictvi')

    def test_bajtek_a_polednova_bez_diakritiky(self):
        self.assertEqual(self._fio('Bajtek').pravidlo, 'fio:mzdy_vyplata')
        self.assertEqual(
            self._fio('Ing. Lucie Polednova - administrati').pravidlo,
            'fio:mzdy_vyplata',
        )

    def test_dobropis_a_vratka_zalohy(self):
        self.assertEqual(self._fio('dobropis 2026004608').pravidlo, 'dobropis')
        r = self._fio('vratka zálohy za servis 226110319')
        self.assertEqual(r.pravidlo, 'vratka_storno')
        self.assertEqual(r.kategorie_id, NakladKategorie.objects.get(nazev='Storno objednávky').id)

    def test_dph_a_energie_a_reklama(self):
        self.assertEqual(self._fio('dph zari').pravidlo, 'dph')
        r = apply_builtin_rules(
            {'popis': '', 'zprava': 'E.ON Energie, a.s. - elektrina rijen', 'protiucet': '10014-1703621'},
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        self.assertEqual(r.pravidlo, 'ucet:eon')
        self.assertEqual(r.kategorie_id, NakladKategorie.objects.get(nazev='Energie').id)
        self.assertEqual(self._fio('Algraf - reklamni agentura s.r.o.').pravidlo, 'reklama_agentura')
        self.assertEqual(self._fio('Spacek Michal - notar - notarska cinnost').pravidlo, 'notar')

    def test_urok_a_poplatek(self):
        self.assertEqual(self._fio('Úrok 10/2026').pravidlo, 'urok')
        self.assertEqual(
            self._fio('Poplatek za právo k importu úhrad a stažení výpisů').pravidlo,
            'banka_poplatek',
        )
