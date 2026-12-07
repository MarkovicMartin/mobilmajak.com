"""Import hodin z Excelů Směny *.xlsx do prumer_mzdy_override.json."""
from pathlib import Path

from django.core.management.base import BaseCommand

from shifts.prumer_mzdy_override import DATA_PATH, load_prumer_mzdy_overrides
from shifts.smeny_excel_import import import_prumer_hodiny_from_excels, write_prumer_override_json


def _merge_with_existing(payload, rok=2026, mesice=(3, 4, 5)):
    existing = load_prumer_mzdy_overrides()
    users = {
        surname: {'mesice': list(data.get('mesice', []))}
        for surname, data in existing.items()
    }
    for surname, new_rows in payload.get('uzivatele', {}).items():
        if isinstance(new_rows, dict):
            new_rows = new_rows.get('mesice', [])
        kept = [
            row for row in users.get(surname, {}).get('mesice', [])
            if not (row.get('rok') == rok and row.get('mesic') in mesice)
        ]
        kept.extend(new_rows)
        kept.sort(key=lambda r: (r.get('rok', 0), r.get('mesic', 0)))
        users[surname] = {'mesice': kept}
    return {'uzivatele': dict(sorted(users.items()))}


class Command(BaseCommand):
    help = (
        'DEPRECATED: JSON override průměru je zrušený. '
        'Průměr jde z živých směn; ruční korekce jen přes admin UI (WEB_PRUMER_MZDY_OVERRIDE).'
    )

    def add_arguments(self, parser):
        parser.add_argument('soubory', nargs='*', help='Ignorováno')
        parser.add_argument('--rok', type=int, default=2026)
        parser.add_argument('--mesice', default='3,4,5')
        parser.add_argument('--vcetne-cervna', action='store_true')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--output', default=str(DATA_PATH))

    def handle(self, *args, **options):
        self.stderr.write(
            self.style.ERROR(
                'import_prumer_hodiny_excel je zrušený – '
                'prumer_mzdy_override.json smazán, průměr bere živé měsíce.'
            )
        )
