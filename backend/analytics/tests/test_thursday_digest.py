"""Čtvrteční Slack přehled – počty a text zprávy."""
from datetime import date
from decimal import Decimal

from django.test import TestCase, override_settings

from analytics.thursday_digest import (
    bajtek_user,
    collect_thursday_counts,
    format_thursday_digest,
    resolve_digest_user,
)
from finance.models import NakladPolozka
from plans.models import KategorieZboziClaim
from users.models import WebUser


def _user(**kwargs):
    defaults = dict(
        id=8801,
        uzivatelske_jmeno='digest-user',
        jmeno='Test',
        prijmeni='Digest',
        heslo='x',
        role='ADMIN',
        aktivni=True,
        moduly=[],
    )
    defaults.update(kwargs)
    return WebUser.objects.create(**defaults)


class ThursdayDigestTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 10)
        self.seller = _user(id=8801, uzivatelske_jmeno='seller-digest', jmeno='Eva', prijmeni='Prodej')
        self.bajtek = _user(
            id=8802,
            uzivatelske_jmeno='bajtek',
            jmeno='Jan',
            prijmeni='Bajtek',
            email='jan.bajtek@mobilmajak.cz',
        )
        KategorieZboziClaim.objects.create(
            kod='P1', rok=2026, mesic=12, user=self.seller, zkontrolovano=False,
        )
        KategorieZboziClaim.objects.create(
            kod='P2', rok=2026, mesic=12, user=self.seller, zkontrolovano=True,
        )
        KategorieZboziClaim.objects.create(
            kod='P3', rok=2026, mesic=11, user=self.seller, zkontrolovano=False,
        )
        NakladPolozka.objects.create(
            datum=date(2026, 12, 1),
            rok=2026,
            mesic=12,
            castka=Decimal('-50'),
            typ_platby=NakladPolozka.TYP_PLATBY_ODCHOZI,
            stav=NakladPolozka.STAV_NEZARAZENO,
            zdroj=NakladPolozka.ZDROJ_FIO,
        )
        NakladPolozka.objects.create(
            datum=date(2026, 12, 2),
            rok=2026,
            mesic=12,
            castka=Decimal('-80'),
            typ_platby=NakladPolozka.TYP_PLATBY_ODCHOZI,
            stav=NakladPolozka.STAV_ZARAZENO,
            zdroj=NakladPolozka.ZDROJ_FIO,
        )

    def test_counts_match_screens(self):
        counts = collect_thursday_counts(self.day)
        self.assertEqual(counts['audit_mesic'], 1)
        self.assertEqual(counts['audit_starsi'], 1)
        self.assertEqual(counts['nezarazene'], 1)
        self.assertEqual(counts['mesic_label'], 'prosinec 2026')

    @override_settings(MOBILMAJAK_APP_URL='https://mobilmajak.com')
    def test_format_includes_both_counts_and_links(self):
        text = format_thursday_digest(collect_thursday_counts(self.day))
        self.assertIn('Kategorie zboží – k auditu', text)
        self.assertIn('(prosinec 2026): 1', text)
        self.assertIn('Starší měsíce ještě nezkontrolované: 1', text)
        self.assertIn('Finance – nezařazené náklady:* 1', text)
        self.assertIn('https://mobilmajak.com/kategorie-zbozi/audit', text)
        self.assertIn('https://mobilmajak.com/finance/platby', text)
        self.assertNotIn('Test čtvrtečního přehledu', text)

    @override_settings(MOBILMAJAK_APP_URL='https://mobilmajak.com')
    def test_format_test_header(self):
        text = format_thursday_digest(collect_thursday_counts(self.day), test=True)
        self.assertIn('Test čtvrtečního přehledu', text)
        self.assertIn('Janu Bajtkovi', text)

    def test_bajtek_and_named_user(self):
        self.assertEqual(bajtek_user().id, self.bajtek.id)
        markovic = _user(
            id=999,
            uzivatelske_jmeno='markovic',
            jmeno='Martin',
            prijmeni='Markovič',
        )
        self.assertEqual(resolve_digest_user('markovic').id, markovic.id)
        self.assertEqual(resolve_digest_user('Martin Markovič').id, markovic.id)
        self.assertEqual(resolve_digest_user('Bajtek').id, self.bajtek.id)
