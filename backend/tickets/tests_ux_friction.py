from datetime import timedelta

from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tickets.models import Ticket
from tickets import views
from tickets.views import (
    UX_FRICTION_API_ERROR_GLOBAL_MAX_PER_10MIN,
    UX_FRICTION_GLOBAL_MAX_PER_HOUR,
    UX_FRICTION_MAX_PER_USER_PER_DAY,
    _ux_fingerprint,
    _ux_normalize_detail,
)
from users.models import WebUser


class UxFrictionNormalizeTests(SimpleTestCase):
    def test_api_error_detail_ignored_for_dedup(self):
        self.assertEqual(_ux_normalize_detail('api_error', 'GET /x → HTTP 500 (3×)'), '')

    def test_api_error_fingerprint_stable_across_endpoints(self):
        a = _ux_fingerprint(1, 'api_error', '/leaderboard', '', 'GET /a → HTTP 500')
        b = _ux_fingerprint(1, 'api_error', '/leaderboard', '', 'GET /b → HTTP 502')
        self.assertEqual(a, b)

    def test_limits_are_tight(self):
        self.assertLessEqual(UX_FRICTION_MAX_PER_USER_PER_DAY, 3)
        self.assertLessEqual(UX_FRICTION_GLOBAL_MAX_PER_HOUR, 15)
        self.assertLessEqual(UX_FRICTION_API_ERROR_GLOBAL_MAX_PER_10MIN, 5)


class UxFrictionReportTests(TestCase):
    def setUp(self):
        self.user = WebUser.objects.create(
            id=910001,
            uzivatelske_jmeno='ux_test',
            jmeno='Ux',
            prijmeni='Test',
            heslo='x',
            role='PRODEJCE',
            aktivni=True,
            moduly=[],
        )

    def test_global_hourly_skip(self):
        tickets = [
            Ticket(
                nazev=f'[UX] seed {i}',
                popis=f'fp:seed{i}',
                autor_id=self.user.id,
                autor_jmeno='Ux Test',
            )
            for i in range(UX_FRICTION_GLOBAL_MAX_PER_HOUR)
        ]
        Ticket.objects.bulk_create(tickets)
        Ticket.objects.filter(nazev__startswith='[UX] seed').update(
            vytvoreno=timezone.now() - timedelta(minutes=10),
        )

        factory = APIRequestFactory()
        request = factory.post('/api/tickets/ux-friction/', {
            'kind': 'rage_click',
            'route': '/home',
            'screen': 'home',
            'detail': 'test',
        }, format='json')
        force_authenticate(request, user=self.user)
        response = views.ux_friction_report(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data.get('skipped'))
        self.assertEqual(response.data.get('reason'), 'global_hourly_limit')
