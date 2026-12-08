"""Ruční hodiny a fixní výplata pro průměr dovolené – jen DB (admin UI).

Starý JSON `data/prumer_mzdy_override.json` (import z Excelů) je smazaný a nepoužívá se.
Bez DB řádku = průměr jen z živých směn / výplat za minulé kalendářní čtvrtletí.
"""
from pathlib import Path

# Historická cesta – soubor už neexistuje; jen pro staré import příkazy.
DATA_PATH = Path(__file__).resolve().parent / 'data' / 'prumer_mzdy_override.json'


def clear_prumer_mzdy_override_cache():
    """Kompatibilita – JSON cache už není."""
    return None


def load_prumer_mzdy_overrides():
    """Deprecated: vždy prázdné (JSON override odstraněn)."""
    return {}


def _override_rows_from_db(user_id):
    from .models import PrumerMzdyMesicOverride

    rows = PrumerMzdyMesicOverride.objects.filter(user_id=user_id).order_by('rok', 'mesic')
    if not rows.exists():
        return None
    out = []
    for row in rows:
        item = {
            'rok': row.rok,
            'mesic': row.mesic,
            'odpracovano_h': float(row.odpracovano_h),
        }
        if row.fixni_body is not None:
            item['fixni_body'] = float(row.fixni_body)
        out.append(item)
    return out


def prumer_override_for_user(user):
    """Vrátí seznam měsíců z DB pro uživatele, jinak None (= jen živá data)."""
    if not user:
        return None
    return _override_rows_from_db(user.id)


def serialize_prumer_override(row):
    return {
        'id': row.id,
        'user_id': row.user_id,
        'rok': row.rok,
        'mesic': row.mesic,
        'odpracovano_h': float(row.odpracovano_h),
        'fixni_body': float(row.fixni_body) if row.fixni_body is not None else None,
        'poznamka': row.poznamka or '',
        'zmenil_jmeno': (
            f'{row.zmenil.jmeno} {row.zmenil.prijmeni}'.strip()
            if row.zmenil_id else None
        ),
        'upraveno': row.upraveno.isoformat() if row.upraveno else None,
    }
