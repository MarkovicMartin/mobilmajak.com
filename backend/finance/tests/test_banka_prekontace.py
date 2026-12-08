"""Předkontace banky/pokladny – jen návrh a bezpečný apply."""
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from finance import views
from finance.banka_prekontace import (
    COMGATE,
    GLOBAL_PAYMENTS,
    VYKUPKA,
    apply_jeden,
    dry_run_jeden,
    klasifikuj_pohyb,
    seznam_navrhu,
)
from finance.models import NakladPolozka
from users.models import WebUser


class KlasifikaceTests(TestCase):
    _seq = 0

    def _p(self, **kwargs):
        KlasifikaceTests._seq += 1
        data = dict(
            datum=date(2026, 11, 10),
            rok=2026,
            mesic=11,
            castka=Decimal('-100'),
            zdroj=NakladPolozka.ZDROJ_FIO,
            popis='',
            zprava='',
            vs='',
        )
        data.update(kwargs)
        if 'fio_id' not in kwargs:
            data['fio_id'] = f'test:prekontace:{KlasifikaceTests._seq}'
        return NakladPolozka.objects.create(**data)

    def test_comgate_gp_vykupka(self):
        self.assertEqual(klasifikuj_pohyb(self._p(popis='Comgate CZ12345')).get('proti_ucet'), COMGATE)
        self.assertEqual(
            klasifikuj_pohyb(self._p(popis='Global Payments settlement', fio_id='t:gp')).get('proti_ucet'),
            GLOBAL_PAYMENTS,
        )
        self.assertEqual(
            klasifikuj_pohyb(self._p(popis='Uhrada vykupky', fio_id='t:vyk')).get('proti_ucet'),
            VYKUPKA,
        )

    def test_codaruina_prevod_ne_splatka(self):
        prevod = klasifikuj_pohyb(self._p(zprava='Codaruina s.r.o.', fio_id='t:cod1'))
        self.assertEqual(prevod['proti_ucet'], '261222')
        splatka = klasifikuj_pohyb(self._p(
            zprava='Codaruina s.r.o. - Splátka úvěru', fio_id='t:cod2',
        ))
        self.assertFalse(splatka['lze_navrhnout'])

    def test_pokladna_eu_a_repre(self):
        eu = klasifikuj_pohyb(self._p(
            zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA,
            popis='Manuální výdej Partner EU zboží',
            fio_id='symplio:pre:1',
        ))
        self.assertEqual(eu['proti_ucet'], '504001')
        self.assertEqual(eu['clen_dph'], '03-04, 43-44')
        repre = klasifikuj_pohyb(self._p(
            zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA,
            popis='Manuální výdej repre oběd',
            fio_id='symplio:pre:2',
        ))
        self.assertEqual(repre['proti_ucet'], '513')

    def test_seznam_jen_s_navrhem(self):
        self._p(popis='Comgate', fio_id='t:list1')
        self._p(popis='Něco neznámého', fio_id='t:list2')
        rows = seznam_navrhu(rok=2026, mesic=11)
        self.assertTrue(any(r['navrh']['kod'] == 'comgate' for r in rows))
        self.assertFalse(any('neznám' in (r['popis'] or '').lower() for r in rows))


class ApplySafetyTests(TestCase):
    def setUp(self):
        self.polozka = NakladPolozka.objects.create(
            datum=date(2026, 11, 12),
            rok=2026,
            mesic=11,
            castka=Decimal('500'),
            zdroj=NakladPolozka.ZDROJ_FIO,
            popis='Comgate vyuctovani',
            vs='998877',
            fio_id='t:apply1',
        )

    @patch('finance.banka_prekontace.is_flexi_sync_enabled', return_value=True)
    @patch('finance.banka_prekontace.get_flexi_config', return_value={'base_url': 'x', 'company': 'c', 'username': 'u', 'password': 'p'})
    @patch('finance.banka_prekontace.FlexiClient')
    def test_dry_run_nenajde_hotovy(self, client_cls, *_):
        client = MagicMock()
        client.get_evidence.return_value = [{
            'id': '11', 'kod': 'B1', 'varSym': '998877',
            'protiUcet': 'code:315920', 'popis': 'Comgate',
        }]
        client_cls.return_value = client
        result = dry_run_jeden(self.polozka.id)
        self.assertTrue(result['dry_run'])
        self.assertFalse(result['zapsano'])
        self.assertTrue((result.get('flexi') or {}).get('uz_hotovo'))

    @patch('finance.banka_prekontace.is_flexi_sync_enabled', return_value=True)
    @patch('finance.banka_prekontace.get_flexi_config', return_value={'base_url': 'x', 'company': 'c', 'username': 'u', 'password': 'p'})
    @patch('finance.banka_prekontace.FlexiClient')
    def test_apply_jen_neuplny(self, client_cls, *_):
        client = MagicMock()
        client.get_evidence.side_effect = [
            [{'id': '22', 'kod': 'B2', 'varSym': '998877', 'protiUcet': '', 'popis': 'Comgate'}],
            [{'id': '22', 'kod': 'B2', 'protiUcet': '', 'popis': 'Comgate'}],
        ]
        client_cls.return_value = client
        result = apply_jeden(self.polozka.id)
        self.assertTrue(result['zapsano'])
        client.update_record.assert_called_once()
        args = client.update_record.call_args.args
        self.assertEqual(args[0], 'banka')
        self.assertEqual(str(args[1]), '22')
        self.assertEqual(args[2]['protiUcet'], 'code:315920')

    @patch('finance.banka_prekontace.is_flexi_sync_enabled', return_value=True)
    @patch('finance.banka_prekontace.get_flexi_config', return_value={'base_url': 'x', 'company': 'c', 'username': 'u', 'password': 'p'})
    @patch('finance.banka_prekontace.FlexiClient')
    def test_apply_odmitne_bez_shody(self, client_cls, *_):
        client = MagicMock()
        client.get_evidence.return_value = []
        client_cls.return_value = client
        result = apply_jeden(self.polozka.id)
        self.assertFalse(result['zapsano'])
        client.update_record.assert_not_called()


class ApiTests(TestCase):
    def setUp(self):
        self.admin = WebUser.objects.create(
            id=9601,
            uzivatelske_jmeno='prekontace',
            jmeno='Pre',
            prijmeni='Kontace',
            heslo='x',
            role='ADMIN',
            aktivni=True,
            moduly=[],
        )
        self.factory = APIRequestFactory()
        self.polozka = NakladPolozka.objects.create(
            datum=date(2026, 11, 13),
            rok=2026,
            mesic=11,
            castka=Decimal('-10'),
            zdroj=NakladPolozka.ZDROJ_FIO,
            popis='Comgate test',
            fio_id='t:api1',
        )

    def test_seznam_a_confirm_povinne(self):
        req = self.factory.get('/finance/ucetni/prekontace/', {'rok': 2026, 'mesic': 11})
        force_authenticate(req, user=self.admin)
        resp = views.ucetni_prekontace_seznam(req)
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.data['pocet'], 1)

        req2 = self.factory.post(
            f'/finance/ucetni/prekontace/{self.polozka.id}/apply/',
            {},
            format='json',
        )
        force_authenticate(req2, user=self.admin)
        resp2 = views.ucetni_prekontace_apply(req2, polozka_id=self.polozka.id)
        self.assertEqual(resp2.status_code, 400)
        self.assertIn('confirm', resp2.data['error'])
