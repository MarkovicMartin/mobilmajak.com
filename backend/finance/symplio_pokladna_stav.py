"""Import aktuální hotovosti z widgetu Symplio Pokladna_Stavy."""
from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import FinanceZustatek

logger = logging.getLogger(__name__)

# Labels z widgetu → key / prodejna (stejné jako pokladny.json).
POKLADNA_LABEL_MAP = {
    'Šternberk': {'key': 'sternberk', 'prodejna_id': 6},
    'Olomouc - Senimo': {'key': 'senimo', 'prodejna_id': 2},
    'GLOBUS Olomouc PŘEDNÍ': {'key': 'globus-predni', 'prodejna_id': 1},
    'GLOBUS Olomouc ZADNÍ': {'key': 'globus-zadni', 'prodejna_id': 1},
    'Vsetín': {'key': 'vsetin', 'prodejna_id': 5},
    'ČEPKOV Zlín PRAVÁ': {'key': 'zlin-prava', 'prodejna_id': 3},
    'Pokladna Lucka': {'key': 'lucka', 'prodejna_id': 2},
    'Přerov': {'key': 'prerov', 'prodejna_id': 4},
}


def _as_decimal(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f'Neplatná hotovost: {value!r}') from exc


def load_stav_pokladen_json(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('stav-pokladen JSON musí být objekt')
    if not isinstance(data.get('rows'), list) and not isinstance(data.get('snapshots'), list):
        raise ValueError('Očekávám rows[] nebo snapshots[]')
    return data


def _save_rows(
    rows: list[dict],
    *,
    as_of: date,
    dry_run: bool,
) -> dict:
    saved = 0
    skipped = 0
    unknown: list[str] = []
    rows_out: list[dict] = []

    for row in rows:
        label = str(row.get('label') or '').strip()
        if not label or label.lower() == 'celkem':
            skipped += 1
            continue
        meta = POKLADNA_LABEL_MAP.get(label)
        if not meta:
            # historie skript už posílá key/prodejna_id
            key = (row.get('key') or '').strip()
            prodejna_id = row.get('prodejna_id')
            if key and prodejna_id:
                meta = {'key': key, 'prodejna_id': int(prodejna_id)}
            else:
                unknown.append(label)
                skipped += 1
                continue
        castka = _as_decimal(row.get('hotovost'))
        item = {
            'label': label,
            'key': meta['key'],
            'prodejna_id': meta['prodejna_id'],
            'castka': float(castka),
            'datum': as_of.isoformat(),
        }
        rows_out.append(item)
        if dry_run:
            continue
        FinanceZustatek.objects.create(
            datum=as_of,
            typ=FinanceZustatek.TYP_POKLADNA,
            label=label,
            prodejna_id=meta['prodejna_id'],
            castka=castka,
            mena='CZK',
        )
        saved += 1

    return {
        'as_of': as_of.isoformat(),
        'saved': saved if not dry_run else 0,
        'dry_run': dry_run,
        'skipped': skipped,
        'unknown': unknown,
        'rows': rows_out,
    }


def import_stav_pokladen_file(
    path: str | Path,
    *,
    as_of: date | None = None,
    dry_run: bool = False,
) -> dict:
    """Uloží Hotovost v pokladně do FinanceZustatek (typ=pokladna).

    Podporuje:
    - stav-pokladen.json: {rows:[...]} k jednomu dni (as_of / dnes)
    - stav-pokladen-history.json: {snapshots:[{datum, rows}, ...]}
    """
    payload = load_stav_pokladen_json(path)
    snapshots = payload.get('snapshots')
    if isinstance(snapshots, list) and snapshots:
        total_saved = 0
        all_rows: list[dict] = []
        unknown: list[str] = []
        for snap in snapshots:
            datum_s = str(snap.get('datum') or '').strip()
            if not datum_s:
                continue
            day = date.fromisoformat(datum_s)
            part = _save_rows(list(snap.get('rows') or []), as_of=day, dry_run=dry_run)
            total_saved += part['saved']
            all_rows.extend(part['rows'])
            unknown.extend(part['unknown'])
        return {
            'saved': total_saved,
            'dry_run': dry_run,
            'skipped': 0,
            'unknown': unknown,
            'rows': all_rows,
            'snapshots': len(snapshots),
            'source': payload.get('source') or 'symplio:Pokladna_Stav',
            'fetched_at': payload.get('fetched_at'),
        }

    if not isinstance(payload.get('rows'), list):
        raise ValueError('stav-pokladen.json nemá rows ani snapshots')
    day = as_of or date.today()
    result = _save_rows(payload['rows'], as_of=day, dry_run=dry_run)
    result.update({
        'source': payload.get('source') or 'symplio:Pokladna_Stavy',
        'fetched_at': payload.get('fetched_at'),
    })
    return result
