"""Unit testy sync výplaty → Flexi (encode, asserty, mapování)."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from shifts.flexi_payroll_sync import (
    FLEXI_DPP_TYP,
    FLEXI_HPP_TYP,
    FlexiPayrollPlan,
    FlexiPayrollSyncError,
    ShiftInterval,
    build_flexi_writes,
    build_plan_from_payroll_row,
    build_synthetic_dpp_shifts,
    decode_planovane,
    encode_planovane,
    mesicni_mzda_pomerova_kc,
    parse_mesic,
    validate_plan,
)


class PomerovaMzdaTests(SimpleTestCase):
    def test_22400_over_160_times_237_5(self):
        self.assertEqual(mesicni_mzda_pomerova_kc(237.5, 160.0), 33250.0)


class EncodePlanovaneTests(SimpleTestCase):
    def test_roundtrip_day1_8_to_20(self):
        shifts = [
            ShiftInterval(
                start=datetime(2026, 11, 1, 8, 0),
                end=datetime(2026, 11, 1, 20, 0),
            )
        ]
        plan = encode_planovane(shifts)
        self.assertEqual(plan, '1:480:1199')
        decoded = decode_planovane(plan, 2026, 11)
        self.assertEqual(len(decoded), 1)
        self.assertEqual(decoded[0].start, datetime(2026, 11, 1, 8, 0))
        self.assertEqual(decoded[0].end, datetime(2026, 11, 1, 20, 0))
        self.assertEqual(decoded[0].hours, 12.0)

    def test_multiple_shifts(self):
        shifts = [
            ShiftInterval(datetime(2026, 11, 1, 8, 0), datetime(2026, 11, 1, 20, 0)),
            ShiftInterval(datetime(2026, 11, 2, 8, 0), datetime(2026, 11, 2, 20, 0)),
        ]
        plan = encode_planovane(shifts)
        decoded = decode_planovane(plan, 2026, 11)
        self.assertEqual(len(decoded), 2)
        self.assertEqual(sum(s.hours for s in decoded), 24.0)


class SyntheticDppTests(SimpleTestCase):
    def test_five_blocks_on_free_weekdays(self):
        busy = {date(2026, 11, 1), date(2026, 11, 2)}
        blocks = build_synthetic_dpp_shifts(2026, 11, busy, 25.0)
        self.assertEqual(len(blocks), 5)
        self.assertEqual(sum(b.hours for b in blocks), 25.0)
        for b in blocks:
            self.assertNotIn(b.start.date(), busy)
            self.assertEqual(b.start.time(), time(8, 0))
            self.assertEqual(b.end.time(), time(13, 0))

    def test_zero_dpp(self):
        self.assertEqual(build_synthetic_dpp_shifts(2026, 11, set(), 0), [])


class ValidatePlanTests(SimpleTestCase):
    def _plan(self, **kwargs):
        hpp = kwargs.pop(
            'hpp_shifts',
            [ShiftInterval(datetime(2026, 11, 1, 8, 0), datetime(2026, 11, 1, 20, 0))],
        )
        dpp = kwargs.pop(
            'dpp_shifts',
            [
                ShiftInterval(datetime(2026, 11, 3, 8, 0), datetime(2026, 11, 3, 13, 0)),
                ShiftInterval(datetime(2026, 11, 10, 8, 0), datetime(2026, 11, 10, 13, 0)),
                ShiftInterval(datetime(2026, 11, 12, 8, 0), datetime(2026, 11, 12, 13, 0)),
                ShiftInterval(datetime(2026, 11, 19, 8, 0), datetime(2026, 11, 19, 13, 0)),
                ShiftInterval(datetime(2026, 11, 20, 8, 0), datetime(2026, 11, 20, 13, 0)),
            ],
        )
        defaults = dict(
            mesic='2026-11',
            rok=2026,
            mesic_cislo=11,
            user_id=2,
            jmeno='Šimon Gabriel',
            fondu_h=160.0,
            odpracovano_h_ucetni=237.5,
            smeny_h=12.0,
            dpp_hodiny=25.0,
            dpp_hruba=11999.0,
            dpp_sazba_h=479.96,
            hpp_hruba=52748.0,
            prescas_h=77.5,
            vikend_h=101.0,
            svatek_priplatek_hruba=1613.0,
            prescas_priplatek_hruba=2604.0,
            vikend_priplatek_hruba=1358.0,
            # 52748 - 33250 - 2604 - 1358 - 1613 = 13923 (odprac 237.5; tarif 22400)
            zvlastni_priplatek_hruba=13923.0,
            hpp_shifts=hpp,
            dpp_shifts=dpp,
        )
        defaults.update(kwargs)
        # smeny_h sync
        defaults['smeny_h'] = round(sum(s.hours for s in defaults['hpp_shifts']), 4)
        return FlexiPayrollPlan(**defaults)

    def test_ok_gabriel_like(self):
        # rozšířit HPP směny na 225.5 by bylo dlouhé — ověříme assert hrubé + DPP
        plan = self._plan(
            hpp_shifts=[
                ShiftInterval(datetime(2026, 11, 1, 8, 0), datetime(2026, 11, 1, 20, 0)),
            ],
        )
        self.assertEqual(plan.hpp_odpracovano_h, 237.5)
        self.assertEqual(plan.mesicni_mzda_kc, 33250.0)
        errors = validate_plan(plan)
        self.assertEqual(errors, [])

    def test_rejects_fond_equal_smeny(self):
        plan = self._plan(fondu_h=12.0)  # == smeny 12h
        errors = validate_plan(plan)
        self.assertTrue(any('zákonný fond' in e for e in errors))

    def test_rejects_fond_equal_ucetni_odpracovano(self):
        long_shift = ShiftInterval(
            datetime(2026, 11, 1, 0, 0),
            datetime(2026, 11, 1, 0, 0) + timedelta(hours=225, minutes=30),
        )
        plan = self._plan(
            fondu_h=237.5,
            odpracovano_h_ucetni=237.5,
            hpp_shifts=[long_shift],
        )
        self.assertEqual(plan.smeny_h, 225.5)
        errors = validate_plan(plan)
        self.assertTrue(any('odpracovano_h' in e for e in errors))

    def test_rejects_dpp_hours_mismatch(self):
        plan = self._plan(dpp_shifts=[])  # 0h vs dpp_hodiny 25
        errors = validate_plan(plan)
        self.assertTrue(any('DPP směny' in e for e in errors))


class BuildPlanFromRowTests(SimpleTestCase):
    def test_maps_fond_not_odpracovano(self):
        row = {
            'user_id': 2,
            'jmeno': 'Šimon Gabriel',
            'fondu_h': 160,
            'odpracovano_h': 237.5,
            'prescas_h': 77.5,
            'vikend_h': 101.0,
            'hpp_dpp': {
                'dpp_hodiny': 25.0,
                'dpp_hruba': 11999.0,
                'dpp_sazba_h': 479.96,
                'hpp_hruba': 52748.0,
                'vikend_h': 101.0,
                'svatek_priplatek_hruba': 1613.0,
                'prescas_priplatek_hruba': 2604.0,
                'vikend_priplatek_hruba': 1358.0,
            },
        }
        hpp = [
            ShiftInterval(datetime(2026, 11, 1, 8, 0), datetime(2026, 11, 1, 20, 0)),
            ShiftInterval(datetime(2026, 11, 2, 8, 0), datetime(2026, 11, 2, 20, 0)),
        ]
        plan = build_plan_from_payroll_row(
            row, mesic='2026-11', rok=2026, mesic_cislo=11, hpp_shifts=hpp
        )
        self.assertEqual(plan.fondu_h, 160.0)
        self.assertEqual(plan.odpracovano_h_ucetni, 237.5)
        self.assertEqual(plan.smeny_h, 24.0)
        self.assertEqual(plan.dpp_hodiny, 25.0)
        self.assertEqual(len(plan.dpp_shifts), 5)
        self.assertNotEqual(plan.fondu_h, plan.smeny_h)
        self.assertNotEqual(plan.fondu_h, plan.odpracovano_h_ucetni)
        self.assertEqual(plan.hpp_odpracovano_h, 237.5)
        self.assertEqual(plan.mesicni_mzda_kc, 33250.0)
        # 52748 - 33250 - 2604 - 1358 - 1613 = 13923
        self.assertEqual(plan.zvlastni_priplatek_hruba, 13923.0)
        self.assertEqual(plan.assertions, [])

    def test_svatek_does_not_inflate_flexi_hours(self):
        """App i Flexi: fyzické hodiny; svátek jen 100 % příplatek."""
        row = {
            'user_id': 34,
            'jmeno': 'Filip Mach',
            'fondu_h': 160,
            'odpracovano_h': 166.0,  # fyzické (vč. 12 h svátek 1×)
            'svatek_h': 12.0,
            'prescas_h': 6.0,  # 166−160
            'vikend_h': 48.0,
            'hpp_dpp': {
                'dpp_hodiny': 6.25,
                'dpp_hruba': 3000.0,
                'dpp_sazba_h': 480.0,
                'hpp_hruba': 25475.0,
                'vikend_h': 48.0,
                'svatek_priplatek_hruba': 1680.0,
                'prescas_priplatek_hruba': 210.0,
                'vikend_priplatek_hruba': 672.0,
            },
        }
        plan = build_plan_from_payroll_row(
            row, mesic='2026-11', rok=2026, mesic_cislo=11, hpp_shifts=[],
        )
        self.assertEqual(plan.hpp_odpracovano_h, 166.0)
        self.assertEqual(plan.mesicni_mzda_kc, 23240.0)  # 22400/160×166
        self.assertEqual(plan.prescas_h, 6.0)
        self.assertEqual(plan.prescas_priplatek_hruba, 210.0)
        self.assertEqual(plan.svatek_priplatek_hruba, 1680.0)

    def test_low_hours_zvlastni_dorovna_hpp(self):
        """Málo hodin → nízká poměrná mzda → zvláštní dorovná na hpp_hruba (bez zdvojení svátku)."""
        row = {
            'user_id': 99,
            'jmeno': 'Low Hours',
            'fondu_h': 160,
            'odpracovano_h': 80.0,  # polovina fondu
            'svatek_h': 8.0,
            'prescas_h': 0.0,
            'vikend_h': 16.0,
            'hpp_dpp': {
                'dpp_hodiny': 0.0,
                'dpp_hruba': 0.0,
                'dpp_sazba_h': 480.0,
                'hpp_hruba': 22400.0,  # min. HPP
                'vikend_h': 16.0,
                'svatek_priplatek_hruba': 1076.0,
                'prescas_priplatek_hruba': 0.0,
                'vikend_priplatek_hruba': 215.0,
            },
        }
        plan = build_plan_from_payroll_row(
            row, mesic='2026-11', rok=2026, mesic_cislo=11, hpp_shifts=[],
        )
        # poměrná 22400/160×80 = 11200
        self.assertEqual(plan.mesicni_mzda_kc, 11200.0)
        # 22400 - 11200 - 0 - 215 - 1076 = 9909
        self.assertEqual(plan.zvlastni_priplatek_hruba, 9909.0)
        self.assertGreater(plan.zvlastni_priplatek_hruba, 0)
        # Součet vstupů = hpp (validate_plan)
        self.assertEqual(plan.assertions, [])
        # Zápis plného syncu: ZVLÁŠTNÍ bez svátku
        writes = build_flexi_writes(
            plan,
            osoba_id='71',
            hpp_hlav_id='104',
            dpp_hlav_id='105',
            components=[],
            smeny=[],
            hours_only=False,
        )
        zv = next(
            w for w in writes['mzdova-slozka']
            if w.get('cisMzdSloz') == 'code:ZVLÁŠTNÍ PŘÍPLATEK'
        )
        self.assertEqual(zv['castMzd'], '9909.0')
        svatek_p = next(
            w for w in writes['mzdova-slozka']
            if w.get('cisMzdSloz') == 'code:PŘIPLATEK ZA SVÁTEK'
        )
        self.assertEqual(svatek_p['castMzd'], '1076.0')


class BuildFlexiWritesTests(SimpleTestCase):
    def test_zaklad_fond_a_mzda_pomerova(self):
        plan = FlexiPayrollPlan(
            mesic='2026-11',
            rok=2026,
            mesic_cislo=11,
            user_id=2,
            jmeno='X',
            fondu_h=160.0,
            odpracovano_h_ucetni=237.5,
            smeny_h=225.5,
            dpp_hodiny=25.0,
            dpp_hruba=11999.0,
            dpp_sazba_h=479.96,
            hpp_hruba=52748.0,
            prescas_h=77.5,
            vikend_h=101.0,
            svatek_priplatek_hruba=1613.0,
            prescas_priplatek_hruba=2604.0,
            vikend_priplatek_hruba=1358.0,
            zvlastni_priplatek_hruba=11548.0,
            hpp_shifts=[ShiftInterval(datetime(2026, 11, 1, 8, 0), datetime(2026, 11, 1, 20, 0))],
            dpp_shifts=[
                ShiftInterval(datetime(2026, 11, 3, 8, 0), datetime(2026, 11, 3, 13, 0))
                for _ in range(5)
            ],
        )
        # oprav dpp_shifts hours
        plan.dpp_shifts = [
            ShiftInterval(datetime(2026, 11, d, 8, 0), datetime(2026, 11, d, 13, 0))
            for d in (3, 10, 12, 19, 20)
        ]
        components = [
            {
                'id': '1',
                'kod': 'FOND PRACOVNÍ DOBY',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '2',
                'kod': 'FOND V MĚSÍCI',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '3',
                'kod': 'FOND V MĚSÍCI',
                'pracPom': f'code:{FLEXI_DPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '4',
                'kod': 'MĚSÍČNÍ MZDA',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '4b',
                'kod': 'MĚSÍČNÍ MZDA ZÁKLAD',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '5',
                'kod': 'HODINOVÁ MZDA',
                'pracPom': f'code:{FLEXI_DPP_TYP}',
                'osoba': [{'id': '71'}],
            },
        ]
        smeny = [
            {'id': '4396', 'pracPom': f'code:{FLEXI_HPP_TYP}'},
            {'id': '4397', 'pracPom': f'code:{FLEXI_DPP_TYP}'},
        ]
        writes = build_flexi_writes(
            plan,
            osoba_id='71',
            hpp_hlav_id='104',
            dpp_hlav_id='105',
            components=components,
            smeny=smeny,
            hours_only=False,
        )
        by_id = {w['id']: w for w in writes['mzdova-slozka'] if 'id' in w}
        self.assertEqual(by_id['1']['hodiny'], '160.0')  # FOND PRACOVNÍ DOBY = zákonný fond
        self.assertEqual(by_id['2']['hodiny'], '225.5')  # FOND V MĚSÍCI ze směn
        # ZÁKLAD: jen zaklMzd=22400 (bez hodin/castMzd)
        self.assertEqual(by_id['4b']['zaklMzd'], '22400.0')
        self.assertNotIn('hodiny', by_id['4b'])
        self.assertNotIn('castMzd', by_id['4b'])
        # MĚSÍČNÍ MZDA: hodiny + castMzd=poměrná; zaklMzd zůstává 22400
        self.assertEqual(by_id['4']['hodiny'], '237.5')
        self.assertEqual(by_id['4']['castMzd'], '33250.0')
        self.assertEqual(by_id['4']['zaklMzd'], '22400.0')
        self.assertEqual(by_id['4']['castkaHod'], '140.00')
        self.assertEqual(by_id['5']['hodiny'], '25.0')
        self.assertEqual(by_id['5']['castMzd'], '11999.0')
        self.assertEqual(len(writes['smena']), 2)
        # ZVLÁŠTNÍ = jen zvlastni (11548), bez svátku 1613
        created_zv = [
            w for w in writes['mzdova-slozka']
            if w.get('cisMzdSloz') == 'code:ZVLÁŠTNÍ PŘÍPLATEK'
        ]
        self.assertEqual(len(created_zv), 1)
        self.assertEqual(created_zv[0]['castMzd'], '11548.0')
        self.assertNotEqual(created_zv[0]['castMzd'], '13161.0')  # 11548+1613

    def test_hours_only_skips_priplatky_a_zvlastni(self):
        plan = FlexiPayrollPlan(
            mesic='2026-11',
            rok=2026,
            mesic_cislo=11,
            user_id=2,
            jmeno='X',
            fondu_h=160.0,
            odpracovano_h_ucetni=100.0,
            smeny_h=100.0,
            dpp_hodiny=0.0,
            hpp_hruba=22400.0,
            svatek_priplatek_hruba=500.0,
            prescas_priplatek_hruba=100.0,
            vikend_priplatek_hruba=50.0,
            zvlastni_priplatek_hruba=7750.0,
            hpp_shifts=[
                ShiftInterval(datetime(2026, 11, d, 8, 0), datetime(2026, 11, d, 18, 0))
                for d in range(1, 11)
            ],
            dpp_shifts=[],
        )
        plan.smeny_h = round(sum(s.hours for s in plan.hpp_shifts), 4)
        components = [
            {
                'id': '1',
                'kod': 'FOND PRACOVNÍ DOBY',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '4',
                'kod': 'MĚSÍČNÍ MZDA',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
            {
                'id': '4b',
                'kod': 'MĚSÍČNÍ MZDA ZÁKLAD',
                'pracPom': f'code:{FLEXI_HPP_TYP}',
                'osoba': [{'id': '71'}],
            },
        ]
        writes = build_flexi_writes(
            plan,
            osoba_id='71',
            hpp_hlav_id='104',
            dpp_hlav_id='105',
            components=components,
            smeny=[],
            hours_only=True,
        )
        codes = {w.get('cisMzdSloz') for w in writes['mzdova-slozka']}
        updated_ids = {w['id'] for w in writes['mzdova-slozka'] if 'id' in w}
        self.assertIn('1', updated_ids)
        self.assertNotIn('code:ZVLÁŠTNÍ PŘÍPLATEK', codes)
        self.assertNotIn('code:PŘÍPLATEK ZA PŘESČAS', codes)
        self.assertNotIn('code:PŘIPLATEK ZA SVÁTEK', codes)


class ParseMesicTests(SimpleTestCase):
    def test_ok(self):
        self.assertEqual(parse_mesic('2026-11'), (2026, 11))

    def test_bad(self):
        with self.assertRaises(FlexiPayrollSyncError):
            parse_mesic('11/2026')
