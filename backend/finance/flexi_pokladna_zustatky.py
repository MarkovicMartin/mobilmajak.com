"""Stavy pokladen z Flexi pokladní knihy (PDF → počáteční / koncový zůstatek)."""
from __future__ import annotations

import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO

from .flexi_client import FlexiClient
from .models import FinanceZustatek
from .secrets import get_flexi_config

logger = logging.getLogger(__name__)

# Mapování kódů Flexi → prodejny v mobilmajak (stejné labels jako Symplio).
FLEXI_POKLADNY = (
    {'kod': 'CEPKOV1', 'label': 'ČEPKOV Zlín PRAVÁ', 'prodejna_id': 3, 'key': 'zlin-prava'},
    {'kod': 'GLOBUSOL1', 'label': 'GLOBUS Olomouc PŘEDNÍ', 'prodejna_id': 1, 'key': 'globus-predni'},
    {'kod': 'GLOBUSOL2', 'label': 'GLOBUS Olomouc ZADNÍ', 'prodejna_id': 1, 'key': 'globus-zadni'},
    {'kod': 'PREROV', 'label': 'Přerov', 'prodejna_id': 4, 'key': 'prerov'},
    {'kod': 'SENIMO', 'label': 'Olomouc - Senimo', 'prodejna_id': 2, 'key': 'senimo'},
    {'kod': 'STERNBERK', 'label': 'Šternberk', 'prodejna_id': 6, 'key': 'sternberk'},
    {'kod': 'VSETÍN', 'label': 'Vsetín', 'prodejna_id': 5, 'key': 'vsetin'},
)

_AMOUNT_RE = re.compile(r'(\d[\d\s]*,\d{2})')
_FOOTER_RE = re.compile(
    r'([\d\s]+,\d{2})\s*'
    r'([\d\s]+,\d{2})\s*'
    r'\d{1,2}\.\d{1,2}\.\d{4}\s*'
    r'\d{1,2}\.\d{1,2}\.\d{4}\s*'
    r'Počáteční zůstatek:\s*Koncový zůstatek:',
    re.IGNORECASE,
)


def _parse_amount(raw: str) -> Decimal:
    cleaned = (raw or '').replace('\xa0', ' ').replace(' ', '').replace(',', '.')
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f'Neplatná částka zůstatku: {raw!r}') from exc


def parse_pokladni_kniha_text(text: str) -> dict[str, Decimal]:
    """Vyčte počáteční a koncový zůstatek z textu Flexi pokladní knihy."""
    compact = re.sub(r'[ \t]+', ' ', (text or '').replace('\xa0', ' '))
    compact = compact.replace('\r', '\n')
    match = _FOOTER_RE.search(compact.replace('\n', ''))
    if not match:
        # fallback: poslední dvě částky před popisky
        idx = compact.lower().find('počáteční zůstatek')
        if idx < 0:
            raise ValueError('V pokladní knize chybí počáteční/koncový zůstatek')
        ahead = compact[:idx]
        amounts = _AMOUNT_RE.findall(ahead)
        if len(amounts) < 2:
            raise ValueError('V pokladní knize nelze najít částky zůstatků')
        pocatek, konec = amounts[-2], amounts[-1]
    else:
        pocatek, konec = match.group(1), match.group(2)
    return {
        'pocatek': _parse_amount(pocatek),
        'konec': _parse_amount(konec),
    }


def _pdf_text(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    return '\n'.join((page.extract_text() or '') for page in reader.pages)


def _fmt_flexi_date(value: date) -> str:
    return f'{value.day}.{value.month}.{value.year}'


def fetch_pokladna_zustatek(
    client: FlexiClient,
    *,
    kod: str,
    date_from: date,
    date_to: date,
) -> dict[str, Decimal]:
    url = client._url(client._company_path('pokladni-kniha.pdf'))
    resp = client.session.get(
        url,
        params={
            'pokladna': kod,
            'datVystOd': _fmt_flexi_date(date_from),
            'datVystDo': _fmt_flexi_date(date_to),
        },
        timeout=90,
    )
    resp.raise_for_status()
    content_type = (resp.headers.get('content-type') or '').lower()
    if 'pdf' not in content_type and not resp.content.startswith(b'%PDF'):
        raise ValueError(f'Flexi nevrátilo PDF pokladní knihy pro {kod}')
    return parse_pokladni_kniha_text(_pdf_text(resp.content))


def sync_pokladna_zustatky(
    *,
    as_of: date | None = None,
    dry_run: bool = False,
    only_keys: list[str] | None = None,
) -> dict:
    """Uloží koncový zůstatek každé pokladny k `as_of` (výchozí dnes)."""
    as_of = as_of or date.today()
    year_start = date(as_of.year, 1, 1)
    client = FlexiClient(get_flexi_config())
    wanted = set(only_keys or [])
    saved = 0
    errors: list[str] = []
    rows: list[dict] = []

    for item in FLEXI_POKLADNY:
        if wanted and item['key'] not in wanted:
            continue
        try:
            balances = fetch_pokladna_zustatek(
                client,
                kod=item['kod'],
                date_from=year_start,
                date_to=as_of,
            )
        except Exception as exc:
            logger.exception('Flexi pokladna zůstatek %s', item['kod'])
            errors.append(f'{item["kod"]}: {exc}')
            continue
        row = {
            'datum': as_of,
            'typ': FinanceZustatek.TYP_POKLADNA,
            'label': item['label'],
            'prodejna_id': item['prodejna_id'],
            'castka': balances['konec'],
            'mena': 'CZK',
            'pocatek': balances['pocatek'],
            'kod': item['kod'],
        }
        rows.append(row)
        if not dry_run:
            FinanceZustatek.objects.create(
                datum=row['datum'],
                typ=row['typ'],
                label=row['label'],
                prodejna_id=row['prodejna_id'],
                castka=row['castka'],
                mena=row['mena'],
            )
            saved += 1

    return {
        'as_of': as_of.isoformat(),
        'saved': saved if not dry_run else 0,
        'dry_run': dry_run,
        'rows': [
            {
                'kod': r['kod'],
                'label': r['label'],
                'castka': float(r['castka']),
                'pocatek': float(r['pocatek']),
            }
            for r in rows
        ],
        'errors': errors,
    }
