"""Testy extrakce textu z faktur."""
from django.test import TestCase

from finance.faktura_extract import _parse_text_fields


class FakturaExtractTests(TestCase):
    def test_parse_czech_invoice_text(self):
        text = """
        PANFICO s.r.o.
        IČO: 12345678
        DIČ: CZ12345678
        Faktura č. FA2026/0042
        Variabilní symbol: 20260042
        Základ daně 10 000,00
        DPH 21% 2 100,00
        Celkem k úhradě 12 100,00 Kč
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.dodavatel_ico, '12345678')
        self.assertIn('FA2026', r.cislo_faktury)
        self.assertEqual(r.vs, '20260042')
        self.assertEqual(r.castka_bez_dph, '10000.00')
        self.assertEqual(r.dph_castka, '2100.00')
        self.assertEqual(r.castka_celkem, '12100.00')

    def test_parse_vs_variants(self):
        self.assertEqual(_parse_text_fields('VS: 998877').vs, '998877')
        self.assertEqual(_parse_text_fields('Var. symbol 12345').vs, '12345')

    def test_parse_vs_multiline(self):
        text = 'Variabilní symbol\n1234567890\nCelkem k úhradě 1 210,00'
        self.assertEqual(_parse_text_fields(text).vs, '1234567890')

    def test_parse_globus_like_invoice(self):
        """Vzor Globus FA (textová vrstva z PDF)."""
        text = """
        Dodavatel / Lieferant
        Globus ČR, v.o.s.
        DIČ / MWStNr.:  CZ63473291
        IČO:  63473291
        Faktura / Rechnung 30001940
        Variabilní symbol / Zahlungsreferenz 30001940
        Datum splatnosti / Fälligkeitsdatum 07.09.2026
        - období 7/2026
        21% 2 360,66
        Základ
        2 360,66 CZK 21 % 495,74 CZK
        Celkem bez DPH / ohne MWSt.
        Celkem DPH / MWSt.
        2 360,66
        495,74
        Celkem k úhradě
        Zur Zahlung
        CZK
        2 856,40
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.vs, '30001940')
        self.assertEqual(r.cislo_faktury, '30001940')
        self.assertEqual(r.dodavatel_ico, '63473291')
        self.assertEqual(r.dodavatel_dic, 'CZ63473291')
        self.assertEqual(r.castka_bez_dph, '2360.66')
        self.assertEqual(r.dph_castka, '495.74')
        self.assertEqual(r.castka_celkem, '2856.40')
        self.assertIn('Globus', r.dodavatel_nazev)

    def test_parse_faktura_heading_without_number_then_number(self):
        text = (
            'Faktura / Rechnung\nDodavatel / Lieferant\nGlobus ČR, v.o.s.\n'
            'Faktura / Rechnung 30001940\nVariabilní symbol 30001940\n'
            'Celkem k úhradě 2 856,40'
        )
        self.assertEqual(_parse_text_fields(text).cislo_faktury, '30001940')

    def test_parse_recap_ignores_vat_rate_as_base(self):
        """Sazba 21 % nesmí být základ. DPH je prostřední sloupec, celkem horní částka."""
        text = """
        Variabilní symbol: 226110764
        Číslo dokladu: 2026028713
        Celkem dobírka: 718 Kč
        Rekapitulace DPH
        Sazba Základ [Kč] DPH [Kč] Celkem vč. DPH [Kč]
        Sazba 21% 593,39 124,61 718,00
        Celkem: 593,39 124,61 718,00
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.vs, '226110764')
        self.assertEqual(r.cislo_faktury, '2026028713')
        self.assertEqual(r.castka_celkem, '718.00')
        self.assertEqual(r.castka_bez_dph, '593.39')
        self.assertEqual(r.dph_castka, '124.61')

    def test_parse_shoptet_recap_ignores_model_code_and_rounding(self):
        """G981 je kód modelu, ne DPH. Zaokrouhlení 0,02 Kč zůstane mimo daň."""
        text = """
        Jablečné díly s.r.o.
        IČ (CIN): 06888844
        DIČ (VAT number): CZ06888844
        Datum vystavení: 22.10.2026 16:09:23
        Datum splatnosti: 5.11.2026
        Variabilní symbol: 2026019344
        Faktura - Daňový doklad č. 2026019344
        Položky dodávky Množství Cena DPH % DPH Celková cena vč. DPH
        Baterie Samsung Galaxy S20 (G981)
        1 ks 443,80 Kč 3 % 430,49 Kč 430,49 Kč 21 % 90,40 Kč 520,89 Kč
        Displej iPhone 11
        3 ks 557,02 Kč 3 % 540,31 Kč 1 620,94 Kč 21 % 340,40 Kč 1 961,34 Kč
        Zaokrouhlení
        K ZAPLACENÍ
        3 508,24 Kč 736,74 Kč 4 244,98 Kč
        0,02 Kč
        4 245,00 Kč
        Součet DPH: Cena bez DPH Sazba DPH Celková cena vč. DPH
        3 508,24 Kč 21 % 736,74 Kč 4 244,98 Kč
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.dodavatel_ico, '06888844')
        self.assertEqual(r.dodavatel_dic, 'CZ06888844')
        self.assertEqual(r.datum_vystaveni, '2026-10-22')
        self.assertEqual(r.datum_splatnosti, '2026-11-05')
        self.assertEqual(r.castka_bez_dph, '3508.24')
        self.assertEqual(r.dph_castka, '736.74')
        self.assertEqual(r.dph_sazba, 21)
        self.assertEqual(r.castka_celkem, '4244.98')

    def test_parse_amount_thousand_dots(self):
        from finance.faktura_extract import _normalize_amount_str
        self.assertEqual(_normalize_amount_str('1.210,50'), '1210.50')
        self.assertEqual(_normalize_amount_str('1.091,74'), '1091.74')
        self.assertEqual(_normalize_amount_str('1.321'), '1321.00')
        self.assertEqual(_normalize_amount_str('1.005'), '1005.00')

    def test_parse_mobilprovás_vat_panel(self):
        """Panel dole: sazba, základ, DPH, celkem. Tečka = tisíce."""
        text = """
        Mobilní telefony s.r.o.
        IČ: 08924473 DIČ: CZ08924473
        Faktura č. 2641436
        Celkem vč. DPH 1.005 Kč
        Celkem příspěvek na recyklaci 0,10 Kč
        DPH % Základ DPH Celkem
        21 % 830,58 174,42 1.005
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '830.58')
        self.assertEqual(r.dph_castka, '174.42')
        self.assertEqual(r.dph_sazba, 21)
        self.assertEqual(r.castka_celkem, '1005.00')

    def test_parse_mobilprovás_ignores_glued_rate_and_price(self):
        """„21 629 Kč“ na řádku položky není celkem dokladu."""
        text = """
        Mobilní telefony s.r.o.
        Faktura č. 2641217
        89224351  |  24  |    |  629 Kč |  21 629 Kč
        Celkem vč. DPH 1.321 Kč
        DPH % Základ DPH Celkem
        21 % 1.091,74 229,26 1.321
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '1091.74')
        self.assertEqual(r.dph_castka, '229.26')
        self.assertEqual(r.castka_celkem, '1321.00')

    def test_parse_jablecne_soucet_dph_panel(self):
        """Součet DPH panel dole, ne kód dílu S901B / 6257."""
        text = """
        Jablečné díly s.r.o.
        DIČ (VAT number): CZ06888844
        Faktura - Daňový doklad č. 2026021903
        Baterie Samsung Galaxy S22
        Kód: 100143, EAN: 2001000043194
        1 ks 392,56 Kč 3 % 380,79 Kč 380,79 Kč 21 % 79,96 Kč 460,75 Kč
        K ZAPLACENÍ
        1 351,01 Kč 283,70 Kč 1 634,71 Kč
        0,29 Kč
        1 635,00 Kč
        Součet DPH: Cena bez DPH Sazba DPH Celková cena vč. DPH
        1 351,01 Kč 21 % 283,70 Kč 1 634,71 Kč
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '1351.01')
        self.assertEqual(r.dph_castka, '283.70')
        self.assertEqual(r.dph_sazba, 21)
        self.assertEqual(r.castka_celkem, '1634.71')

    def test_parse_xiaomi_pohoda_soucet_polozek(self):
        """Pohoda slepí celkem+základ před ‚Součet položek‘; kód 56002300 není DPH."""
        text = (
            "XIAOMI STORE CZ s.r.o. FAKTURA - DAŇOVÝ DOKLAD č. FV26-07826\n"
            "56002300O1600\n"
            "ks 21%293,31 1\u00a0690,001\u00a0396,691\u00a0690,001\n"
            "1\u00a0808,001\u00a0494,21 313,79Součet\u00a0položek\n"
            "CELKEM K ÚHRADĚ 1\u00a0808,00\n"
            "Rekapitulace DPH v Kč:\n"
            "Základ v Kč Sazba DPH v Kč Celkem s  DPH v Kč\n"
            "1\u00a0494,21\n0,00\n1\u00a0808,00\n313,79\n0%\n12%\n21%\n"
        )
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '1494.21')
        self.assertEqual(r.dph_castka, '313.79')
        self.assertEqual(r.castka_celkem, '1808.00')
        self.assertEqual(r.dph_sazba, 21)

    def test_parse_xiaomi_pohoda_panel_row(self):
        """Čistý řádek panelu: 1 494,21 21% 313,79 1 808,00."""
        text = """
        XIAOMI STORE CZ s.r.o.
        CELKEM K ÚHRADĚ 1 808,00
        Základ v Kč Sazba DPH v Kč Celkem s DPH v Kč
        1 494,21 21% 313,79 1 808,00
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '1494.21')
        self.assertEqual(r.dph_castka, '313.79')
        self.assertEqual(r.castka_celkem, '1808.00')

    def test_parse_ppm_danova_rekapitulace(self):
        """ppm: Daňová rekapitulace sazba základ DPH celkem (i bez %)."""
        text = """
        ppm factum a.s.
        Fakturace celkem Kc: 3 683.08
        Danova rekapitulace:
        DPH% Zaklad DPH Celkem
        0 0.00 0.00 0.00
        15 0.00 0.00 0.00
        21 2 977.81 625.34 3 603.15
        10 0.00 0.00 0.00
        2 977.81 625.34 3 603.15
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '2977.81')
        self.assertEqual(r.dph_castka, '625.34')
        self.assertEqual(r.castka_celkem, '3603.15')
        self.assertEqual(r.dph_sazba, 21)

    def test_parse_caseland_only_gross_reverse_vat(self):
        """Caseland/Krytoland: jen Celkem Kč, DPH se dopočítá z 21 %."""
        text = """
        FAKTURA DAŇOVÝ DOKLAD 1202698986
        Dodavatel IČ: 29622883
        Caseland CKR s.r.o. Smlouva
        Na dolinách 1272/41
        Celkem za doklad
        Celkem Kč    377.00
        Společnost je zapsána u Městského soudu v Praze, oddíl C, vložka 449674
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_celkem, '377.00')
        self.assertEqual(r.castka_bez_dph, '311.57')
        self.assertEqual(r.dph_castka, '65.43')
        self.assertEqual(r.dph_sazba, 21)

    def test_parse_fixed_zone_page2_summary(self):
        """FIXED.zone: Celkem bez DPH / Výstupní DPH / Celkem na 2. straně."""
        text = """
        Faktura: 9100043508
        FIXED.zone a.s.
        Celkem bez DPH  5\u00a0632,49 CZK
        Výstupní DPH  21,00%  1\u00a0182,82 CZK
        Celkem  6\u00a0815,31 CZK
        Kód DPH Daň (%) Popis DPH Základ daně Částka DPH
        A1 21,00 Tuzemská výstupní daň 21 % 5\u00a0632,49CZK 1\u00a0182,82CZK
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '5632.49')
        self.assertEqual(r.dph_castka, '1182.82')
        self.assertEqual(r.castka_celkem, '6815.31')
        self.assertEqual(r.dph_sazba, 21)

    def test_parse_bakr_page2_vat_block(self):
        """BAKR: tabulka DPH na 2. straně (sloupce pod sebou)."""
        text = """
        Celková hodnota faktury v Kč:
        Již zaplaceno:
        Celkem k úhradě:
        3 913.00
        3 913.00
        0.00
        DPH %
        21%
        Zaokr.:
        Základ
        3 234.06
        DPH (zaokr.)
        679.15
        Celkem
        3 913.21
        -0.21
        www.bakr.cz
        """
        r = _parse_text_fields(text)
        self.assertEqual(r.castka_bez_dph, '3234.06')
        self.assertEqual(r.dph_castka, '679.15')
        self.assertEqual(r.castka_celkem, '3913.21')
        self.assertEqual(r.dph_sazba, 21)

    def test_ocr_deps_module(self):
        from finance.ocr_deps import check_finance_ocr_deps
        status = check_finance_ocr_deps()
        self.assertIn('text_pdf_ready', status)
        self.assertIn('scan_ocr_ready', status)
