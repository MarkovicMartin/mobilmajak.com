"""Čtvrteční Slack přehled: audit kategorií zboží a nezařazené náklady."""
from __future__ import annotations

from datetime import date

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from finance.services import get_finance_counts
from plans.models import KategorieZboziClaim
from users.models import WebUser

_MESICE = (
    '',
    'leden',
    'únor',
    'březen',
    'duben',
    'květen',
    'červen',
    'červenec',
    'srpen',
    'září',
    'říjen',
    'listopad',
    'prosinec',
)


def digest_app_base_url() -> str:
    return (getattr(settings, 'MOBILMAJAK_APP_URL', None) or 'https://mobilmajak.com').rstrip('/')


def mesic_label(day: date) -> str:
    return f'{_MESICE[day.month]} {day.year}'


def collect_thursday_counts(day: date | None = None) -> dict:
    """Počty, které sedí na obrazovky Kategorie zboží → Audit a Finance → Platby."""
    day = day or timezone.localdate()
    pending = KategorieZboziClaim.objects.filter(zkontrolovano=False)
    audit_mesic = pending.filter(rok=day.year, mesic=day.month).count()
    audit_starsi = pending.filter(
        Q(rok__lt=day.year) | Q(rok=day.year, mesic__lt=day.month),
    ).count()
    return {
        'day': day,
        'mesic_label': mesic_label(day),
        'audit_mesic': audit_mesic,
        'audit_starsi': audit_starsi,
        'nezarazene': get_finance_counts()['nezarazene'],
    }


def format_thursday_digest(counts: dict, *, test: bool = False) -> str:
    base = digest_app_base_url()
    lines = []
    if test:
        lines.append('🧪 *Test čtvrtečního přehledu*')
        lines.append('_Po nasazení půjde tahle zpráva Janu Bajtkovi každý čtvrtek v 9:00._')
        lines.append('')
    else:
        lines.append('📊 *Čtvrteční přehled*')
        lines.append('')

    lines.append(
        f"*Kategorie zboží – k auditu* ({counts['mesic_label']}): {counts['audit_mesic']}"
    )
    lines.append(f"<{base}/kategorie-zbozi/audit|Otevřít audit>")
    if counts['audit_starsi']:
        lines.append(f"Starší měsíce ještě nezkontrolované: {counts['audit_starsi']}")
    lines.append('')
    lines.append(f"*Finance – nezařazené náklady:* {counts['nezarazene']}")
    lines.append(f"<{base}/finance/platby|Otevřít platby k zařazení>")
    return '\n'.join(lines)


def bajtek_user() -> WebUser | None:
    qs = WebUser.objects.filter(aktivni=True, prijmeni__iexact='Bajtek')
    preferred = qs.filter(email__iexact='jan.bajtek@mobilmajak.cz').first()
    return preferred or qs.order_by('id').first()


def resolve_digest_user(identifier: str) -> WebUser | None:
    """Přihlašovací jméno, příjmení, nebo „jméno příjmení“."""
    from analytics.slack_report import resolve_daily_report_user

    ident = (identifier or '').strip()
    if not ident:
        return None
    user = resolve_daily_report_user(ident)
    if user:
        return user
    parts = ident.split()
    if len(parts) < 2:
        return None
    return WebUser.objects.filter(
        aktivni=True,
        jmeno__iexact=parts[0],
        prijmeni__iexact=' '.join(parts[1:]),
    ).first()
