"""Skladové výdejky – seznam a souhrny pro payroll panel."""
from __future__ import annotations

from datetime import date

from django.db.models import Count, Sum

from analytics.sklad_vydejky_parse import (
    DUVOD_KATEGORIE_LABELS,
    SKLAD_TYP_LABELS,
    VYDEJKA_ALLOWED_SUBTYPES,
)
from analytics.symplio_urls import symplio_doklad_pdf_url, symplio_sklad_doklady_day_url


def _month_bounds(rok: int, mesic: int) -> tuple[date, date]:
    import calendar
    last = calendar.monthrange(rok, mesic)[1]
    return date(rok, mesic, 1), date(rok, mesic, last)


def vydejky_queryset_for_month(rok: int, mesic: int):
    from analytics.models import SkladVydejka

    start, end = _month_bounds(rok, mesic)
    return (
        SkladVydejka.objects.filter(
            vystaveno__gte=start,
            vystaveno__lte=end,
            symplio_subtype__in=VYDEJKA_ALLOWED_SUBTYPES,
        )
        .defer('imported_at')
        .prefetch_related('polozky')
    )


def _resolve_spravce_ids(spravce_names: set[str]) -> dict[str, int]:
    if not spravce_names:
        return {}
    from users.models import WebUser

    out = {}
    for user in WebUser.objects.all().only('id', 'jmeno', 'prijmeni'):
        label = f'{user.jmeno} {user.prijmeni}'.strip()
        if label in spravce_names:
            out[label] = user.id
    return out


def _vazba_prodej_info_batch(vazby: set[str]) -> dict[str, dict]:
    clean = {v.strip() for v in vazby if v and str(v).strip()}
    if not clean:
        return {}
    from analytics.models import WebProdejeAll

    found: dict[str, dict] = {}
    for row in (
        WebProdejeAll.objects.filter(doklad__in=clean)
        .order_by('doklad', '-typ')
        .values('doklad', 'typ')
    ):
        doklad = row['doklad']
        if doklad not in found:
            found[doklad] = row

    out: dict[str, dict] = {}
    for vazba in clean:
        row = found.get(vazba)
        if row:
            out[vazba] = {
                'vazba_nalezena': True,
                'vazba_doklad': row['doklad'],
                'vazba_datum': row['typ'].isoformat() if row.get('typ') else None,
                'symplio_vazba_url': symplio_doklad_pdf_url(vazba),
            }
        else:
            out[vazba] = {
                'vazba_nalezena': False,
                'vazba_doklad': vazba,
                'vazba_datum': None,
                'symplio_vazba_url': symplio_doklad_pdf_url(vazba),
            }
    return out


def _vazba_prodej_info(vazba: str | None) -> dict:
    if not vazba:
        return {'vazba_nalezena': False, 'vazba_doklad': None, 'vazba_datum': None, 'symplio_vazba_url': None}
    return _vazba_prodej_info_batch({vazba}).get(vazba.strip(), {
        'vazba_nalezena': False,
        'vazba_doklad': vazba,
        'vazba_datum': None,
        'symplio_vazba_url': symplio_doklad_pdf_url(vazba),
    })


def vydejky_totals(qs) -> dict:
    # Součet částky nesmí jít ve stejném dotazu jako Count('polozky'):
    # join na položky by částku dokladu započítal tolikrát, kolik má řádků.
    header = qs.aggregate(
        doklady=Count('pk'),
        castka=Sum('castka_s_dph'),
    )
    from analytics.models import SkladVydejkaPolozka

    polozky = SkladVydejkaPolozka.objects.filter(doklad__in=qs.values('pk')).count()
    return {
        'doklady': int(header['doklady'] or 0),
        'polozky': int(polozky or 0),
        'castka': float(header['castka'] or 0),
    }


