"""Rozpad čisté výplaty na HPP a DPP."""
from datetime import date, time
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from shifts.hpp_dpp import (
    DPP_GROSS_MAX,
    DPP_HODINY_MAX,
    DPP_SAZBA_H,
    HPP_GROSS_MIN,
    PRIPLATEK_SAZBA_H,
    REZIM_MAX_DPP,
    REZIM_MIN_HPP,
    REZIM_POD_MINIMEM,
    attach_hpp_dpp_to_row,
    dpp_kc_z_hodin,
    dpp_odvody,
    hpp_minimum_hruba,
    hpp_odvody,
    odvod_zamestnance_z_hpp,
    odvody_kombinovane,
    prescas_priplatek_hruba,
    quantize_dpp_hours,
    recommend_hpp_dpp,
    svatek_priplatek_hruba,
    vikend_priplatek_hruba,
)
from shifts.models import Smena
from shifts.payroll_service import aggregate_hours_by_user, build_payroll_row
from stores.models import Prodejna
from users.models import WebUser


class HppDppCalcTests(SimpleTestCase):
    def test_min_hpp_cista_without_surcharge(self):
        self.assertEqual(hpp_odvody(HPP_GROSS_MIN)['cista'], Decimal('19011'))
        self.assertEqual(dpp_odvody(DPP_GROSS_MAX)['cista'], Decimal('11999'))

    def test_zero_target(self):
        split = recommend_hpp_dpp(0)
        self.assertEqual(split['hpp_hruba'], 0)
        self.assertEqual(split['dpp_hruba'], 0)
        self.assertEqual(split['rezim'], REZIM_POD_MINIMEM)

    def test_below_min_hpp_all_on_hpp(self):
        split = recommend_hpp_dpp(15000, odpracovano_h=168)
        self.assertEqual(split['dpp_hruba'], 0)
        self.assertEqual(split['soucet_cista'], 15000)
        self.assertEqual(split['rezim'], REZIM_POD_MINIMEM)
        self.assertTrue(split['warning'])

    def test_mid_range_keeps_min_hpp(self):
        split = recommend_hpp_dpp(25000, odpracovano_h=168)
        self.assertEqual(split['rezim'], REZIM_MIN_HPP)
        self.assertGreaterEqual(split['hpp_hruba'], 22400)
        self.assertLess(split['dpp_hruba'], 11999)
        self.assertAlmostEqual(split['dpp_hodiny'] % 0.25, 0.0, places=6)
        if split['dpp_zaokrouhleni'] == 'nahoru':
            self.assertGreaterEqual(split['soucet_cista'], 25000)
        else:
            self.assertEqual(split['soucet_cista'], 25000)

    def test_dpp_hours_rate_and_cap(self):
        self.assertEqual(DPP_SAZBA_H, Decimal('479.96'))
        self.assertEqual(dpp_kc_z_hodin(25), DPP_GROSS_MAX)
        self.assertEqual(dpp_kc_z_hodin(DPP_HODINY_MAX), Decimal('11999'))
        q_max = quantize_dpp_hours(11999)
        self.assertEqual(q_max['hodiny'], Decimal('25'))
        self.assertEqual(q_max['smer'], 'max')

    def test_quantize_rounds_up_when_odvod_exceeds_gap(self):
        # 12,25 h = 5 880 Kč. Ideál 5 989: zbytek 109, mezera 11, odvod 13 > 11 → nahoru.
        q = quantize_dpp_hours(5989)
        self.assertEqual(q['smer'], 'nahoru')
        self.assertEqual(q['hodiny'], Decimal('12.50'))
        self.assertGreater(q['odvod_kc'], q['mezera_kc'])

    def test_quantize_rounds_down_when_odvod_below_gap(self):
        # Zbytek 20 Kč, mezera 100, odvod 3 < 100 → dolů.
        q = quantize_dpp_hours(5900)
        self.assertEqual(q['smer'], 'dolu')
        self.assertEqual(q['hodiny'], Decimal('12.25'))
        self.assertEqual(dpp_kc_z_hodin(12.25), q['dpp_kc'])
        self.assertLess(q['odvod_kc'], q['mezera_kc'])

    def test_odvod_zamestnance_ceil(self):
        self.assertEqual(odvod_zamestnance_z_hpp(119), Decimal('15'))
        self.assertEqual(odvod_zamestnance_z_hpp(20), Decimal('3'))

    def test_gabriel_max_dpp_with_weekend(self):
        split = recommend_hpp_dpp(33102, odpracovano_h=168, vikend_h=84)
        self.assertEqual(split['rezim'], REZIM_MAX_DPP)
        self.assertEqual(split['dpp_hruba'], 11999)
        self.assertEqual(split['dpp_cista'], 11999)
        self.assertEqual(split['hpp_hruba'], 27720)
        self.assertEqual(split['hpp_cista'], 21103)
        self.assertEqual(split['soucet_cista'], 33102)
        self.assertEqual(split['vikend_priplatek_hruba'], 1129)

    def test_surcharges_from_fixed_hourly_rate(self):
        self.assertEqual(PRIPLATEK_SAZBA_H, Decimal('134.4'))
        self.assertEqual(vikend_priplatek_hruba(84), Decimal('1129'))
        self.assertEqual(svatek_priplatek_hruba(8), Decimal('1076'))
        self.assertEqual(prescas_priplatek_hruba(8), Decimal('269'))
        self.assertEqual(vikend_priplatek_hruba(48), Decimal('646'))
        self.assertEqual(prescas_priplatek_hruba(12), Decimal('404'))

    def test_surcharges_from_prumer(self):
        from shifts.hpp_dpp import resolve_priplatek_sazba_h
        self.assertEqual(resolve_priplatek_sazba_h(146.68, 160), Decimal('146.68'))
        # pod minimální hodinovou (22400/160=140) → floor
        self.assertEqual(resolve_priplatek_sazba_h(100, 160), Decimal('140.00'))
        self.assertEqual(prescas_priplatek_hruba(20, sazba_h=145.86), Decimal('730'))
        self.assertEqual(vikend_priplatek_hruba(60, sazba_h=145.86), Decimal('876'))

    def test_holiday_surcharge_raises_min_hpp(self):
        self.assertEqual(vikend_priplatek_hruba(0), Decimal('0'))
        self.assertEqual(svatek_priplatek_hruba(8), Decimal('1076'))
        hpp_min, _, svatek_p, _ = hpp_minimum_hruba(0, 8, 0)
        self.assertEqual(svatek_p, Decimal('1076'))
        self.assertEqual(hpp_min, Decimal('23476'))

        split = recommend_hpp_dpp(30000, odpracovano_h=176, svatek_h=8)
        self.assertGreaterEqual(split['hpp_hruba'], 23476)
        self.assertEqual(split['svatek_h'], 8.0)
        self.assertEqual(split['soucet_cista'], 30000)

    def test_weekend_holiday_and_overtime(self):
        hpp_min, vikend_p, svatek_p, prescas_p = hpp_minimum_hruba(8, 8, 8)
        self.assertEqual(vikend_p, Decimal('108'))
        self.assertEqual(svatek_p, Decimal('1076'))
        self.assertEqual(prescas_p, Decimal('269'))
        self.assertEqual(hpp_min, Decimal('23853'))

    def test_payslip_combined_tax_and_ceil_rounding(self):
        """Výplatní lístek: HPP 26 607 + DPP 11 999 → čistá 32 283."""
        combo = odvody_kombinovane(26607, 11999)
        self.assertEqual(combo['socialni'], Decimal('1890'))
        self.assertEqual(combo['zdravotni'], Decimal('1198'))
        self.assertEqual(combo['zaklad_dane'], Decimal('38700'))
        self.assertEqual(combo['dan_pred_slevou'], Decimal('5805'))
        self.assertEqual(combo['dan'], Decimal('3235'))
        self.assertEqual(combo['cista'], Decimal('32283'))

        split = recommend_hpp_dpp(32283, odpracovano_h=168, vikend_h=48, prescas_h=12)
        self.assertEqual(split['vikend_priplatek_hruba'], 646)
        self.assertEqual(split['prescas_priplatek_hruba'], 404)
        self.assertEqual(split['dpp_hruba'], 11999)
        self.assertEqual(split['soucet_cista'], 32283)
        self.assertEqual(split['rezim'], REZIM_MAX_DPP)

    def test_attach_skips_brigadnik(self):
        row = attach_hpp_dpp_to_row({
            'is_brigadnik': True,
            'celkem_body': 12000,
            'odpracovano_h': 80,
        })
        self.assertIsNone(row['hpp_dpp'])

    def test_attach_employee_split(self):
        row = attach_hpp_dpp_to_row({
            'is_brigadnik': False,
            'celkem_body': 25000,
            'odpracovano_h': 168,
            'vikend_h': 0,
            'svatek_h': 0,
            'prescas_h': 0,
        })
        self.assertEqual(row['hpp_dpp']['soucet_cista'] >= 25000, True)
        self.assertGreaterEqual(row['hpp_dpp']['hpp_hruba'], 22400)
        self.assertEqual(row['hpp_dpp']['dpp_sazba_h'], 479.96)


class HppDppHoursTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.prodejna = Prodejna.objects.create(
            id=9201, nazev='HPP Test', nazev_kratkiy='HPP', aktivni=True,
        )
        cls.prodejce = WebUser.objects.create(
            id=9201,
            uzivatelske_jmeno='hpp_prodejce',
            jmeno='Hpp',
            prijmeni='Test',
            heslo='x',
            role='PRODEJCE',
            aktivni=True,
            prodejna_id=cls.prodejna.id,
            mzda_zaklad=Decimal('14000'),
            mzda_doplnky=[],
        )
        cls.brigadnik = WebUser.objects.create(
            id=9202,
            uzivatelske_jmeno='hpp_brig',
            jmeno='Brig',
            prijmeni='Hpp',
            heslo='x',
            role='BRIGADNIK',
            aktivni=True,
            prodejna_id=cls.prodejna.id,
            mzda_zaklad=Decimal('100'),
            mzda_doplnky=[],
        )

    def _shift(self, user, datum, hours=8):
        return Smena.objects.create(
            user=user,
            prodejna=self.prodejna,
            datum=datum,
            cas_od=time(8, 0),
            cas_do=time(8 + hours, 0),
            typ_smeny='prace',
            brigadnik_rezim='prodejce',
        )

    def test_weekend_hours_saturday(self):
        self._shift(self.prodejce, date(2026, 8, 1))  # sobota
        hours = aggregate_hours_by_user(2026, 8)[self.prodejce.id]
        self.assertEqual(hours['vikend_h'], 8)
        self.assertEqual(hours['svatek_h'], 0)
        self.assertEqual(hours['odpracovano_h'], 8)

    def test_holiday_hours_not_counted_as_weekend_when_weekday(self):
        self._shift(self.prodejce, date(2026, 5, 1))  # pátek, svátek práce
        hours = aggregate_hours_by_user(2026, 5)[self.prodejce.id]
        self.assertEqual(hours['svatek_h'], 8)
        self.assertEqual(hours['vikend_h'], 0)
        # HPP: fyzické hodiny (100 % přes příplatek), ne 2× do fondu
        self.assertEqual(hours['odpracovano_h'], 8)

    def test_payroll_row_has_split_for_employee(self):
        self._shift(self.prodejce, date(2026, 8, 3))
        uid = self.prodejce.id
        hours_map = aggregate_hours_by_user(2026, 8)
        row = build_payroll_row(
            self.prodejce, 2026, 8, hours_map, date(2026, 8, 1), {}, 168,
            {uid: {}}, {uid: (0, None)}, {},
            prumer_cache={},
        )
        self.assertFalse(row['is_brigadnik'])
        self.assertIsNotNone(row['hpp_dpp'])
        split = row['hpp_dpp']
        if split.get('dpp_zaokrouhleni') == 'nahoru':
            self.assertGreaterEqual(split['soucet_cista'], int(row['celkem_body']))
        else:
            self.assertEqual(split['soucet_cista'], int(row['celkem_body']))
        # Průměr (nebo floor min. mzdy/fond); fallback 134.4 jen bez průměru ve unit testech
        self.assertGreaterEqual(split['priplatek_sazba_h'], 134.4)
        self.assertEqual(split['dpp_sazba_h'], 479.96)

    def test_payroll_row_skips_split_for_brigadnik(self):
        self._shift(self.brigadnik, date(2026, 8, 3))
        uid = self.brigadnik.id
        hours_map = aggregate_hours_by_user(2026, 8)
        row = build_payroll_row(
            self.brigadnik, 2026, 8, hours_map, date(2026, 8, 1), {}, 168,
            {uid: {}}, {uid: (0, None)}, {},
        )
        self.assertTrue(row['is_brigadnik'])
        self.assertIsNone(row['hpp_dpp'])
