"""Ruční / cron synchronizace zůstatků Fio.

Pokladny jdou ze Symplio widgetu Pokladna_Stavy při běhu fetch-pokladna-xlsx.js
(ne z Flexi – tam je účetní kniha, ne fyzická hotovost).
"""
from __future__ import annotations

import logging
from pathlib import Path

from .bank_import import _save_balances
from .fio_client import fetch_all_balances
from .fio_status import get_fio_import_status
from .models import FinanceZustatek
from .services import log_finance_system
from .symplio_pokladna_stav import import_stav_pokladen_file

logger = logging.getLogger(__name__)


def sync_fio_zustatky(*, dry_run: bool = False) -> dict:
    status = get_fio_import_status()
    if not status['available']:
        return {
            'saved': 0,
            'skipped': status['message'],
            'rows': [],
        }
    balances = fetch_all_balances()
    if dry_run:
        return {
            'saved': 0,
            'dry_run': True,
            'rows': [
                {
                    'label': b.get('account_label', ''),
                    'castka': float(b['castka']),
                    'datum': b['datum'].isoformat(),
                }
                for b in balances
            ],
        }
    saved = _save_balances(balances, FinanceZustatek.TYP_FIO)
    log_finance_system('fio_zustatky', f'Uloženo zůstatků Fio: {saved}')
    return {
        'saved': saved,
        'rows': [
            {
                'label': b.get('account_label', ''),
                'castka': float(b['castka']),
                'datum': b['datum'].isoformat(),
            }
            for b in balances
        ],
    }


def sync_pokladna_zustatky_from_file(
    path: str | Path,
    *,
    dry_run: bool = False,
) -> dict:
    return import_stav_pokladen_file(path, dry_run=dry_run)


def sync_all_zustatky(
    *,
    dry_run: bool = False,
    include_fio: bool = True,
    include_pokladny: bool = True,
    stav_pokladen_path: str | Path | None = None,
) -> dict:
    result = {'fio': None, 'pokladny': None}
    if include_fio:
        try:
            result['fio'] = sync_fio_zustatky(dry_run=dry_run)
        except Exception as exc:
            logger.exception('Sync Fio zůstatků selhal')
            result['fio'] = {'saved': 0, 'error': str(exc)}
    if include_pokladny:
        if not stav_pokladen_path:
            result['pokladny'] = {
                'saved': 0,
                'skipped': (
                    'Pokladny se berou ze Symplio při stahování pohybů '
                    '(stav-pokladen.json). Flexi účetní zůstatek se nepoužívá.'
                ),
            }
        else:
            try:
                result['pokladny'] = sync_pokladna_zustatky_from_file(
                    stav_pokladen_path,
                    dry_run=dry_run,
                )
                if not dry_run and result['pokladny'].get('saved'):
                    log_finance_system(
                        'pokladna_zustatky',
                        f"Uloženo zůstatků pokladen: {result['pokladny']['saved']}",
                    )
            except Exception as exc:
                logger.exception('Sync zůstatků pokladen selhal')
                result['pokladny'] = {'saved': 0, 'error': str(exc)}
    return result
