"""Testy ručních šablon vyčítání."""
from django.test import TestCase

from finance.extract_train import _vyber_hodnotu
from finance.models import FinanceExtractSablona


class ExtractTrainTests(TestCase):
    def test_vyber_castky_z_ocr(self):
        text = "Základ\n1 351,01 Kč\nDPH 283,70"
        self.assertEqual(
            _vyber_hodnotu(text, FinanceExtractSablona.POLE_ZAKLAD),
            '1351.01',
        )

    def test_vyber_datumu(self):
        self.assertEqual(
            _vyber_hodnotu('Datum 23.11.2026', FinanceExtractSablona.POLE_DATUM),
            '2026-11-23',
        )

    def test_vyber_cisla(self):
        self.assertEqual(
            _vyber_hodnotu('Faktura č. 2026021903', FinanceExtractSablona.POLE_CISLO),
            '2026021903',
        )
