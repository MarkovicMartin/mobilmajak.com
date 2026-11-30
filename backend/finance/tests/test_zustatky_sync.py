import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase

from finance.models import FinanceZustatek
from finance.symplio_pokladna_stav import import_stav_pokladen_file
from finance.zustatky import period_zustatky


class SymplioPokladnaStavTests(TestCase):
    def test_importuje_hotovost_z_json(self):
        payload = {
            'source': 'symplio:Pokladna_Stavy',
            'rows': [
                {'label': 'Olomouc - Senimo', 'hotovost': 26938},
                {'label': 'Pokladna Lucka', 'hotovost': 165},
                {'label': 'Celkem', 'hotovost': 229272.88},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stav-pokladen.json'
            path.write_text(json.dumps(payload), encoding='utf-8')
            result = import_stav_pokladen_file(path, as_of=date(2026, 11, 30))
        self.assertEqual(result['saved'], 2)
        self.assertEqual(
            FinanceZustatek.objects.get(label='Olomouc - Senimo').castka,
            Decimal('26938'),
        )
        self.assertEqual(
            FinanceZustatek.objects.get(label='Pokladna Lucka').prodejna_id,
            2,
        )

    def test_importuje_history_snapshots(self):
        payload = {
            'snapshots': [
                {
                    'datum': '2026-10-31',
                    'rows': [{'label': 'Olomouc - Senimo', 'hotovost': 20294}],
                },
                {
                    'datum': '2026-11-30',
                    'rows': [{'label': 'Olomouc - Senimo', 'hotovost': 26938}],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stav-pokladen-history.json'
            path.write_text(json.dumps(payload), encoding='utf-8')
            result = import_stav_pokladen_file(path)
        self.assertEqual(result['saved'], 2)
        self.assertEqual(
            FinanceZustatek.objects.get(datum=date(2026, 10, 31)).castka,
            Decimal('20294'),
        )


class PeriodCelkemTests(TestCase):
    def test_celkem_secte_ucty_a_pokladny(self):
        FinanceZustatek.objects.create(
            datum=date(2026, 10, 31),
            typ=FinanceZustatek.TYP_RAIFFEISEN,
            label='0155',
            castka=Decimal('100'),
        )
        FinanceZustatek.objects.create(
            datum=date(2026, 11, 15),
            typ=FinanceZustatek.TYP_RAIFFEISEN,
            label='0155',
            castka=Decimal('150'),
        )
        FinanceZustatek.objects.create(
            datum=date(2026, 10, 31),
            typ=FinanceZustatek.TYP_POKLADNA,
            label='Šternberk',
            castka=Decimal('40'),
            prodejna_id=6,
        )
        FinanceZustatek.objects.create(
            datum=date(2026, 11, 20),
            typ=FinanceZustatek.TYP_POKLADNA,
            label='Šternberk',
            castka=Decimal('55'),
            prodejna_id=6,
        )
        data = period_zustatky(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(data['celkem_zacatek'], 140.0)
        self.assertEqual(data['celkem_konec'], 205.0)


class FioBalanceFallbackTests(TestCase):
    @patch('finance.bank_import.time.sleep')
    @patch('finance.bank_import.fetch_all_balances')
    @patch('finance.bank_import.get_rb_import_status', return_value={'available': False, 'message': 'off'})
    @patch('finance.bank_import.get_fio_import_status', return_value={'available': True, 'message': ''})
    @patch('finance.bank_import.fetch_fio_periods')
    def test_bez_period_balance_stahne_last(self, fetch_periods, _fio, _rb, fetch_last, sleep):
        from finance.bank_import import run_bank_import

        fetch_periods.return_value = ([], [], [])
        fetch_last.return_value = [{
            'datum': date(2026, 11, 30),
            'castka': Decimal('12.34'),
            'mena': 'CZK',
            'account_label': 'MajakCom_API',
        }]
        result = run_bank_import(date(2026, 11, 28), date(2026, 11, 30), banks='fio')
        sleep.assert_called_once()
        fetch_last.assert_called_once()
        self.assertEqual(result['fio']['balances'], 1)
        self.assertEqual(result['fio']['balance_source'], 'last')
        saved = FinanceZustatek.objects.get()
        self.assertEqual(saved.typ, FinanceZustatek.TYP_FIO)
        self.assertEqual(saved.castka, Decimal('12.34'))
