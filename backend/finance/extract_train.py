"""Ruční opravy vyčítání FA: oblast na stránce → šablona pro dodavatele."""
from __future__ import annotations

import logging
import re
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .faktura_extract import _AMOUNT_RE, _normalize_amount_str, _tesseract_image
from .models import FinanceDoklad, FinanceExtractSablona
from .ocr_deps import configure_pytesseract, which_ocr_bin

logger = logging.getLogger(__name__)

_POLE_CASTKY = {
    FinanceExtractSablona.POLE_ZAKLAD,
    FinanceExtractSablona.POLE_DPH,
    FinanceExtractSablona.POLE_CELKEM,
}


def _media_path(rel: str) -> Path:
    return Path(settings.MEDIA_ROOT) / rel


def pocet_stran(path: Path) -> int:
    suffix = path.suffix.lower()
    if suffix in {'.jpg', '.jpeg', '.png', '.webp'}:
        return 1
    try:
        from pypdf import PdfReader
        return max(1, len(PdfReader(str(path)).pages))
    except Exception:
        return 1


def _render_pdfium_png(path: Path, strana: int, dpi: int) -> bytes:
    import pypdfium2 as pdfium
    from PIL import Image  # noqa: F401 – pdfium vrací PIL

    doc = pdfium.PdfDocument(str(path))
    try:
        if strana < 1 or strana > len(doc):
            raise RuntimeError(f'Stránka {strana} neexistuje (celkem {len(doc)}).')
        page = doc[strana - 1]
        scale = max(0.5, float(dpi) / 72.0)
        pil = page.render(scale=scale).to_pil()
        if pil.mode not in ('RGB', 'L'):
            pil = pil.convert('RGB')
        buf = BytesIO()
        pil.save(buf, format='PNG')
        return buf.getvalue()
    finally:
        doc.close()


def render_strana_png(path: Path, strana: int = 1, dpi: int = 150) -> bytes:
    """PNG náhled stránky (1-based)."""
    strana = max(1, int(strana or 1))
    suffix = path.suffix.lower()
    if suffix in {'.jpg', '.jpeg', '.png', '.webp'}:
        from PIL import Image
        img = Image.open(path)
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        buf = BytesIO()
        img.save(buf, format='PNG')
        return buf.getvalue()

    pdftoppm = which_ocr_bin('pdftoppm')
    if pdftoppm:
        with tempfile.TemporaryDirectory() as tmp:
            out_prefix = str(Path(tmp) / 'page')
            subprocess.run(
                [
                    pdftoppm, '-png', '-r', str(dpi),
                    '-f', str(strana), '-l', str(strana),
                    str(path), out_prefix,
                ],
                check=True, capture_output=True, timeout=60,
            )
            files = sorted(Path(tmp).glob('page*.png'))
            if not files:
                raise RuntimeError(f'Stránku {strana} se nepodařilo vyrenderovat.')
            return files[0].read_bytes()

    try:
        return _render_pdfium_png(path, strana, dpi)
    except ImportError as exc:
        raise RuntimeError('Na serveru chybí pdftoppm i pypdfium2.') from exc
    except Exception as exc:
        raise RuntimeError(f'Náhled PDF selhal: {exc}') from exc


def _crop_rel(img, x: float, y: float, w: float, h: float):
    width, height = img.size
    left = max(0, int(float(x) * width))
    top = max(0, int(float(y) * height))
    right = min(width, int((float(x) + float(w)) * width))
    bottom = min(height, int((float(y) + float(h)) * height))
    if right <= left or bottom <= top:
        raise ValueError('Prázdná oblast.')
    return img.crop((left, top, right, bottom))


