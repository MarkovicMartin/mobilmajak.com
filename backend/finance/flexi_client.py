"""ABRA Flexi REST klient – hledání přijaté FA, nový doklad a upload přílohy."""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import requests

from .secrets import get_flexi_config

logger = logging.getLogger(__name__)


def parse_flexi_create_response(data: dict) -> dict[str, str]:
    """Z odpovědi PUT faktura-prijata vytáhne id a kód. Suchý běh (id -1) není zápis."""
    w = data.get('winstrom') or {}
    if str(w.get('success', '')).lower() != 'true':
        message = w.get('message') or 'Flexi zápis selhal'
        raise FlexiError(str(message)[:500])
    results = w.get('results') or []
    if isinstance(results, dict):
        results = [results]
    row = results[0] if results else {}
    errors = row.get('errors') if isinstance(row, dict) else None
    if errors:
        if isinstance(errors, list) and errors:
            first = errors[0]
            message = first.get('message') if isinstance(first, dict) else str(first)
        else:
            message = str(errors)
        raise FlexiError(str(message)[:500])
    content = row.get('content') if isinstance(row, dict) else None
    fa = {}
    if isinstance(content, dict):
        fa = content.get('faktura-prijata') or {}
        if isinstance(fa, list):
            fa = fa[0] if fa else {}
        if not isinstance(fa, dict):
            fa = {}
    flexi_id = str((row.get('id') if isinstance(row, dict) else '') or fa.get('id') or '').strip()
    if flexi_id == '-1':
        flexi_id = ''
    kod = str(fa.get('kod') or (row.get('kod') if isinstance(row, dict) else '') or '').strip()
    if not flexi_id:
        raise FlexiError('Flexi nevrátilo id nového dokladu')
    return {'flexi_id': flexi_id, 'flexi_kod': kod}


def flexi_filter_expr(field: str, value: str, op: str = 'eq') -> str:
    """Filtr Flexi. like_words = všechna slova jsou v poli, mezery a řádky se ignorují."""
    field_name = (field or '').strip()
    op_norm = (op or 'eq').strip().lower()
    if op_norm == 'like_words':
        parts: list[str] = []
        seen: set[str] = set()
        for raw in re.split(r'\s+', (value or '').strip()):
            word = raw.strip()
            key = word.casefold()
            if not word or key in seen:
                continue
            seen.add(key)
            safe = word.replace("'", "''")
            parts.append(f"{field_name} like '{safe}'")
        if not parts:
            return ''
        if len(parts) == 1:
            return parts[0]
        return ' and '.join(f'({part})' for part in parts)
    safe = (value or '').replace("'", "''")
    if op_norm == 'like':
        return f"{field_name} like '{safe}'"
    if op_norm in ('like_similar', 'like similar'):
        return f"{field_name} like similar '{safe}'"
    return f"{field_name} eq '{safe}'"


class FlexiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class FlexiClient:
    def __init__(self, config: dict | None = None):
        self.config = config or get_flexi_config()
        if not self.config:
            raise FlexiError('Flexi není nakonfigurované (secrets/mobilmajak-finance.json).')
        self.session = requests.Session()
        self.session.auth = (self.config['username'], self.config['password'])
        self.session.headers.update({'Accept': 'application/json'})

    def _url(self, path: str) -> str:
        return f"{self.config['base_url']}{path}"

    def _company_path(self, suffix: str) -> str:
        return f"/c/{self.config['company']}/{suffix.lstrip('/')}"

    def find_faktura_prijata(
        self,
        *,
        field: str,
        value: str,
        op: str = 'eq',
        limit: int = 5,
        firma_code: str | None = None,
        evidence: str = 'faktura-prijata',
    ) -> list[dict]:
        value = (value or '').strip()
        if not value:
            return []
        expr = flexi_filter_expr(field, value, op)
        if not expr:
            return []
        firma = (firma_code or '').strip()
        if firma.lower().startswith('code:'):
            firma = firma[5:]
        firma = firma.replace("'", "''")
        if firma:
            expr = f"({expr}) and firma='code:{firma}'"
        # safe='' zakóduje i lomítka v čísle dokladu (100/07/26/…)
        filt = quote(expr, safe='')
        evidence_name = (evidence or 'faktura-prijata').strip('/')
        url = self._url(self._company_path(
            f"{evidence_name}/({filt}).json"
        ))
        params = {
            'detail': 'custom:id,kod,cisDosle,varSym,popis,sumCelkem,datVyst',
            'limit': limit,
        }
        try:
            resp = self.session.get(url, params=params, timeout=45)
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi síťová chyba: {exc}') from exc
        if resp.status_code >= 400:
            raise FlexiError(
                f'Flexi hledání selhalo ({resp.status_code}): {resp.text[:300]}',
                status_code=resp.status_code,
            )
        items = (resp.json().get('winstrom') or {}).get(evidence_name) or []
        if isinstance(items, dict):
            items = [items]
        return items

    def find_adresar_by_ico(self, ico: str) -> list[dict]:
        """Adresář Flexi podle IČ. Prázdný seznam, když IČ není osm číslic."""
        digits = re.sub(r'\D', '', ico or '')
        if len(digits) != 8:
            return []
        expr = flexi_filter_expr('ic', digits)
        url = self._url(self._company_path(f'adresar/({quote(expr, safe="")}).json'))
        try:
            resp = self.session.get(
                url,
                params={'detail': 'custom:id,kod,nazev,ic', 'limit': 5},
                timeout=45,
            )
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi adresář selhal: {exc}') from exc
        if resp.status_code >= 400:
            raise FlexiError(
                f'Flexi adresář HTTP {resp.status_code}: {resp.text[:300]}',
                status_code=resp.status_code,
            )
        items = (resp.json().get('winstrom') or {}).get('adresar') or []
        if isinstance(items, dict):
            items = [items]
        return [row for row in items if isinstance(row, dict)]

    def upload_priloha(
        self,
        faktura_id: str | int,
        *,
        filename: str,
        content: bytes,
        content_type: str,
        evidence: str = 'faktura-prijata',
    ) -> dict[str, Any]:
        safe_name = (filename or 'doklad.pdf').replace('/', '_').replace('\\', '_')
        evidence_name = (evidence or 'faktura-prijata').strip('/')
        url = self._url(self._company_path(
            f'{evidence_name}/{faktura_id}/prilohy/new/{quote(safe_name)}'
        ))
        try:
            resp = self.session.put(
                url,
                data=content,
                headers={'Content-Type': content_type or 'application/octet-stream'},
                timeout=90,
            )
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi upload selhal: {exc}') from exc
        if resp.status_code not in (200, 201):
            raise FlexiError(
                f'Flexi upload HTTP {resp.status_code}: {resp.text[:400]}',
                status_code=resp.status_code,
            )
        data = {}
        try:
            data = resp.json()
        except ValueError:
            pass
        results = (data.get('winstrom') or {}).get('results') or []
        priloha_id = None
        if results and isinstance(results, list):
            priloha_id = results[0].get('id')
        elif results and isinstance(results, dict):
            priloha_id = results.get('id')
        return {
            'priloha_id': str(priloha_id) if priloha_id is not None else None,
            'location': resp.headers.get('Location') or '',
            'status_code': resp.status_code,
        }

    def create_faktura_prijata(self, fields: dict) -> dict[str, str]:
        """Nová přijatá faktura / ODD. fields jsou vlastnosti dokladu, ne obálka winstrom."""
        url = self._url(self._company_path('faktura-prijata.json'))
        body = {'winstrom': {'faktura-prijata': fields}}
        try:
            resp = self.session.put(url, json=body, timeout=60)
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi zápis selhal: {exc}') from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise FlexiError(
                f'Flexi zápis HTTP {resp.status_code}: {resp.text[:400]}',
                status_code=resp.status_code,
            ) from exc
        if resp.status_code not in (200, 201):
            message = (data.get('winstrom') or {}).get('message') or resp.text[:400]
            raise FlexiError(
                f'Flexi zápis HTTP {resp.status_code}: {message}',
                status_code=resp.status_code,
            )
        created = parse_flexi_create_response(data)
        if not created.get('flexi_kod'):
            created['flexi_kod'] = self._faktura_kod(created['flexi_id'])
        return created

    def update_record(self, evidence: str, record_id: str | int, fields: dict) -> None:
        """Úprava existujícího řádku. Nemění primární účet ani nezakládá nový doklad."""
        self.put_evidence(evidence, [{'id': str(record_id), **fields}])

    def get_evidence(
        self,
        evidence: str,
        *,
        expr: str = '',
        detail: str = 'full',
        limit: int = 0,
        includes: str | None = None,
        extra_params: dict | None = None,
    ) -> list[dict]:
        """GET evidence, volitelně s filtrem `(expr)`."""
        evidence_name = (evidence or '').strip('/')
        if not evidence_name:
            return []
        expression = (expr or '').strip()
        suffix = f'{evidence_name}/({quote(expression, safe="")}).json' if expression else f'{evidence_name}.json'
        url = self._url(self._company_path(suffix))
        params: dict[str, Any] = {'detail': detail, 'limit': limit}
        if includes:
            params['includes'] = includes
        if extra_params:
            params.update(extra_params)
        try:
            resp = self.session.get(url, params=params, timeout=60)
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi čtení selhalo: {exc}') from exc
        if resp.status_code >= 400:
            raise FlexiError(
                f'Flexi čtení HTTP {resp.status_code}: {resp.text[:400]}',
                status_code=resp.status_code,
            )
        try:
            items = (resp.json().get('winstrom') or {}).get(evidence_name) or []
        except ValueError as exc:
            raise FlexiError('Flexi čtení nevrátilo JSON') from exc
        if isinstance(items, dict):
            items = [items]
        return [row for row in items if isinstance(row, dict)]

    def put_evidence(self, evidence: str, records: list[dict]) -> dict:
        """PUT/POST záznamů do evidence. Vrací winstrom odpověď."""
        evidence_name = (evidence or '').strip('/')
        if not evidence_name:
            raise FlexiError('Chybí název evidence')
        if not records:
            return {'success': 'true', 'stats': {'created': '0', 'updated': '0', 'failed': '0'}}
        url = self._url(self._company_path(f'{evidence_name}.json'))
        body = {'winstrom': {'@version': '1.0', evidence_name: records}}
        try:
            resp = self.session.put(url, json=body, timeout=90)
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi zápis selhal: {exc}') from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise FlexiError(
                f'Flexi zápis HTTP {resp.status_code}: {resp.text[:400]}',
                status_code=resp.status_code,
            ) from exc
        winstrom = data.get('winstrom') or {}
        success = str(winstrom.get('success', '')).lower() == 'true'
        if resp.status_code not in (200, 201) or not success:
            message = winstrom.get('message') or resp.text[:400]
            raise FlexiError(
                f'Flexi zápis HTTP {resp.status_code}: {message}',
                status_code=resp.status_code,
            )
        return winstrom

    def _faktura_kod(self, faktura_id: str) -> str:
        url = self._url(self._company_path(f'faktura-prijata/{faktura_id}.json'))
        try:
            resp = self.session.get(
                url,
                params={'detail': 'custom:id,kod'},
                timeout=45,
            )
        except requests.RequestException as exc:
            logger.warning('Flexi kod dokladu %s se nepodařilo načíst: %s', faktura_id, exc)
            return ''
        if resp.status_code >= 400:
            logger.warning('Flexi kod dokladu %s HTTP %s', faktura_id, resp.status_code)
            return ''
        try:
            item = (resp.json().get('winstrom') or {}).get('faktura-prijata') or {}
        except ValueError:
            return ''
        if isinstance(item, list):
            item = item[0] if item else {}
        if not isinstance(item, dict):
            return ''
        return str(item.get('kod') or '')

    def count_evidence(self, evidence: str, expr: str) -> int | None:
        """Počet záznamů ve filtru. None = Flexi počet nevrátilo."""
        expression = (expr or '').strip()
        evidence_name = (evidence or '').strip('/')
        if not expression or not evidence_name:
            return None
        url = self._url(self._company_path(f'{evidence_name}/({quote(expression, safe="")}).json'))
        try:
            resp = self.session.get(
                url,
                params={'limit': 0, 'add-row-count': 'true'},
                timeout=30,
            )
        except requests.RequestException as exc:
            raise FlexiError(f'Flexi počet selhal: {exc}') from exc
        if resp.status_code >= 400:
            raise FlexiError(
                f'Flexi počet HTTP {resp.status_code}: {resp.text[:300]}',
                status_code=resp.status_code,
            )
        try:
            winstrom = (resp.json().get('winstrom') or {})
        except ValueError as exc:
            raise FlexiError('Flexi počet nevrátilo JSON') from exc
        raw = winstrom.get('@rowCount')
        if raw is None:
            raw = winstrom.get('rowCount')
        if raw is None:
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None
