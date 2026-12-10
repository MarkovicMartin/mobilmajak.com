from datetime import date, time
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from shifts.models import Smena, VyjezdNavrh
from shifts.servis_zauceni import (
    ServisZauceniChyba,
    pripomen_zauceni_den_pred,
    seznam_volnych,
    zaloz_kapacitu,
    zablokovat,
)
from shifts.vyjezd import potvrdit_navrh, store_key
from stores.models import Prodejna
from stores.oteviraci_doba_utils import DNY_KLICE, default_oteviraci_doba
from users.models import WebUser


def _hours(open_weekdays=None):
    cfg = default_oteviraci_doba()
    cfg['stejne_pro_vsechny'] = False
    weekdays = set(range(7)) if open_weekdays is None else set(open_weekdays)
    for index, key in enumerate(DNY_KLICE):
        if index in weekdays:
            cfg['dny'][key] = {'od': '09:00', 'do': '18:00'}
        else:
            cfg['dny'][key] = {'zavreno': True}
    return cfg


class ServisZauceniTests(TestCase):
    def setUp(self):
        self.today = date(2026, 11, 10)
        self.slot_day = date(2026, 11, 20)
        self.stores = {}
        for nazev, kratky in (
            ('Vsetín', 'VS'),
            ('Přerov', 'PR'),
            ('Globus', 'GL'),
            ('Senimo', 'SE'),
            ('Zlín - Čepkov', 'ZL'),
        ):
            store = Prodejna.objects.create(
                nazev=nazev,
                nazev_kratkiy=kratky,
                aktivni=True,
                oteviraci_doba=_hours(),
            )
            self.stores[store_key(nazev) if nazev != 'Zlín - Čepkov' else 'zlin'] = store
        # pool_key for Zlín - Čepkov should be zlin
        self.stores['zlin'] = next(s for s in Prodejna.objects.all() if 'Zlín' in s.nazev or 'zlin' in store_key(s.nazev))
        self.globus_store = self.stores['globus']
        self.zlin_store = self.stores['zlin']
        self.vedouci = self._user(
            92001, 'gabriel', 'Gabriel', 'Šimon', self.globus_store, role='VEDOUCI',
            servis_uroven='plny',
        )
        self.globus_store.vedouci_user_id = self.vedouci.id
        self.globus_store.save(update_fields=['vedouci_user_id'])
        self.kovacik = self._user(
            92007, 'Kovacik', 'Kováčik', 'Lukáš', self.zlin_store, role='VEDOUCI',
            servis_uroven='plny',
        )
        self.zlin_store.vedouci_user_id = self.kovacik.id
        self.zlin_store.save(update_fields=['vedouci_user_id'])
        self.admin = self._user(92002, 'sz.admin', 'Admin', 'Ada', None, role='ADMIN')
        self.markovic = self._user(
            999, 'markovic', 'Markovič', 'Martin', None, role='ADMIN', servis_uroven='plny',
        )
        self.jiny_vedouci = self._user(
            92003, 'sz.ved2', 'Vedoucí', 'Vsetín', self.stores['vsetin'], role='VEDOUCI',
        )
        self.zauceni = self._user(
            92004, 'sz.zauc', 'Zaučený', 'Petr', self.stores['vsetin'],
            servis_uroven='zauceni',
        )
        self.zadna = self._user(
            92005, 'sz.zadna', 'Bezservisu', 'Jana', self.stores['prerov'],
            servis_uroven='zadna',
        )
        self.plny = self._user(
            92006, 'sz.plny', 'Plný', 'Servis', self.stores['prerov'],
            servis_uroven='plny',
        )
        self.client = APIClient()

    def _user(self, pk, username, prijmeni, jmeno, store, role='PRODEJCE', servis_uroven='zadna'):
        return WebUser.objects.create(
            id=pk,
            uzivatelske_jmeno=username,
            jmeno=jmeno,
            prijmeni=prijmeni,
            heslo='x',
            role=role,
            aktivni=True,
            prodejna_id=store.id if store else None,
            servis_uroven=servis_uroven,
        )

    def _freeze_today(self):
        real = date

        class FakeDate(real):
            @classmethod
            def today(cls):
                return self.today

        return mock.patch('shifts.servis_zauceni.date', FakeDate)

    def _make_slot(self, day=None, kapacita=1, by=None):
        day = day or self.slot_day
        by = by or self.vedouci
        with self._freeze_today():
            return zaloz_kapacitu(by, day, kapacita=kapacita)

    def test_default_zaucovatel_je_kdo_pridava(self):
        self.client.force_authenticate(user=self.vedouci)
        with self._freeze_today():
            res = self.client.get('/api/shifts/servis-zauceni/kapacity/', {'mesic': '2026-11'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data.get('default_zaucovatel_id'), self.vedouci.id)
        self.assertIn('Gabriel', res.data.get('zaucovatel_jmeno', ''))
        serie_ids = {row['id'] for row in res.data.get('serie_zaucitelu', [])}
        self.assertIn(self.vedouci.id, serie_ids)
        self.assertIn(self.kovacik.id, serie_ids)
        self.assertIn(self.markovic.id, serie_ids)

        with self._freeze_today():
            slot = zaloz_kapacitu(
                self.kovacik, self.slot_day, prodejna_id=self.zlin_store.id,
            )
        self.assertEqual(slot.zaucovatel_id, self.kovacik.id)
        self.client.force_authenticate(user=self.zauceni)
        with self._freeze_today():
            volne = self.client.get('/api/shifts/servis-zauceni/volne/')
        self.assertEqual(volne.status_code, 200)
        row = next(r for r in volne.data['polozky'] if r['id'] == slot.id)
        self.assertIn('Kováčik', row['zaucovatel_jmeno'])
        self.assertIn('Zlín', row['prodejna_nazev'])

    def test_zaucovatel_lze_vybrat_ze_serie(self):
        self.client.force_authenticate(user=self.vedouci)
        with self._freeze_today():
            res = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {
                    'datum': self.slot_day.isoformat(),
                    'kapacita': 1,
                    'zaucovatel_id': self.markovic.id,
                },
                format='json',
            )
        self.assertEqual(res.status_code, 201, res.data)
        row = res.data['polozky'][0]
        self.assertEqual(row['zaucovatel_id'], self.markovic.id)
        self.assertIn('Markovič', row['zaucovatel_jmeno'])

    def test_bulk_kapacity_vytvori_vic_dnu(self):
        self.client.force_authenticate(user=self.vedouci)
        days = [date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20)]
        with self._freeze_today():
            res = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {'datumy': [d.isoformat() for d in days], 'kapacita': 1},
                format='json',
            )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['vytvoreno'], 3)
        self.assertEqual(len(res.data['polozky']), 3)

        with self._freeze_today():
            again = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {'datumy': [days[0].isoformat(), date(2026, 11, 21).isoformat()]},
                format='json',
            )
        self.assertEqual(again.status_code, 201, again.data)
        self.assertEqual(again.data['vytvoreno'], 1)
        self.assertEqual(again.data['preskoceno'], 1)

    def test_kapacitu_zalozí_jen_admin_a_vedouci_globus(self):
        self.client.force_authenticate(user=self.jiny_vedouci)
        with self._freeze_today():
            res = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {'datum': self.slot_day.isoformat(), 'kapacita': 1},
                format='json',
            )
        self.assertEqual(res.status_code, 403)

        self.client.force_authenticate(user=self.vedouci)
        with self._freeze_today():
            res = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {'datum': self.slot_day.isoformat(), 'kapacita': 1},
                format='json',
            )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(len(res.data['polozky']), 1)

        self.client.force_authenticate(user=self.admin)
        with self._freeze_today():
            res = self.client.post(
                '/api/shifts/servis-zauceni/kapacity/',
                {'datum': date(2026, 11, 21).isoformat(), 'kapacita': 1},
                format='json',
            )
        self.assertEqual(res.status_code, 201, res.data)

    def test_blokace_nahrazuje_klasicky_navrh(self):
        slot = self._make_slot()
        VyjezdNavrh.objects.create(
            user=self.zauceni,
            mesic=date(2026, 11, 1),
            datum=date(2026, 11, 5),
            prodejna=self.stores['prerov'],
            typ=VyjezdNavrh.TYP_PRODEJNA,
            stav=VyjezdNavrh.STAV_NAVRH,
        )
        classic2 = VyjezdNavrh.objects.create(
            user=self.zauceni,
            mesic=date(2026, 11, 1),
            datum=date(2026, 11, 12),
            prodejna=self.stores['prerov'],
            typ=VyjezdNavrh.TYP_PRODEJNA,
            stav=VyjezdNavrh.STAV_NAVRH,
        )
        with self._freeze_today():
            navrh = zablokovat(self.zauceni, slot.id)
        classic2.refresh_from_db()
        self.assertEqual(classic2.stav, VyjezdNavrh.STAV_ZRUSENO)
        self.assertEqual(navrh.typ, VyjezdNavrh.TYP_SERVIS_ZAUCENI)
        self.assertEqual(navrh.prodejna_id, self.globus_store.id)
        self.assertEqual(
            VyjezdNavrh.objects.filter(
                user=self.zauceni,
                stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
            ).count(),
            2,
        )

    def test_plny_slot_odmitne_dalsi(self):
        slot = self._make_slot(kapacita=1)
        with self._freeze_today():
            zablokovat(self.zauceni, slot.id)
            with self.assertRaises(ServisZauceniChyba) as ctx:
                zablokovat(self.zadna, slot.id)
        self.assertIn('plný', str(ctx.exception).lower())

    def test_plny_servis_nevidi_ani_neblokuje(self):
        slot = self._make_slot()
        self.client.force_authenticate(user=self.plny)
        with self._freeze_today():
            res = self.client.get('/api/shifts/servis-zauceni/volne/')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.data['muze_blokovat'])
        self.assertEqual(res.data['polozky'], [])

        with self._freeze_today():
            bad = self.client.post(
                '/api/shifts/servis-zauceni/zablokovat/',
                {'kapacita_id': slot.id},
                format='json',
            )
        self.assertEqual(bad.status_code, 400)

    def test_zauceni_vidi_volne_a_potvrzeni_udela_servis_smenu(self):
        slot = self._make_slot()
        self.client.force_authenticate(user=self.zauceni)
        with self._freeze_today():
            res = self.client.get('/api/shifts/servis-zauceni/volne/')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data['muze_blokovat'])
        self.assertEqual(len(res.data['polozky']), 1)

        with self._freeze_today():
            book = self.client.post(
                '/api/shifts/servis-zauceni/zablokovat/',
                {'kapacita_id': slot.id},
                format='json',
            )
        self.assertEqual(book.status_code, 200, book.data)
        navrh = VyjezdNavrh.objects.get(id=book.data['navrh_id'])
        smena = potvrdit_navrh(navrh)
        self.assertEqual(smena.pozice_smeny, 'servis')
        self.assertEqual(smena.prodejna_id, self.globus_store.id)
        self.assertIn('zaučování', smena.poznamka.lower())

    def test_potvrzena_kvota_blokuje_nahradu(self):
        slot = self._make_slot()
        for day in (date(2026, 11, 5), date(2026, 11, 12)):
            smena = Smena.objects.create(
                user=self.zadna,
                prodejna=self.stores['vsetin'],
                datum=day,
                cas_od=time(9, 0),
                cas_do=time(18, 0),
                typ_smeny='prace',
                pozice_smeny='prodej',
            )
            VyjezdNavrh.objects.create(
                user=self.zadna,
                mesic=date(2026, 11, 1),
                datum=day,
                prodejna=self.stores['vsetin'],
                typ=VyjezdNavrh.TYP_PRODEJNA,
                stav=VyjezdNavrh.STAV_POTVRZENO,
                smena=smena,
            )
        with self._freeze_today():
            with self.assertRaises(ServisZauceniChyba) as ctx:
                zablokovat(self.zadna, slot.id)
        self.assertIn('potvrzen', str(ctx.exception).lower())

    def test_prihlaseni_nejpozdeji_7_dni(self):
        brzy = self._make_slot(day=date(2026, 11, 16))
        with self._freeze_today():
            with self.assertRaises(ServisZauceniChyba) as ctx:
                zablokovat(self.zauceni, brzy.id)
            volne = seznam_volnych(self.zauceni)
        self.assertIn('7 dní', str(ctx.exception))
        self.assertFalse(any(row['id'] == brzy.id for row in volne['polozky']))

        vcas = self._make_slot(day=date(2026, 11, 17))
        with self._freeze_today():
            navrh = zablokovat(self.zauceni, vcas.id)
        self.assertEqual(navrh.datum, date(2026, 11, 17))

    def test_slack_pri_prihlaseni_a_den_pred(self):
        slot = self._make_slot()
        with self._freeze_today(), \
                mock.patch('tasks.slack_notify.slack_user_id_for_web_user', return_value='UGAB'), \
                mock.patch('tasks.slack_notify.send_slack_dm', return_value=True) as dm:
            zablokovat(self.zauceni, slot.id)
        self.assertEqual(dm.call_args[0][0], 'UGAB')
        self.assertIn('Zaučený Petr', dm.call_args[0][1])
        self.assertIn('20. 11. 2026', dm.call_args[0][1])
        self.assertIn('Globus', dm.call_args[0][1])

        zitra = date(2026, 11, 11)
        slot_zitra = self._make_slot(day=zitra)
        navrh = VyjezdNavrh.objects.create(
            user=self.zadna,
            mesic=date(2026, 11, 1),
            datum=zitra,
            prodejna=self.globus_store,
            typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
            kapacita=slot_zitra,
            stav=VyjezdNavrh.STAV_NAVRH,
        )
        with mock.patch('tasks.slack_notify.slack_user_id_for_web_user', return_value='UGAB'), \
                mock.patch('tasks.slack_notify.send_slack_dm', return_value=True) as dm:
            poprve = pripomen_zauceni_den_pred(self.today)
        self.assertEqual(poprve['odeslano'], 1)
        self.assertIn('Bezservisu Jana', poprve['zpravy'][0])
        self.assertIn('11. 11. 2026', poprve['zpravy'][0])
        navrh.refresh_from_db()
        self.assertIsNotNone(navrh.slack_den_pred_at)
        with mock.patch('tasks.slack_notify.send_slack_dm', return_value=True) as dm:
            podruhe = pripomen_zauceni_den_pred(self.today)
        self.assertEqual(podruhe['odeslano'], 0)
        self.assertFalse(dm.called)
