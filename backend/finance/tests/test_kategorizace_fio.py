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
            ('Nájmy', 300),
            ('Reklama', 200),
            ('Reklama – firma / online', 207),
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
        # Vratka DPH z pokladny nesmí spadnout do Účetnictví
        self.assertIsNone(apply_builtin_rules(
            {'popis': 'Manuální výdej Vratka DPH', 'zprava': 'Lukáš'},
            zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA,
        ))
        r = apply_builtin_rules(
            {'popis': '', 'zprava': 'E.ON Energie, a.s. - elektrina rijen', 'protiucet': '10014-1703621'},
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        self.assertEqual(r.pravidlo, 'ucet:eon')
        self.assertEqual(r.kategorie_id, NakladKategorie.objects.get(nazev='Nájmy').id)
        self.assertEqual(self._fio('Algraf - reklamni agentura s.r.o.').pravidlo, 'reklama_agentura')
        self.assertEqual(self._fio('Spacek Michal - notar - notarska cinnost').pravidlo, 'notar')

    def test_urok_a_poplatek(self):
        self.assertEqual(self._fio('Úrok 10/2026').pravidlo, 'urok')
        self.assertEqual(
            self._fio('Poplatek za právo k importu úhrad a stažení výpisů').pravidlo,
            'banka_poplatek',
        )

    def test_najem_nebere_znacku_prodejny_v_popisu(self):
        """sternberk/prerov v popisu ≠ nájem (Alza, Krytoland, úhrada FA)."""
        NakladKategorie.objects.get_or_create(
            nazev='Nájmy', defaults={'poradi': 300, 'typ_dph': 'z_faktury'},
        )
        zbozi = NakladKategorie.objects.get(nazev='Nákup zboží / výkup')
        r = apply_builtin_rules(
            {
                'popis': 'sternberk objednavka krytoland',
                'zprava': 'Krytoland.cz - platba za zbozi',
            },
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        self.assertEqual(r.pravidlo, 'nakup_zbozi')
        self.assertEqual(r.kategorie_id, zbozi.id)

        r = apply_builtin_rules(
            {'popis': 'alza sternberk', 'zprava': 'OBJEDNAVKA 1069920688 NA ALZA.CZ'},
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        self.assertEqual(r.pravidlo, 'nakup_zbozi')

        r = apply_builtin_rules(
            {'popis': 'sternberk objednavka', 'zprava': 'UHRADA FAKTURY'},
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        self.assertIsNone(r)

    def test_najem_skutecne_najemne(self):
        NakladKategorie.objects.get_or_create(
            nazev='Nájmy', defaults={'poradi': 300, 'typ_dph': 'z_faktury'},
        )
        r = self._fio('SENIMO a.s. - najemne 12/2026')
        self.assertEqual(r.pravidlo, 'najem')
        self.assertEqual(r.prodejna_id, 2)

    def test_energie_od_pronajimatele_je_najem(self):
        NakladKategorie.objects.get_or_create(
            nazev='Nájmy', defaults={'poradi': 300, 'typ_dph': 'z_faktury'},
        )
        r = self._fio('Tesco Stores CR a.s. - energie, vod')
        self.assertEqual(r.pravidlo, 'najem')
        self.assertEqual(r.kategorie_id, NakladKategorie.objects.get(nazev='Nájmy').id)
        self.assertEqual(r.prodejna_id, 3)

    def test_dpd_a_megaknihy_jsou_nakup_zbozi(self):
        zbozi = NakladKategorie.objects.get(nazev='Nákup zboží / výkup')
        r = self._fio('Nákup: DPD preje pekny den, Ricany u Prah, CZ, dne 12.11.2026, částka 340.00 CZK')
        self.assertEqual(r.pravidlo, 'nakup_zbozi')
        self.assertEqual(r.kategorie_id, zbozi.id)
        r = self._fio('Nákup: MEGAKNIHY.CZ, PRAHA 5, CZ, dne 25.11.2026, částka 266.00 CZK')
        self.assertEqual(r.pravidlo, 'nakup_zbozi')
        self.assertEqual(r.kategorie_id, zbozi.id)
