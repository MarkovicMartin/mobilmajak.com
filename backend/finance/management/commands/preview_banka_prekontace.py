"""Jednorázový náhled / shadow / zápis bankovní předkontace.

Bez --apply jen čte. --shadow projde více položek a řekne, co by šlo zapsat.
--apply zapíše protiúčet na JEDEN existující Flexi pohyb (jen neúplný).
"""
import json

from django.core.management.base import BaseCommand, CommandError

from finance.banka_prekontace import apply_jeden, dry_run_jeden, seznam_navrhu, shadow_report


class Command(BaseCommand):
    help = (
        'Náhled / shadow předkontace banky/pokladny. '
        'Default dry-run. Zápis jen s --apply --id <polozka>.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--id', type=int, help='ID NakladPolozka (jeden reálný případ)')
        parser.add_argument('--rok', type=int, help='Filtr roku')
        parser.add_argument('--mesic', type=int, help='Filtr měsíce')
        parser.add_argument('--limit', type=int, default=20, help='Max položek')
        parser.add_argument(
            '--flexi-id',
            default='',
            help='Při --apply vynutit konkrétní Flexi id po ruční kontrole',
        )
        parser.add_argument(
            '--no-flexi',
            action='store_true',
            help='Jen lokální návrh, bez čtení Flexi',
        )
        parser.add_argument(
            '--shadow',
            action='store_true',
            help='Hromadný shadow test (čtení Flexi, žádný zápis)',
        )
        parser.add_argument(
            '--json',
            action='store_true',
            help='Výstup jako JSON (pro checklist / archiv)',
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Zapsat protiúčet do Flexi (vyžaduje --id)',
        )

    def handle(self, *args, **options):
        polozka_id = options.get('id')
        apply = bool(options.get('apply'))
        as_json = bool(options.get('json'))

        if apply and not polozka_id:
            raise CommandError('--apply vyžaduje --id jedné položky')
        if apply and options.get('shadow'):
            raise CommandError('--shadow a --apply nejdou dohromady')

        if polozka_id and apply:
            result = apply_jeden(
                polozka_id,
                flexi_id=(options.get('flexi_id') or '').strip(),
            )
            if as_json:
                self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            else:
                self._print_one(result)
            if not result.get('zapsano'):
                raise CommandError(result.get('error') or 'Nezapsáno')
            self.stdout.write(self.style.SUCCESS(
                f"Zapsáno Flexi {result.get('flexi_id')} → {result.get('navrh', {}).get('proti_ucet')}"
            ))
            return

        if options.get('shadow'):
            report = shadow_report(
                rok=options.get('rok'),
                mesic=options.get('mesic'),
                limit=options.get('limit') or 40,
            )
            if as_json:
                self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
                return
            self._print_shadow(report)
            return

        if polozka_id:
            result = dry_run_jeden(
                polozka_id,
                lookup_flexi=not options.get('no_flexi'),
            )
            if as_json:
                self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            else:
                self._print_one(result)
                self.stdout.write(self.style.WARNING('Dry-run — nic nezapsáno.'))
            return

        rows = seznam_navrhu(
            rok=options.get('rok'),
            mesic=options.get('mesic'),
            limit=options.get('limit') or 20,
        )
        if as_json:
            self.stdout.write(json.dumps({'items': rows, 'pocet': len(rows)}, ensure_ascii=False, indent=2, default=str))
            return
        if not rows:
            self.stdout.write('Žádný návrh u neúplných pohybů.')
            return
        for row in rows:
            nav = row['navrh']
            self.stdout.write(
                f"#{row['polozka_id']} {row['datum']} {row['zdroj']} "
                f"{row['castka']} → {nav.get('proti_ucet')} ({nav.get('kod')}) | {row['popis'][:60]}"
            )
        self.stdout.write(self.style.WARNING(
            f'{len(rows)} návrhů. Shadow: … --shadow --limit 40 | Jeden: … --id N'
        ))

    def _print_shadow(self, report: dict) -> None:
        souhrn = report.get('souhrn') or {}
        self.stdout.write(self.style.NOTICE(
            f"SHADOW (nic nezapsáno) — položek {report.get('pocet')}"
        ))
        self.stdout.write(
            f"  už hotovo: {souhrn.get('uz_hotovo', 0)} | "
            f"lze zapsat: {souhrn.get('lze_zapsat', 0)} | "
            f"více shod: {souhrn.get('vice_shod', 0)} | "
            f"nenalezeno: {souhrn.get('nenalezeno', 0)} | "
            f"chyba Flexi: {souhrn.get('flexi_chyba', 0)}"
        )
        for row in report.get('items') or []:
            sh = row.get('shadow') or {}
            flag = {
                'uz_hotovo': 'HOTOVÓ',
                'lze_zapsat': 'LZE',
                'vice_shod': 'VÍCE',
                'nenalezeno': '???',
                'flexi_chyba': 'ERR',
                'flexi_vypnuto': 'OFF',
            }.get(sh.get('stav'), sh.get('stav'))
            self.stdout.write(
                f"[{flag}] #{row['polozka_id']} {row['datum']} {row['castka']} "
                f"→ {row['navrh'].get('proti_ucet')} | {row['popis'][:50]}"
            )
            if sh.get('duvod'):
                self.stdout.write(f"         {sh['duvod']}")
            if sh.get('lze_apply') and sh.get('flexi_id'):
                self.stdout.write(
                    f"         apply kandidát flexi_id={sh['flexi_id']} "
                    f"(teď: {sh.get('flexi_protiUcet') or 'prázdný'})"
                )
        self.stdout.write(self.style.WARNING(
            'Žádný zápis. Po kontrole s účetní: --apply --id N [--flexi-id X]'
        ))

    def _print_one(self, result: dict) -> None:
        if not result.get('ok') and result.get('error'):
            self.stdout.write(self.style.ERROR(result['error']))
        nav = result.get('navrh') or {}
        self.stdout.write(
            f"polozka={result.get('polozka_id')} {result.get('datum')} "
            f"{result.get('zdroj')} {result.get('castka')}"
        )
        self.stdout.write(f"popis: {result.get('popis')}")
        self.stdout.write(
            f"navrh: {nav.get('kod')} → {nav.get('proti_ucet')} | {nav.get('duvod')}"
        )
        flexi = result.get('flexi') or {}
        if flexi:
            self.stdout.write(f"flexi: {flexi.get('duvod') or flexi.get('error') or flexi}")
            matched = flexi.get('matched')
            if isinstance(matched, dict):
                self.stdout.write(
                    f"  match id={matched.get('id')} kod={matched.get('kod')} "
                    f"protiUcet={matched.get('protiUcet')} popis={matched.get('popis')}"
                )
            for cand in (flexi.get('candidates') or [])[:5]:
                if cand is matched:
                    continue
                self.stdout.write(
                    f"  cand id={cand.get('id')} protiUcet={cand.get('protiUcet')} "
                    f"popis={cand.get('popis')}"
                )
