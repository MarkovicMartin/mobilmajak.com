"""Zpracování nahrané faktury – extrakce + porovnání s pokladnou."""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .faktura_extract import extract_faktura_from_file
from .faktura_match import match_doklad_to_polozka
from .models import FinanceDoklad, NakladPolozka

logger = logging.getLogger(__name__)


def _media_path(rel: str) -> Path:
    return Path(settings.MEDIA_ROOT) / rel


def _apply_extracted(
    doklad: FinanceDoklad,
    extracted,
    *,
    overwrite_empty: bool = True,
    refresh_amounts: bool = False,
) -> list[str]:
    """Aplikuje vyčtená pole; vrátí seznam změněných polí."""
    changed = []
    mapping = {
        'dodavatel_nazev': extracted.dodavatel_nazev,
        'dodavatel_ico': extracted.dodavatel_ico,
        'cislo_faktury': extracted.cislo_faktury,
        'vs': getattr(extracted, 'vs', '') or '',
    }
    for field, value in mapping.items():
        if not value:
            continue
        current = getattr(doklad, field) or ''
        if overwrite_empty and not current:
            setattr(doklad, field, value[: getattr(FinanceDoklad._meta.get_field(field), 'max_length', 200)])
            changed.append(field)
        elif not overwrite_empty and value:
            setattr(doklad, field, value[: getattr(FinanceDoklad._meta.get_field(field), 'max_length', 200)])
            changed.append(field)

    for field in ('castka_bez_dph', 'dph_castka', 'castka_celkem'):
        raw = getattr(extracted, field, None)
        if not raw:
            continue
        if getattr(doklad, field) is not None and not refresh_amounts:
            continue
        try:
            setattr(doklad, field, Decimal(str(raw)))
            changed.append(field)
        except (InvalidOperation, ValueError):
            pass

    if extracted.dph_sazba and (doklad.dph_sazba is None or refresh_amounts):
        doklad.dph_sazba = extracted.dph_sazba
        changed.append('dph_sazba')

    from datetime import datetime

    def _set_date(field: str, raw: str) -> None:
        if not raw:
            return
        if getattr(doklad, field) and not refresh_amounts:
            return
        for fmt in ('%Y-%m-%d', '%d.%m.%Y', '%d. %m. %Y'):
            try:
                setattr(doklad, field, datetime.strptime(raw[:10], fmt).date())
                changed.append(field)
                return
            except ValueError:
                continue

    _set_date('datum_vystaveni', extracted.datum_vystaveni)
    _set_date('datum_splatnosti', getattr(extracted, 'datum_splatnosti', '') or '')
    return changed


