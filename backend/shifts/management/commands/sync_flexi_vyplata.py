"""Sync podkladů výplaty (fond, směny, DPP/HPP) do ABRA Flexi.

Default je dry-run. Zápis jen s --apply po úspěšných assertech.
"""
from django.core.management.base import BaseCommand, CommandError

from shifts.flexi_payroll_sync import (
    FlexiPayrollSyncError,
    format_plan_report,
    sync_user_month,
)


class Command(BaseCommand):
    help = (
        'Připraví / zapíše výplatu uživatele do Flexi (směny + mzdové složky). '
        'Bez --apply jen náhled a asserty.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--mesic', required=True, help='YYYY-MM')
        parser.add_argument(
            '--user',
            required=True,
            help='WebUser id, příjmení nebo uzivatelske_jmeno',
        )
        parser.add_argument(
            '--osbcis',
            default='',
            help='Override Flexi osobní číslo (např. "HPP 28")',
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Zapsat do Flexi (bez tohoto přepínače jen dry-run)',
        )
        parser.add_argument(
            '--full',
            action='store_true',
            help='Zapsat i příplatky/zvláštní (default je hours-only vstupy)',
        )

    def handle(self, *args, **options):
        try:
            result = sync_user_month(
                mesic=options['mesic'],
                user_ref=options['user'],
                osbcis=(options.get('osbcis') or '').strip() or None,
                apply=bool(options['apply']),
                hours_only=not bool(options.get('full')),
            )
        except FlexiPayrollSyncError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            # FlexiError a síť
            raise CommandError(str(exc)) from exc

        self.stdout.write(format_plan_report(result))
        if not options['apply']:
            self.stdout.write(self.style.WARNING('Dry-run — nic nezapsáno. Pro zápis přidej --apply.'))
        else:
            self.stdout.write(self.style.SUCCESS('Zapsáno do Flexi.'))
            stats = []
            for key, payload in (result.get('flexi_results') or {}).items():
                s = (payload or {}).get('stats') or {}
                stats.append(
                    f"{key}: updated={s.get('updated')} created={s.get('created')} failed={s.get('failed')}"
                )
            if stats:
                self.stdout.write('\n'.join(stats))
