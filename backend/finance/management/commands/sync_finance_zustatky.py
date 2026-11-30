from django.core.management.base import BaseCommand, CommandError

from finance.zustatky_sync import sync_all_zustatky


class Command(BaseCommand):
    help = (
        'Uloží zůstatky Fio (/last/). Pokladny: --stav-file ze Symplio '
        '(stav-pokladen.json z fetch-pokladna-xlsx.js).'
    )

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--skip-fio', action='store_true')
        parser.add_argument('--skip-pokladny', action='store_true')
        parser.add_argument(
            '--stav-file',
            default='',
            help='Cesta k stav-pokladen.json ze Symplio Pokladna_Stavy',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        include_fio = not options['skip_fio']
        include_pokladny = not options['skip_pokladny']
        stav_file = (options['stav_file'] or '').strip() or None

        result = sync_all_zustatky(
            dry_run=dry_run,
            include_fio=include_fio,
            include_pokladny=include_pokladny,
            stav_pokladen_path=stav_file,
        )

        errors = []
        for key, label in (('fio', 'Fio'), ('pokladny', 'Pokladny')):
            data = result.get(key)
            if not data:
                continue
            if data.get('skipped'):
                self.stdout.write(self.style.WARNING(f'{label}: {data["skipped"]}'))
                continue
            if data.get('error'):
                errors.append(f'{label}: {data["error"]}')
                self.stdout.write(self.style.ERROR(f'{label}: {data["error"]}'))
                continue
            saved = data.get('saved', 0)
            rows = data.get('rows') or []
            self.stdout.write(
                self.style.SUCCESS(
                    f'{label}: uloženo {saved}' + (' [DRY RUN]' if dry_run else '')
                )
            )
            for row in rows:
                name = row.get('label') or row.get('kod') or '?'
                self.stdout.write(f"  {name}: {row.get('castka')}")
            for err in data.get('errors') or []:
                errors.append(f'{label}: {err}')
                self.stdout.write(self.style.ERROR(f'  {err}'))

        if errors:
            raise CommandError('; '.join(errors))