def process_doklad_ocr(
    doklad_id: int,
    *,
    overwrite_empty: bool = True,
    refresh_amounts: bool = False,
) -> FinanceDoklad:
    doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    if not doklad.soubor:
        doklad.stav = FinanceDoklad.STAV_KE_KONTROLE
        doklad.ocr_raw = {'error': 'Chybí soubor'}
        doklad.save(update_fields=['stav', 'ocr_raw', 'upraveno'])
        return doklad

    path = _media_path(doklad.soubor)
    if not path.is_file():
        doklad.stav = FinanceDoklad.STAV_KE_KONTROLE
        doklad.ocr_raw = {'error': f'Soubor nenalezen: {doklad.soubor}'}
        doklad.save(update_fields=['stav', 'ocr_raw', 'upraveno'])
        return doklad

    extracted, raw_text, meta = extract_faktura_from_file(path)
    from .extract_train import aplikuj_sablony_na_extracted
    train_fields = aplikuj_sablony_na_extracted(doklad, extracted)
    if train_fields:
        meta = {**(meta or {}), 'extract_sablony': train_fields}
    ocr_payload = {
        'meta': meta,
        'extracted': extracted.to_dict(),
        'raw_text_preview': raw_text[:12000] if raw_text else '',
    }
    _apply_extracted(
        doklad, extracted,
        overwrite_empty=overwrite_empty,
        refresh_amounts=refresh_amounts or bool(train_fields),
    )

    polozka = doklad.naklad_polozka
    match = match_doklad_to_polozka(doklad, polozka)
    predchozi_spotreba = (doklad.match_detail or {}).get('spotreba')
    doklad.match_stav = match['stav']
    doklad.match_detail = match
    if isinstance(predchozi_spotreba, dict):
        doklad.match_detail['spotreba'] = predchozi_spotreba
    from .prijata_navrh import dopln_ucetni_navrh
    dopln_ucetni_navrh(doklad)
    doklad.ocr_raw = ocr_payload
    doklad.stav = FinanceDoklad.STAV_KE_KONTROLE
    doklad.upraveno = timezone.now()

    update_fields = [
        'dodavatel_nazev', 'dodavatel_ico', 'cislo_faktury', 'vs',
        'datum_vystaveni', 'datum_splatnosti',
        'castka_bez_dph', 'dph_castka', 'castka_celkem', 'dph_sazba',
        'match_stav', 'match_detail', 'ocr_raw', 'stav', 'upraveno',
    ]
    doklad.save(update_fields=update_fields)

    if polozka and doklad.castka_bez_dph is not None:
        polozka.castka_bez_dph = doklad.castka_bez_dph
        polozka.dph_castka = doklad.dph_castka
        polozka.dph_sazba = doklad.dph_sazba
        if doklad.castka_bez_dph is not None and doklad.dph_castka is not None:
            polozka.dph_stav = NakladPolozka.DPH_STAV_SPAROVANO
        polozka.save(update_fields=['castka_bez_dph', 'dph_castka', 'dph_sazba', 'dph_stav'])

    if not doklad.naklad_polozka_id:
        from .doklady import try_auto_link_doklad
        try_auto_link_doklad(doklad)
        doklad.refresh_from_db()

    return maybe_auto_schvalit_pokladnu(doklad)


def _pokladna_shoda_ke_schvaleni(doklad: FinanceDoklad) -> bool:
    """Pokladna: název i částka sedí na výdej. Účet na schválení čeká."""
    from .models import is_bank_zdroj

    if doklad.druh == FinanceDoklad.DRUH_DOBROPIS or doklad.flexi_id:
        return False
    if doklad.stav not in (
        FinanceDoklad.STAV_CEKA_NA_OCR,
        FinanceDoklad.STAV_KE_KONTROLE,
        FinanceDoklad.STAV_NOVA,
    ):
        return False
    polozka = doklad.naklad_polozka
    if not polozka or is_bank_zdroj(polozka.zdroj):
        return False
    if polozka.zdroj != NakladPolozka.ZDROJ_SYMPLIO_POKLADNA:
        return False
    from .ucetni_pravidla import bez_diakritiky, je_spotreba_poznamka
    text = bez_diakritiky(f'{polozka.popis} {doklad.dodavatel_nazev}')
    spotreba = (doklad.match_detail or {}).get('spotreba')
    if je_spotreba_poznamka(text) and not (isinstance(spotreba, dict) and spotreba.get('potvrzeno')):
        return False
    detail = doklad.match_detail or {}
    if (detail.get('stav') or doklad.match_stav) != FinanceDoklad.MATCH_OK:
        return False
    ok_poles = {
        row.get('pole')
        for row in (detail.get('checks') or [])
        if row.get('stav') == FinanceDoklad.MATCH_OK
    }
    return 'dodavatel' in ok_poles and 'castka_celkem' in ok_poles


def maybe_auto_schvalit_pokladnu(doklad: FinanceDoklad) -> FinanceDoklad:
    """Sedící pokladní doklad schválí a odešle do Flexi. Pohyb na účtu nechá ve frontě."""
    doklad.refresh_from_db()
    if not _pokladna_shoda_ke_schvaleni(doklad):
        return doklad
    detail = dict(doklad.match_detail or {})
    detail['auto_schvaleno'] = True
    doklad.match_detail = detail
    doklad.save(update_fields=['match_detail', 'upraveno'])
    doklad = schvalit_doklad(doklad, None)
    from .services import log_finance_system
    log_finance_system('doklad_schvalit', f'id={doklad.id} auto pokladna')
    return doklad