def ocr_oblast(
    path: Path,
    *,
    strana: int,
    x: float,
    y: float,
    w: float,
    h: float,
) -> str:
    from PIL import Image

    png = render_strana_png(path, strana=strana, dpi=200)
    img = Image.open(BytesIO(png))
    crop = _crop_rel(img, x, y, w, h)
    if not configure_pytesseract():
        raise RuntimeError('Tesseract není dostupný.')
    return (_tesseract_image(crop) or '').strip()


def _vyber_hodnotu(text: str, pole: str) -> str:
    raw = (text or '').strip()
    if not raw:
        return ''
    if pole in _POLE_CASTKY:
        values: list[Decimal] = []
        for m in _AMOUNT_RE.finditer(raw.replace('\n', ' ')):
            val = _normalize_amount_str(m.group('num'))
            if not val:
                continue
            try:
                d = Decimal(val)
            except InvalidOperation:
                continue
            if d <= 0:
                continue
            values.append(d)
        if not values:
            return ''
        return str(max(values).quantize(Decimal('0.01')))
    if pole == FinanceExtractSablona.POLE_DATUM:
        m = re.search(r'(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})', raw)
        if not m:
            return ''
        return f'{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}'
    # číslo / VS – vezmi poslední alfanumerický token s číslicí
    tokens = re.findall(r'[A-Za-z0-9][\w./\-]{2,}', raw)
    for token in reversed(tokens):
        if re.search(r'\d', token):
            return token[:64]
    return raw[:64]


def uloz_opravu(
    doklad: FinanceDoklad,
    *,
    pole: str,
    strana: int,
    x: float,
    y: float,
    w: float,
    h: float,
    hodnota: str = '',
    user_id: int | None = None,
) -> tuple[FinanceExtractSablona, str]:
    """OCR oblasti (nebo daná hodnota) → uloží šablonu a vrátí (šablona, hodnota)."""
    if pole not in dict(FinanceExtractSablona.POLE_CHOICES):
        raise ValueError('Neplatné pole.')
    if not doklad.soubor:
        raise ValueError('Doklad nemá soubor.')
    path = _media_path(doklad.soubor)
    if not path.is_file():
        raise ValueError('Soubor dokladu nenalezen.')

    strana = max(1, int(strana or 1))
    for name, val in (('x', x), ('y', y), ('w', w), ('h', h)):
        try:
            num = float(val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'Neplatná oblast ({name}).') from exc
        if num < 0 or num > 1.5:
            raise ValueError(f'Oblast mimo stránku ({name}).')
    if float(w) < 0.005 or float(h) < 0.005:
        raise ValueError('Oblast je příliš malá.')

    hodnota = (hodnota or '').strip()
    if not hodnota:
        text = ocr_oblast(path, strana=strana, x=float(x), y=float(y), w=float(w), h=float(h))
        hodnota = _vyber_hodnotu(text, pole)
        if not hodnota:
            raise ValueError(f'Z oblasti se nepodařilo vyčíst hodnotu. OCR: {text[:120]!r}')

    ico = re.sub(r'\D', '', doklad.dodavatel_ico or '')
    qs = FinanceExtractSablona.objects.filter(pole=pole, aktivni=True, strana=strana)
    if ico:
        qs = qs.filter(dodavatel_ico=ico)
    else:
        qs = qs.filter(
            dodavatel_ico='',
            dodavatel_nazev__iexact=(doklad.dodavatel_nazev or '').strip(),
        )
    sablona = qs.order_by('-id').first()
    now = timezone.now()
    if sablona:
        sablona.x = Decimal(str(round(float(x), 5)))
        sablona.y = Decimal(str(round(float(y), 5)))
        sablona.w = Decimal(str(round(float(w), 5)))
        sablona.h = Decimal(str(round(float(h), 5)))
        sablona.hodnota_priklad = hodnota[:64]
        sablona.zdroj_doklad = doklad
        sablona.dodavatel_nazev = (doklad.dodavatel_nazev or '')[:200]
        sablona.upraveno = now
        sablona.vytvoril_user_id = user_id
        sablona.save()
    else:
        sablona = FinanceExtractSablona.objects.create(
            dodavatel_ico=ico,
            dodavatel_nazev=(doklad.dodavatel_nazev or '')[:200],
            pole=pole,
            strana=strana,
            x=Decimal(str(round(float(x), 5))),
            y=Decimal(str(round(float(y), 5))),
            w=Decimal(str(round(float(w), 5))),
            h=Decimal(str(round(float(h), 5))),
            hodnota_priklad=hodnota[:64],
            zdroj_doklad=doklad,
            vytvoril_user_id=user_id,
            upraveno=now,
        )

    _aplikuj_hodnotu_na_doklad(doklad, pole, hodnota)
    return sablona, hodnota


