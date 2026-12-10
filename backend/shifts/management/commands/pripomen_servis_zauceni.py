"""Slack zaučovateli den před směnou zaučování servisu.

Spouštění (cron, ráno):
    python manage.py pripomen_servis_zauceni
"""
from datetime import datetime

from django.core.management.base import BaseCommand

from shifts.servis_zauceni import pripomen_zauceni_den_pred


class Command(BaseCommand):
    help = 'Pošle zaučovateli Slack, kdo je zítra přihlášený na jeho zaučení.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Jen vypsat texty, nic neposílat',
        )
        parser.add_argument(
            '--datum',
            default='',
            help='Dnešek YYYY-MM-DD (jinak skutečné dnešní datum)',
        )

    def handle(self, *args, **options):
        raw = (options.get('datum') or '').strip()
        dnes = None
        if raw:
            try:
                dnes = datetime.strptime(raw, '%Y-%m-%d').date()
            except ValueError:
                self.stderr.write('Neplatný formát --datum (očekáváno YYYY-MM-DD).')
                return
        result = pripomen_zauceni_den_pred(dnes, odeslat=not options['dry_run'])
        if not result['zpravy']:
            self.stdout.write('Žádné zaučení na zítra.')
            return
        for text in result['zpravy']:
            self.stdout.write(text)
        if options['dry_run']:
            self.stdout.write(f"Dry-run: {result['skupin']} zpráv.")
            return
        self.stdout.write(self.style.SUCCESS(
            f"Odesláno {result['odeslano']}/{result['skupin']}."
        ))
