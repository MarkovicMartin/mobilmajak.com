"""Shadow porovnání výplaty app ↔ Flexi (jen čtení, bez zápisu)."""
from django.core.management.base import BaseCommand, CommandError

from shifts.flexi_payroll_sync import (
    FlexiPayrollSyncError,
    format_shadow_report,
    shadow_compare_month,
    shadow_compare_user_month,
)


class Command(BaseCommand):
    help = (
        'SHADOW: app vstupy (fond/odprac/mzda/DPP) vs aktuální Flexi. '
        'Nic nezapisuje. Příplatky bere ABRA — diff je podklad k ladění.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--mesic', required=True, help='YYYY-MM')
        parser.add_argument(
            '--user',
            default='',
            help='Jen jeden uživatel (id / příjmení / username). Bez = všichni HPP.',
        )
        parser.add_argument('--osbcis', default='', help='Override Flexi os. číslo')

    def handle(self, *args, **options):
        mesic = options['mesic']
        user_ref = (options.get('user') or '').strip()
        osbcis = (options.get('osbcis') or '').strip() or None
        try:
            if user_ref:
                self.stdout.write(f'Shadow {mesic} / {user_ref}…')
                rows = [shadow_compare_user_month(
                    mesic=mesic, user_ref=user_ref, osbcis=osbcis,
                )]
            else:
                self.stdout.write(f'Shadow {mesic} — všichni HPP (1× preview + Flexi GET)…')
                rows = shadow_compare_month(mesic=mesic)
        except FlexiPayrollSyncError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(format_shadow_report(rows))
        ok = sum(1 for r in rows if r.get('flexi_ok'))
        self.stdout.write(self.style.WARNING(
            f'Shadow hotovo: {ok}/{len(rows)} Flexi OK. Nic nezapsáno.'
        ))