def _aplikuj_hodnotu_na_doklad(doklad: FinanceDoklad, pole: str, hodnota: str) -> None:
    from datetime import datetime

    if pole in _POLE_CASTKY:
        try:
            setattr(doklad, pole, Decimal(str(hodnota)))
        except (InvalidOperation, ValueError):
            return
    elif pole == FinanceExtractSablona.POLE_DATUM:
        for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
            try:
                doklad.datum_vystaveni = datetime.strptime(hodnota[:10], fmt).date()
                break
            except ValueError:
                continue
    elif pole == FinanceExtractSablona.POLE_CISLO:
        doklad.cislo_faktury = hodnota[:64]
    elif pole == FinanceExtractSablona.POLE_VS:
        doklad.vs = re.sub(r'\D', '', hodnota)[:32] or hodnota[:32]
    doklad.upraveno = timezone.now()
    doklad.save()


def sablony_pro_doklad(doklad: FinanceDoklad):
    ico = re.sub(r'\D', '', doklad.dodavatel_ico or '')
    qs = FinanceExtractSablona.objects.filter(aktivni=True)
    if ico:
        return list(qs.filter(dodavatel_ico=ico).order_by('pole', '-id'))
    nazev = (doklad.dodavatel_nazev or '').strip()
    if nazev:
        return list(qs.filter(dodavatel_ico='', dodavatel_nazev__iexact=nazev).order_by('pole', '-id'))
    return []


def aplikuj_sablony_na_extracted(doklad: FinanceDoklad, extracted) -> list[str]:
    """Po klasickém OCR doplní pole ze šablon dodavatele. Vrací změněná pole."""
    if not doklad.soubor:
        return []
    path = _media_path(doklad.soubor)
    if not path.is_file():
        return []
    seen_pole: set[str] = set()
    changed: list[str] = []
    for sablona in sablony_pro_doklad(doklad):
        if sablona.pole in seen_pole:
            continue
        seen_pole.add(sablona.pole)
        try:
            text = ocr_oblast(
                path,
                strana=sablona.strana,
                x=float(sablona.x),
                y=float(sablona.y),
                w=float(sablona.w),
                h=float(sablona.h),
            )
            hodnota = _vyber_hodnotu(text, sablona.pole)
        except Exception as exc:
            logger.info('Šablona %s selhala: %s', sablona.id, exc)
            continue
        if not hodnota:
            continue
        setattr(extracted, sablona.pole, hodnota)
        if sablona.pole == FinanceExtractSablona.POLE_DPH and not getattr(extracted, 'dph_sazba', None):
            extracted.dph_sazba = 21
        changed.append(sablona.pole)
    return changed


def serialize_sablona(s: FinanceExtractSablona) -> dict:
    return {
        'id': s.id,
        'dodavatel_ico': s.dodavatel_ico,
        'dodavatel_nazev': s.dodavatel_nazev,
        'pole': s.pole,
        'pole_label': s.get_pole_display(),
        'strana': s.strana,
        'x': float(s.x),
        'y': float(s.y),
        'w': float(s.w),
        'h': float(s.h),
        'hodnota_priklad': s.hodnota_priklad,
        'aktivni': s.aktivni,
    }
