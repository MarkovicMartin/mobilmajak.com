"""Týdenní zakládání skladem z !Import / PARTNER PL.

Bez --zapis jen vypíše plán (list + rozhodnutí).
S --zapis zapíše jisté karty do Symplia a nejisté do Automatizace karet.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from plans.automatizace_karet import zapis_problem
from plans.kategorie_zbozi_noc import (
    drz_prodeje_lock,
    pockej_na_actory,
    prodejny_zavrene,
    pust_prodeje_lock,
)
from plans.kategorie_zbozi_zarazeni import nacti_katalog
from plans.zakladani_partner import priprav_kartu


class Command(BaseCommand):
    help = (
        'Projde skladem v Katalog / !Import / PARTNER PL a připraví/zapíše karty '
        'do Automatizace zakládání / Ke kontrole.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--zapis', action='store_true', help='Zapsat jisté karty do Symplia.')
        parser.add_argument('--force', action='store_true', help='Bez čekání na zavření prodejen a locky.')
        parser.add_argument('--limit', type=int, default=0, help='Max. počet skladem karet (0 = všechny).')

    def handle(self, *args, **options):
        zapis = bool(options['zapis'])
        force = bool(options['force'])
        limit = int(options['limit'] or 0)

        if zapis and not force and not prodejny_zavrene():
            self.stdout.write('Prodejny ještě nejsou zavřené, zakládání se odkládá.\n')
            return

        data = self._list(limit)
        if data.get('chyba'):
            raise RuntimeError(f"List selhal: {data['chyba']}")
        polozky = data.get('polozky') or []
        katalog = nacti_katalog()

        jiste = []
        nejiste = []
        for raw in polozky:
            plan = priprav_kartu(raw, katalog)
            if plan.get('stav') == 'jiste':
                jiste.append(plan)
            else:
                nejiste.append(plan)

        self.stdout.write(
            f"Skladem {len(polozky)}, jistých {len(jiste)}, nejistých {len(nejiste)}.\n"
        )
        for row in jiste:
            listy = ','.join(str(i) for i in row.get('listy') or [])
            self.stdout.write(
                f"jisté {row['kod']} → {row.get('nazev', '')[:90]} | listy {listy}\n"
            )
        for row in nejiste:
            duvod = (row.get('problemy') or [{}])[0].get('typ', 'jine')
            self.stdout.write(
                f"nechávám {row['kod']} ({duvod}) | {(row.get('nazev') or row.get('nazev_raw') or '')[:90]}\n"
            )

        for row in nejiste:
            for problem in row.get('problemy') or []:
                zapis_problem(
                    kod=row['kod'],
                    typ=problem['typ'],
                    text=problem['text'],
                    nazev=row.get('nazev') or row.get('nazev_raw') or '',
                    zbozi_id=row.get('id') or None,
                )

        if not zapis:
            self.stdout.write('Bez --zapis se do Symplia nic nezapisuje.\n')
            return
        if not jiste:
            return
        if not force and not pockej_na_actory():
            self.stdout.write('Actor stále běží, jisté karty zůstávají ve složce.\n')
            return

        drz_prodeje_lock()
        try:
            vysledek = self._zapis(jiste)
        finally:
            pust_prodeje_lock()

        zapsano = sum(1 for r in (vysledek.get('vysledky') or []) if r.get('presunuto'))
        self.stdout.write(
            f"Přesunuto {zapsano} / {len(jiste)}, "
            f"ms {vysledek.get('ms') or 0}.\n"
        )
        for row in vysledek.get('vysledky') or []:
            if row.get('presunuto'):
                continue
            if row.get('chyba'):
                zapis_problem(
                    kod=row.get('kod') or 'P?',
                    typ='jine',
                    text=f"Zápis do Symplia selhal: {row['chyba']}",
                    nazev='',
                    zbozi_id=row.get('id'),
                )
                continue
            zapis_problem(
                kod=row.get('kod') or 'P?',
                typ='jine',
                text='Jistá karta se nepodařilo přesunout do Ke kontrole.',
                nazev='',
                zbozi_id=row.get('id'),
            )

    def _list(self, limit: int) -> dict:
        script = _skript()
        cmd = _node_prikaz(script) + ['--list']
        if limit > 0:
            cmd.extend(['--limit', str(limit)])
        beh = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            check=False,
            env=_node_env(),
        )
        if beh.stderr:
            self.stderr.write(beh.stderr)
        if beh.returncode != 0:
            raise RuntimeError(f'List partner skladem selhal ({beh.returncode}).')
        return _parse_json_stdout(beh.stdout)

    def _zapis(self, jiste: list[dict]) -> dict:
        script = _skript()
        payload = {
            'karty': [
                {
                    'id': row['id'],
                    'kod': row['kod'],
                    'pole': row.get('pole') or {},
                    'listy': row.get('listy') or [],
                    'parametry': row.get('parametry') or [],
                    'ke_kontrole': row.get('ke_kontrole'),
                }
                for row in jiste
            ],
        }
        beh = subprocess.run(
            _node_prikaz(script) + ['--zapis'],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            check=False,
            env=_node_env(),
        )
        if beh.stderr:
            self.stderr.write(beh.stderr)
        if beh.returncode != 0:
            raise RuntimeError(f'Zápis partner karet selhal ({beh.returncode}).')
        return _parse_json_stdout(beh.stdout)


def _parse_json_stdout(text: str) -> dict:
    """Chrome login píše log na stdout – vezmi poslední JSON objekt."""
    raw = (text or '').strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.rfind('\n{')
        chunk = raw[start + 1:] if start >= 0 else raw[raw.find('{'):]
        return json.loads(chunk)


def _skript() -> Path:
    raw = os.environ.get('SYMPLIO_ZAKLADANI_JS')
    if raw:
        return Path(raw)
    kandidati = [
        Path('/opt/scripts/symplio-pokladna-historie/zakladani-partner-tyden.js'),
        Path(settings.BASE_DIR).parent / 'scripts' / 'symplio-poznamka-fix' / 'zakladani-partner-tyden.js',
    ]
    for cesta in kandidati:
        if cesta.is_file():
            return cesta
    return kandidati[-1]


def _node_env() -> dict:
    env = os.environ.copy()
    env['HEADLESS'] = '0'
    env.setdefault('SYMPLIO_SCRIPTS_DIR', '/opt/scripts/symplio-shared')
    env.setdefault('CHROME_BIN', '/usr/bin/google-chrome')
    env.setdefault('SYMPLIO_SECRETS_FILE', '/home/webmajak/secrets/mobilmajak-symplio.json')
    return env


def _node_prikaz(script: Path) -> list:
    node = ['node', str(script)]
    if os.environ.get('DISPLAY') or not shutil.which('xvfb-run'):
        return node
    return ['xvfb-run', '-a', '--server-args=-screen 0 1920x1080x24', *node]
