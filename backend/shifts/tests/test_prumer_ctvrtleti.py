"""Kalendářní čtvrtletí pro PP průměr / dovolenou (ZP § 354)."""
from django.test import SimpleTestCase

from shifts.payroll_service import predchozi_kalendarni_ctvrtleti, _prumer_okno_mesicu


class PredchoziKalendarniCtvrtletiTests(SimpleTestCase):
    def test_q1_vyplata_bere_q4_predchoziho_roku(self):
        self.assertEqual(
            predchozi_kalendarni_ctvrtleti(2027, 1),
            [(2026, 10), (2026, 11), (2026, 12)],
        )
        self.assertEqual(
            predchozi_kalendarni_ctvrtleti(2027, 3),
            [(2026, 10), (2026, 11), (2026, 12)],
        )

    def test_q2_bere_q1(self):
        self.assertEqual(
            predchozi_kalendarni_ctvrtleti(2026, 4),
            [(2026, 1), (2026, 2), (2026, 3)],
        )

    def test_q3_bere_q2(self):
        self.assertEqual(
            predchozi_kalendarni_ctvrtleti(2026, 8),
            [(2026, 4), (2026, 5), (2026, 6)],
        )

    def test_q4_bere_q3(self):
        self.assertEqual(
            predchozi_kalendarni_ctvrtleti(2026, 11),
            [(2026, 7), (2026, 8), (2026, 9)],
        )

    def test_neni_klouzave_tri_mesice(self):
        """Listopad ≠ srpen–říjen (staré rolling okno)."""
        self.assertNotEqual(
            predchozi_kalendarni_ctvrtleti(2026, 11),
            [(2026, 8), (2026, 9), (2026, 10)],
        )

    def test_okno_filtruje_override(self):
        override = [
            {'rok': 2026, 'mesic': 7, 'odpracovano_h': 160},
            {'rok': 2026, 'mesic': 10, 'odpracovano_h': 150},  # mimo Q3
        ]
        okno = _prumer_okno_mesicu(2026, 11, override)
        self.assertEqual([ (y, m) for y, m, _ in okno ], [(2026, 7), (2026, 8), (2026, 9)])
        self.assertIsNotNone(okno[0][2])
        self.assertIsNone(okno[1][2])
        self.assertIsNone(okno[2][2])
