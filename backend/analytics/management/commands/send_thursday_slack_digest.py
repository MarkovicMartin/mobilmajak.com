"""Čtvrteční Slack DM: k auditu v kategoriích zboží a nezařazené náklady.

Cron (každý čtvrtek 9:00, Europe/Prague):
    python manage.py send_thursday_slack_digest

Příjemce: Jan Bajtek. Test na někoho jiného: --user markovic --test
"""
from django.core.management.base import BaseCommand, CommandError

from analytics.slack_report import send_daily_report_dm
from analytics.thursday_digest import (
    bajtek_user,
    collect_thursday_counts,
    format_thursday_digest,
    resolve_digest_user,
)
from tasks.slack_notify import _bot_token


class Command(BaseCommand):
    help = 'Pošle Slack DM s počtem k auditu a nezařazených nákladů (výchozí: Jan Bajtek).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--user',
            help='Příjemce místo Bajtka (přihlašovací jméno, příjmení, nebo jméno a příjmení)',
        )
        parser.add_argument(
            '--test',
            action='store_true',
            help='Do zprávy doplní, že jde o test před nasazením',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Jen vypsat text a příjemce, nic neodesílat',
        )

    def handle(self, *args, **options):
        if options.get('user'):
            user = resolve_digest_user(options['user'])
            if not user:
                raise CommandError(f"Uživatel '{options['user']}' nenalezen.")
        else:
            user = bajtek_user()
            if not user:
                raise CommandError('Aktivní uživatel Bajtek nenalezen.')

        text = format_thursday_digest(collect_thursday_counts(), test=bool(options.get('test')))
        self.stdout.write(text)
        self.stdout.write('')
        self.stdout.write(
            f"Příjemce: {user.jmeno} {user.prijmeni} (#{user.id}, {user.uzivatelske_jmeno})"
        )

        if options['dry_run']:
            self.stdout.write(self.style.WARNING('Dry-run – nic se neodeslalo.'))
            return

        if not _bot_token():
            raise CommandError('SLACK_BOT_TOKEN není nastaven.')

        if not send_daily_report_dm(user, text):
            raise CommandError(
                f'DM se neodeslala ({user.uzivatelske_jmeno}). Zkontroluj Slack e-mail v profilu.'
            )
        self.stdout.write(self.style.SUCCESS('DM odeslána.'))
