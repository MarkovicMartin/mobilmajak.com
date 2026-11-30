from pathlib import Path

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from finance.services import import_symplio_pokladna_file, log_finance_system
from finance.symplio_pokladna_stav import import_stav_pokladen_file


class Command(BaseCommand):
    help = 'Import výdejů z historie pokladny Symplio (XLSX) a volitelně stavů hotovosti'

    def add_arguments(self, parser):
        parser.add_argument(
            '--file', dest='files', action='append', default=[],
            help='Cesta k XLSX (lze opakovat)',
        )
        parser.add_argument(
            '--input-dir', default='',
            help='Složka s *.xlsx a volitelně *.meta.json (prodejna_id)',
        )
        parser.add_argument('--prodejna-id', type=int, default=None, help='ID prodejny (WEB_PRODEJNY)')
        parser.add_argument('--dry-run', action='store_true', help='Bez zápisu do DB')
        parser.add_argument('--date-from', default='', help='YYYY-MM-DD (volitelně, jinak z .meta.json)')
        parser.add_argument('--date-to', default='', help='YYYY-MM-DD (volitelně, jinak z .meta.json)')

    def _parse_date(self, value: str) -> date | None:
        value = (value or '').strip()
        if not value:
            return None
        return date.fromisoformat(value)

    def handle(self, *args, **options):
        files = list(options['files'] or [])
        input_dir = (options['input_dir'] or '').strip()

        if input_dir:
            base = Path(input_dir)
            if not base.is_dir():
                raise CommandError(f'input-dir neexistuje: {base}')
            files.extend(str(p) for p in sorted(base.glob('*.xlsx')))

        stav_files: list[Path] = []
        if input_dir:
            base = Path(input_dir)
            stav_files.extend(sorted(base.glob('stav-pokladen.json')))
            stav_files.extend(sorted(base.glob('stav-pokladen-history.json')))

        if not files and not stav_files:
            self.stdout.write(self.style.WARNING('Žádné XLSX ani stav-pokladen.json k importu'))
            return

        total_created = total_updated = total_skipped = total_non_vydej = total_out_of_range = 0
        for path_str in files:
            path = Path(path_str)
            if not path.is_file():
                self.stdout.write(self.style.WARNING(f'Přeskočeno (soubor neexistuje): {path}'))
                continue

            prodejna_id = options['prodejna_id']
            date_from = self._parse_date(options['date_from'])
            date_to = self._parse_date(options['date_to'])
            pokladna_key = ''
            pokladna_label = ''
            meta_path = path.with_suffix('.meta.json')
            if meta_path.is_file():
                import json
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
                prodejna_id = meta.get('prodejna_id', prodejna_id)
                pokladna_key = (meta.get('key') or '')[:32]
                pokladna_label = (meta.get('label') or '')[:80]
                if date_from is None:
                    date_from = self._parse_date(meta.get('date_from', ''))
                if date_to is None:
                    date_to = self._parse_date(meta.get('date_to', ''))

            if prodejna_id is None:
                raise CommandError(
                    f'Chybí prodejna_id pro {path.name} – použij --prodejna-id nebo {meta_path.name}',
                )

            result = import_symplio_pokladna_file(
                path,
                prodejna_id=prodejna_id,
                dry_run=options['dry_run'],
                date_from=date_from,
                date_to=date_to,
                pokladna_key=pokladna_key,
                pokladna_label=pokladna_label,
            )
            total_created += result['created']
            total_updated += result['updated']
            total_skipped += result['skipped']
            total_non_vydej += result['non_vydej']
            total_out_of_range += result.get('out_of_range', 0)
            self.stdout.write(
                f'{path.name}: nových {result["created"]}, aktualizováno {result["updated"]}, '
                f'přeskočeno {result["skipped"]}, ne-výdej {result["non_vydej"]}, '
                f'mimo rozsah {result.get("out_of_range", 0)}, '
                f'přečteno {result.get("read", 0)}',
            )

        summary = (
            f'souborů {len(files)}, nových {total_created}, aktualizováno {total_updated}, '
            f'přeskočeno {total_skipped}, ne-výdej {total_non_vydej}, mimo rozsah {total_out_of_range}'
        )
        if not options['dry_run'] and (total_created or total_updated):
            log_finance_system('symplio_pokladna_import', summary)

        self.stdout.write(self.style.SUCCESS(f'Hotovo: {summary}'))

        for stav_path in stav_files:
            stav = import_stav_pokladen_file(stav_path, dry_run=options['dry_run'])
            self.stdout.write(
                self.style.SUCCESS(
                    f'{stav_path.name}: zůstatků {stav["saved"]}'
                    + (' [DRY RUN]' if options['dry_run'] else '')
                )
            )
            for row in stav.get('rows') or []:
                self.stdout.write(f"  {row['label']}: {row['castka']}")
            for label in stav.get('unknown') or []:
                self.stdout.write(self.style.WARNING(f'  neznámá pokladna: {label}'))
            if not options['dry_run'] and stav['saved']:
                log_finance_system(
                    'symplio_pokladna_stav',
                    f"Uloženo zůstatků pokladen: {stav['saved']}",
                )