def vydejky_summary_by_spravce(qs) -> list[dict]:
    rows = (
        qs.exclude(spravce__isnull=True)
        .exclude(spravce='')
        .values('spravce')
        .annotate(
            doklady=Count('pk'),
            castka=Sum('castka_s_dph'),
        )
        .order_by('-doklady', 'spravce')
    )
    from analytics.models import SkladVydejkaPolozka

    polozky_by_spravce = {
        row['doklad__spravce']: int(row['polozky'] or 0)
        for row in (
            SkladVydejkaPolozka.objects.filter(doklad__in=qs.values('pk'))
            .values('doklad__spravce')
            .annotate(polozky=Count('id'))
        )
    }
    return [
        {
            'spravce': row['spravce'],
            'doklady': int(row['doklady'] or 0),
            'polozky': polozky_by_spravce.get(row['spravce'], 0),
            'castka': float(row['castka'] or 0),
        }
        for row in rows
    ]


def duvod_totals_from_rows(rows: list[dict]) -> dict[str, int]:
    out = {'rucni': 0, 'spotreba': 0, 'reklamace': 0}
    for row in rows:
        key = row.get('duvod_kategorie')
        if key in out:
            out[key] += 1
    return out


def list_vydejky(qs, *, duvod_kategorie: str | None = None, sklad_typ: str | None = None) -> list[dict]:
    if duvod_kategorie:
        qs = qs.filter(duvod_kategorie=duvod_kategorie)
    if sklad_typ:
        qs = qs.filter(sklad_typ=sklad_typ)

    spravce_names = set(
        qs.exclude(spravce__isnull=True).exclude(spravce='').values_list('spravce', flat=True)
    )
    spravce_ids = _resolve_spravce_ids(spravce_names)
    vazby = {doc.vazba.strip() for doc in qs if doc.vazba}
    vazba_info_map = _vazba_prodej_info_batch(vazby)

    rows = []
    for doc in qs.order_by('-vystaveno', 'doklad'):
        polozky = []
        for p in doc.polozky.all():
            polozky.append({
                'kod': p.kod,
                'nazev': (p.nazev or '')[:100],
                'kusy': int(p.pocet_kusu or 0),
                'cena_ks_bez_dph': float(p.cena_ks_bez_dph) if p.cena_ks_bez_dph is not None else None,
                'castka': float(p.cena_celkem_bez_dph) if p.cena_celkem_bez_dph is not None else None,
                'stredisko': p.stredisko,
            })
        vazba_key = doc.vazba.strip() if doc.vazba else None
        vazba_info = vazba_info_map.get(vazba_key, {
            'vazba_nalezena': False,
            'vazba_doklad': vazba_key,
            'vazba_datum': None,
            'symplio_vazba_url': symplio_doklad_pdf_url(vazba_key) if vazba_key else None,
        })
        datum_iso = doc.vystaveno.isoformat()
        rows.append({
            'datum': datum_iso,
            'doklad': doc.doklad,
            'symplio_doklad_url': symplio_doklad_pdf_url(doc.doklad),
            'symplio_den_url': symplio_sklad_doklady_day_url(datum_iso),
            'duvod_vyskladneni': doc.duvod_vyskladneni,
            'duvod_kategorie': doc.duvod_kategorie,
            'duvod_kategorie_label': DUVOD_KATEGORIE_LABELS.get(doc.duvod_kategorie, doc.duvod_kategorie),
            'sklad_typ': doc.sklad_typ,
            'sklad_typ_label': SKLAD_TYP_LABELS.get(doc.sklad_typ, doc.sklad_typ),
            'symplio_subtype': doc.symplio_subtype,
            'spravce': doc.spravce,
            'id_spravce': spravce_ids.get(doc.spravce),
            'vazba': doc.vazba,
            'castka_s_dph': float(doc.castka_s_dph or 0),
            'castka_bez_dph': float(doc.castka_bez_dph or 0),
            'polozky': polozky,
            **vazba_info,
        })
    return rows