def schvalit_doklad(doklad: FinanceDoklad, user_id: int | None) -> FinanceDoklad:
    doklad.stav = FinanceDoklad.STAV_SCHVALENO
    doklad.schvalil_user_id = user_id
    doklad.schvaleno = timezone.now()
    doklad.upraveno = timezone.now()
    doklad.save(update_fields=['stav', 'schvalil_user_id', 'schvaleno', 'upraveno'])
    polozka = doklad.naklad_polozka
    if polozka:
        if doklad.castka_bez_dph is not None:
            polozka.castka_bez_dph = doklad.castka_bez_dph
            polozka.dph_castka = doklad.dph_castka
            polozka.dph_sazba = doklad.dph_sazba
            polozka.dph_stav = NakladPolozka.DPH_STAV_SPAROVANO
            polozka.save(update_fields=['castka_bez_dph', 'dph_castka', 'dph_sazba', 'dph_stav'])

    if doklad.druh == FinanceDoklad.DRUH_DOBROPIS:
        from .dobropis_flexi import odeslat_dobropis_do_flexi
        return odeslat_dobropis_do_flexi(doklad, reuse_existing=True)

    from .flexi_sync import sync_doklad_to_flexi

    try:
        flexi_result = sync_doklad_to_flexi(doklad)
    except Exception as exc:
        logger.exception('Flexi sync failed doklad=%s', doklad.id)
        flexi_result = {'ok': False, 'error': str(exc)[:500]}

    detail = dict(doklad.match_detail or {})
    detail['flexi'] = flexi_result
    doklad.match_detail = detail
    update_fields = ['match_detail', 'upraveno']
    doklad.upraveno = timezone.now()
    evidence = ((flexi_result.get('matched_by') or {}).get('evidence') or 'faktura-prijata')
    if (
        flexi_result.get('ok')
        and flexi_result.get('flexi_id')
        and not flexi_result.get('skipped')
        and evidence in ('faktura-prijata', 'pokladni-pohyb')
    ):
        doklad.flexi_id = str(flexi_result['flexi_id'])[:32]
        doklad.stav = FinanceDoklad.STAV_ODESLANO_FLEXI
        update_fields.extend(['flexi_id', 'stav'])
    doklad.save(update_fields=update_fields)
    return doklad


def odeslat_doklad_do_flexi(doklad: FinanceDoklad) -> FinanceDoklad:
    """Opakovaný pokus o odeslání přílohy (po schválení / chybě)."""
    from .flexi_sync import sync_doklad_to_flexi

    try:
        flexi_result = sync_doklad_to_flexi(doklad)
    except Exception as exc:
        logger.exception('Flexi sync retry failed doklad=%s', doklad.id)
        flexi_result = {'ok': False, 'error': str(exc)[:500]}

    detail = dict(doklad.match_detail or {})
    detail['flexi'] = flexi_result
    doklad.match_detail = detail
    doklad.upraveno = timezone.now()
    update_fields = ['match_detail', 'upraveno']
    evidence = ((flexi_result.get('matched_by') or {}).get('evidence') or 'faktura-prijata')
    if (
        flexi_result.get('ok')
        and flexi_result.get('flexi_id')
        and evidence in ('faktura-prijata', 'pokladni-pohyb')
    ):
        doklad.flexi_id = str(flexi_result['flexi_id'])[:32]
        doklad.stav = FinanceDoklad.STAV_ODESLANO_FLEXI
        update_fields.extend(['flexi_id', 'stav'])
    doklad.save(update_fields=update_fields)
    return doklad


def zamitnout_doklad(doklad: FinanceDoklad, user_id: int, duvod: str = '') -> FinanceDoklad:
    doklad.stav = FinanceDoklad.STAV_ZAMITNUTO
    doklad.schvalil_user_id = user_id
    doklad.schvaleno = timezone.now()
    doklad.upraveno = timezone.now()
    detail = doklad.match_detail or {}
    detail['zamitnuto_duvod'] = (duvod or '')[:500]
    doklad.match_detail = detail
    doklad.save(update_fields=['stav', 'schvalil_user_id', 'schvaleno', 'upraveno', 'match_detail'])
    return doklad
