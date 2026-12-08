"""Finance API – všechny endpointy ADMIN-only."""
import calendar
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db.models import Count, F, Sum
from django.db.models.functions import Abs, Coalesce
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .fio_status import FIO_DISABLED_MESSAGE, get_fio_import_status
from .models import FinanceDoklad, FioKategorizacniPravidlo, NakladKategorie, NakladPolozka
from .permissions import (
    accessible_store_ids,
    finance_admin_view,
    finance_invoice_view,
    invoice_prodejny_context,
    is_finance_admin,
    naklady_qs_for_invoice_user,
    DOKLAD_STAV_K_OPRAVE,
    user_can_delete_doklad,
    user_can_edit_doklad,
    user_can_upload_doklad,
)
from .doklady import (
    create_orphan_doklad,
    link_doklad_to_polozka,
    replace_doklad_file,
    serialize_doklad,
    smazat_doklad,
)
from .dobropis_flexi import (
    aktualizuj_dobropis,
    odeslat_dobropis_do_flexi,
    ulozit_dobropis_ze_souboru,
    vytvor_dobropis_partnertele,
)
from .faktura_process import process_doklad_ocr, schvalit_doklad, zamitnout_doklad, odeslat_doklad_do_flexi
from .zustatky import period_zustatky
from .services import (
    apply_all_pravidla_to_nezarazene,
    apply_pravidlo_to_nezarazene,
    compute_stav_rozdilu,
    get_finance_counts,
    qs_ceka_na_fakturu,
    get_last_fio_import_info,
    log_finance_audit,
    navrh_pravidla_from_polozka,
    pravidlo_ma_klic,
    resolve_dph_stav,
    serialize_naklad_polozka,
    serialize_naklad_polozky,
    serialize_pravidlo,
    typ_platby_from_castka,
    upsert_pravidlo_from_polozka,
)


def _no_store_response(data, status_code=status.HTTP_200_OK):
    resp = Response(data, status=status_code)
    resp['Cache-Control'] = 'no-store'
    return resp


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def finance_status(request):
    fio = get_fio_import_status()
    counts = get_finance_counts()
    last_import = get_last_fio_import_info()
    log_finance_audit(request, 'status')
    return _no_store_response({
        'fio': {
            'available': fio['available'],
            'enabled': fio['enabled'],
            'message': fio['message'] or FIO_DISABLED_MESSAGE,
            'last_import': last_import,
        },
        'counts': counts,
        'manual_naklady': True,
    })


def _serialize_kategorie(k: NakladKategorie) -> dict:
    return {
        'id': k.id,
        'nazev': k.nazev,
        'poradi': k.poradi,
        'parent_id': k.parent_id,
        'typ_dph': k.typ_dph,
    }


def _parse_parent_id(parent_id):
    if parent_id in (None, ''):
        return None, None
    try:
        parent_id = int(parent_id)
    except (TypeError, ValueError):
        return None, 'Neplatný parent_id'
    if not NakladKategorie.objects.filter(pk=parent_id).exists():
        return None, 'Nadřazená kategorie neexistuje'
    return parent_id, None


def _truthy(value, default=True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ('0', 'false', 'no', '')


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklad_kategorie_list(request):
    if request.method == 'POST':
        data = request.data
        nazev = (data.get('nazev') or '').strip()
        if not nazev:
            return _no_store_response({'error': 'Chybí název'}, status.HTTP_400_BAD_REQUEST)
        if NakladKategorie.objects.filter(nazev=nazev).exists():
            return _no_store_response(
                {'error': 'Kategorie s tímto názvem už existuje'},
                status.HTTP_400_BAD_REQUEST,
            )

        parent_id, err = _parse_parent_id(data.get('parent_id'))
        if err:
            return _no_store_response({'error': err}, status.HTTP_400_BAD_REQUEST)

        typ_dph = (data.get('typ_dph') or NakladKategorie.TYP_DPH_Z_FAKTURY).strip()
        if typ_dph not in dict(NakladKategorie.TYP_DPH_CHOICES):
            return _no_store_response(
                {'error': 'typ_dph musí být z_faktury nebo bez'},
                status.HTTP_400_BAD_REQUEST,
            )

        poradi = data.get('poradi', 0)
        try:
            poradi = int(poradi)
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatné pořadí'}, status.HTTP_400_BAD_REQUEST)

        kat = NakladKategorie.objects.create(
            nazev=nazev[:120],
            parent_id=parent_id,
            typ_dph=typ_dph,
            poradi=poradi,
            aktivni=True,
        )
        log_finance_audit(request, 'kategorie_create', f'id={kat.id}')
        return _no_store_response(_serialize_kategorie(kat), status.HTTP_201_CREATED)

    log_finance_audit(request, 'kategorie_list')
    rows = NakladKategorie.objects.filter(aktivni=True).order_by('poradi', 'nazev')
    return _no_store_response([_serialize_kategorie(k) for k in rows])


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklad_kategorie_detail(request, kategorie_id):
    try:
        kat = NakladKategorie.objects.get(pk=kategorie_id)
    except NakladKategorie.DoesNotExist:
        return _no_store_response({'error': 'Kategorie nenalezena'}, status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        polozky_n = NakladPolozka.objects.filter(kategorie_id=kat.id).count()
        pravidla_n = FioKategorizacniPravidlo.objects.filter(kategorie_id=kat.id).count()
        NakladPolozka.objects.filter(kategorie_id=kat.id).exclude(
            ignorovat=True,
        ).exclude(stav=NakladPolozka.STAV_IGNOROVAT).update(
            kategorie_id=None,
            stav=NakladPolozka.STAV_NEZARAZENO,
        )
        NakladPolozka.objects.filter(kategorie_id=kat.id).update(kategorie_id=None)
        FioKategorizacniPravidlo.objects.filter(kategorie_id=kat.id).update(
            kategorie_id=None, aktivni=False,
        )
        NakladKategorie.objects.filter(parent_id=kat.id).update(parent_id=None)
        kat.delete()
        log_finance_audit(request, 'kategorie_delete', f'id={kategorie_id}')
        return _no_store_response({'ok': True, 'polozky': polozky_n, 'pravidla': pravidla_n})

    data = request.data
    if 'nazev' in data:
        nazev = (data.get('nazev') or '').strip()
        if not nazev:
            return _no_store_response({'error': 'Chybí název'}, status.HTTP_400_BAD_REQUEST)
        if NakladKategorie.objects.filter(nazev=nazev).exclude(pk=kat.id).exists():
            return _no_store_response(
                {'error': 'Kategorie s tímto názvem už existuje'},
                status.HTTP_400_BAD_REQUEST,
            )
        kat.nazev = nazev[:120]
    if 'parent_id' in data:
        parent_id, err = _parse_parent_id(data.get('parent_id'))
        if err:
            return _no_store_response({'error': err}, status.HTTP_400_BAD_REQUEST)
        if parent_id == kat.id:
            return _no_store_response({'error': 'Kategorie nemůže být nadřazená sama sobě'}, status.HTTP_400_BAD_REQUEST)
        kat.parent_id = parent_id
    if 'typ_dph' in data:
        typ_dph = (data.get('typ_dph') or '').strip()
        if typ_dph not in dict(NakladKategorie.TYP_DPH_CHOICES):
            return _no_store_response(
                {'error': 'typ_dph musí být z_faktury nebo bez'},
                status.HTTP_400_BAD_REQUEST,
            )
        kat.typ_dph = typ_dph
    if 'poradi' in data:
        try:
            kat.poradi = int(data.get('poradi') or 0)
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatné pořadí'}, status.HTTP_400_BAD_REQUEST)
    kat.save()
    log_finance_audit(request, 'kategorie_update', f'id={kat.id}')
    return _no_store_response(_serialize_kategorie(kat))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklady_nezarazene(request):
    log_finance_audit(request, 'naklady_nezarazene')
    bez_faktury = request.GET.get('bez_faktury', '').strip().lower() in ('1', 'true', 'yes')
    if bez_faktury:
        qs = (
            qs_ceka_na_fakturu()
            .select_related('kategorie', 'doklad')
            .order_by('-datum', '-id')
        )
    else:
        qs = (
            NakladPolozka.objects.filter(stav=NakladPolozka.STAV_NEZARAZENO)
            .select_related('kategorie', 'doklad')
            .order_by('-datum', '-id')
        )
    return _no_store_response(serialize_naklad_polozky(qs[:500]))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklady_prehled(request):
    """Přehled zařazení – auto / ručně / chybí."""
    log_finance_audit(request, 'naklady_prehled')
    stav = (request.GET.get('stav') or 'vse').strip().lower()
    zdroj = (request.GET.get('zdroj') or '').strip()
    qs = (
        NakladPolozka.objects.filter(typ_platby=NakladPolozka.TYP_PLATBY_ODCHOZI)
        .select_related('kategorie', 'doklad')
        .order_by('-datum', '-id')
    )
    if stav == 'nezarazeno':
        qs = qs.filter(stav=NakladPolozka.STAV_NEZARAZENO)
    elif stav == 'auto':
        qs = qs.filter(stav=NakladPolozka.STAV_ZARAZENO, zarazeno_automaticky=True)
    elif stav == 'rucne':
        qs = qs.filter(stav=NakladPolozka.STAV_RUCNE)
    elif stav == 'ignorovat':
        qs = qs.filter(stav=NakladPolozka.STAV_IGNOROVAT)
  # vse = all outgoing
    if zdroj in (
        NakladPolozka.ZDROJ_FIO,
        NakladPolozka.ZDROJ_RAIFFEISEN,
        NakladPolozka.ZDROJ_SYMPLIO_POKLADNA,
    ):
        qs = qs.filter(zdroj=zdroj)
    return _no_store_response(serialize_naklad_polozky(qs[:400]))


def _default_analytika_period():
    """Aktuální kalendářní měsíc (1. den → poslední den)."""
    today = date.today()
    start = date(today.year, today.month, 1)
    end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    return start, end


def _parse_analytika_date(value, fallback):
    if not value:
        return fallback
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklady_analytika(request):
    """Příjmy s DPH (WEB_PRODEJE_ALL) vs náklady s DPH (odchozí položky) po kategoriích."""
    from analytics.models import WebProdejeAll
    from analytics.views import _apply_web_prodeje_date_filters

    start_default, end_default = _default_analytika_period()
    start_raw = request.GET.get('start_date')
    end_raw = request.GET.get('end_date')
    start_date = _parse_analytika_date(start_raw, start_default)
    end_date = _parse_analytika_date(end_raw, end_default)
    if start_date is None or end_date is None:
        return _no_store_response(
            {'error': 'Neplatný start_date / end_date (YYYY-MM-DD)'},
            status.HTTP_400_BAD_REQUEST,
        )
    if start_date > end_date:
        return _no_store_response(
            {'error': 'start_date nesmí být po end_date'},
            status.HTTP_400_BAD_REQUEST,
        )

    prodejna_id = request.GET.get('prodejna_id')
    if prodejna_id not in (None, ''):
        try:
            prodejna_id = int(prodejna_id)
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatná prodejna_id'}, status.HTTP_400_BAD_REQUEST)
    else:
        prodejna_id = None

    # Příjmy = obrat s DPH (stejný filtr data jako Celková čísla)
    sales_qs = WebProdejeAll.objects.all()
    sales_qs, sd, ed = _apply_web_prodeje_date_filters(
        sales_qs,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
        period='custom',
    )
    if prodejna_id is not None:
        sales_qs = sales_qs.filter(id_prodejny=prodejna_id)
    prijmy_raw = sales_qs.aggregate(
        total=Coalesce(
            Sum(F('pocet_kusu') * F('cena_ks_vcl_dph')),
            Decimal('0'),
        ),
    )['total']
    prijmy = Decimal(str(prijmy_raw or 0))

    # Náklady = abs(castka) odchozí, ne ignorované
    naklady_qs = (
        NakladPolozka.objects.filter(
            datum__gte=sd or start_date,
            datum__lte=ed or end_date,
            typ_platby=NakladPolozka.TYP_PLATBY_ODCHOZI,
            ignorovat=False,
        )
        .exclude(stav=NakladPolozka.STAV_IGNOROVAT)
        .select_related('kategorie')
    )
    if prodejna_id is not None:
        naklady_qs = naklady_qs.filter(prodejna_id=prodejna_id)

    naklady_raw = naklady_qs.aggregate(
        total=Coalesce(Sum(Abs('castka')), Decimal('0')),
    )['total']
    naklady = Decimal(str(naklady_raw or 0))
    rozdil = prijmy - naklady
    stav = compute_stav_rozdilu(prijmy, naklady)

    grouped = (
        naklady_qs.values('kategorie_id')
        .annotate(
            suma=Coalesce(Sum(Abs('castka')), Decimal('0')),
            pocet=Count('id'),
        )
    )
    kat_ids = [r['kategorie_id'] for r in grouped if r['kategorie_id']]
    kat_map = {
        k.id: k
        for k in NakladKategorie.objects.filter(pk__in=kat_ids).only('id', 'nazev', 'parent_id', 'poradi')
    }
    kategorie_rows = []
    for row in grouped:
        kid = row['kategorie_id']
        if kid is None:
            kategorie_rows.append({
                'id': None,
                'nazev': 'Nezařazené',
                'parent_id': None,
                'suma': float(row['suma'] or 0),
                'pocet': row['pocet'],
            })
        else:
            kat = kat_map.get(kid)
            kategorie_rows.append({
                'id': kid,
                'nazev': kat.nazev if kat else f'#{kid}',
                'parent_id': kat.parent_id if kat else None,
                'suma': float(row['suma'] or 0),
                'pocet': row['pocet'],
            })
    kategorie_rows.sort(
        key=lambda r: (
            1 if r['id'] is None else 0,
            kat_map[r['id']].poradi if r['id'] in kat_map else 9999,
            r['nazev'] or '',
        )
    )

    polozky_qs = naklady_qs.order_by('-datum', '-id')
    kategorie_filter = request.GET.get('kategorie_id')
    if kategorie_filter is not None and kategorie_filter != '':
        if str(kategorie_filter).lower() in ('null', 'none', 'nezarazene'):
            polozky_qs = polozky_qs.filter(kategorie_id__isnull=True)
        else:
            try:
                polozky_qs = polozky_qs.filter(kategorie_id=int(kategorie_filter))
            except (TypeError, ValueError):
                return _no_store_response({'error': 'Neplatná kategorie_id'}, status.HTTP_400_BAD_REQUEST)

    polozky = [
        {
            'id': p.id,
            'datum': p.datum.isoformat(),
            'castka': str(p.castka),
            'popis': p.popis,
            'zprava': p.zprava,
            'zdroj': p.zdroj,
            'stav': p.stav,
            'kategorie_id': p.kategorie_id,
            'kategorie_nazev': p.kategorie.nazev if p.kategorie_id else None,
            'protiucet': p.protiucet,
            'vs': p.vs,
            'prodejna_id': p.prodejna_id,
            'pokladna_key': p.pokladna_key or None,
            'pokladna_label': p.pokladna_label or None,
        }
        for p in polozky_qs[:2000]
    ]

    log_finance_audit(
        request,
        'naklady_analytika',
        f'{start_date}:{end_date} prodejna={prodejna_id or "-"}',
    )
    return _no_store_response({
        'start_date': (sd or start_date).isoformat(),
        'end_date': (ed or end_date).isoformat(),
        'prijmy_s_dph': float(prijmy),
        'naklady_s_dph': float(naklady),
        'rozdil': float(rozdil),
        'stav_rozdilu': stav,
        'kategorie': kategorie_rows,
        'polozky': polozky,
        'zustatky': period_zustatky(sd or start_date, ed or end_date),
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklad_manual_create(request):
    if request.method == 'GET':
        log_finance_audit(request, 'naklad_manual_list')
        qs = (
            NakladPolozka.objects.filter(zdroj=NakladPolozka.ZDROJ_MANUAL)
            .select_related('kategorie', 'doklad')
            .order_by('-datum', '-id')
        )
        return _no_store_response(serialize_naklad_polozky(qs[:200]))

    data = request.data
    try:
        datum = datetime.strptime(data.get('datum', ''), '%Y-%m-%d').date()
    except ValueError:
        return _no_store_response({'error': 'Neplatný datum (YYYY-MM-DD)'}, status.HTTP_400_BAD_REQUEST)

    raw_castka = data.get('castka')
    if raw_castka is None or str(raw_castka).strip() == '':
        return _no_store_response({'error': 'Chybí castka'}, status.HTTP_400_BAD_REQUEST)
    try:
        castka = -abs(Decimal(str(raw_castka).replace(',', '.').replace(' ', '').strip()))
    except InvalidOperation:
        return _no_store_response({'error': 'Neplatná částka'}, status.HTTP_400_BAD_REQUEST)

    kategorie_id = data.get('kategorie_id') or None
    if kategorie_id:
        try:
            kategorie_id = int(kategorie_id)
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatná kategorie'}, status.HTTP_400_BAD_REQUEST)

    prodejna_id = data.get('prodejna_id')
    if prodejna_id not in (None, ''):
        try:
            prodejna_id = int(prodejna_id)
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatná prodejna'}, status.HTTP_400_BAD_REQUEST)
    else:
        prodejna_id = None

    typ_platby = typ_platby_from_castka(castka)
    dph_stav = resolve_dph_stav(kategorie_id, typ_platby)

    polozka = NakladPolozka.objects.create(
        datum=datum,
        rok=datum.year,
        mesic=datum.month,
        castka=castka,
        kategorie_id=kategorie_id,
        prodejna_id=prodejna_id,
        stav=NakladPolozka.STAV_ZARAZENO if kategorie_id else NakladPolozka.STAV_NEZARAZENO,
        zdroj=NakladPolozka.ZDROJ_MANUAL,
        popis=(data.get('popis') or '')[:500],
        poznamka_admin=(data.get('poznamka_admin') or '')[:2000],
        typ_platby=typ_platby,
        dph_stav=dph_stav,
        upravil_user_id=request.user.id,
        upraveno=timezone.now(),
    )
    log_finance_audit(request, 'naklad_manual_create', f'id={polozka.id}')
    payload = serialize_naklad_polozka(polozka)
    if kategorie_id:
        payload['pravidlo_navrh'] = navrh_pravidla_from_polozka(polozka)
    return _no_store_response(payload, status.HTTP_201_CREATED)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def naklad_update(request, polozka_id):
    try:
        polozka = NakladPolozka.objects.get(pk=polozka_id)
    except NakladPolozka.DoesNotExist:
        return _no_store_response({'error': 'Položka nenalezena'}, status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        if polozka.zdroj != NakladPolozka.ZDROJ_MANUAL:
            return _no_store_response(
                {'error': 'Smazat lze jen ruční náklad'},
                status.HTTP_400_BAD_REQUEST,
            )
        polozka.delete()
        log_finance_audit(request, 'naklad_manual_delete', f'id={polozka_id}')
        return _no_store_response({'ok': True})

    data = request.data
    if 'kategorie_id' in data:
        kid = data.get('kategorie_id')
        polozka.kategorie_id = int(kid) if kid not in (None, '') else None
    if 'prodejna_id' in data:
        pid = data.get('prodejna_id')
        polozka.prodejna_id = int(pid) if pid not in (None, '') else None
    if 'stav' in data:
        polozka.stav = data['stav']
    if 'ignorovat' in data:
        polozka.ignorovat = bool(data['ignorovat'])
        if polozka.ignorovat:
            polozka.stav = NakladPolozka.STAV_IGNOROVAT
            if not _truthy(data.get('zachovat_kategorii'), default=True):
                polozka.kategorie_id = None
        elif polozka.kategorie_id:
            polozka.stav = NakladPolozka.STAV_RUCNE
        else:
            polozka.stav = NakladPolozka.STAV_NEZARAZENO
    if 'poznamka_admin' in data:
        polozka.poznamka_admin = (data.get('poznamka_admin') or '')[:2000]
    if 'dph_stav' in data:
        new_dph = data['dph_stav']
        if new_dph in dict(NakladPolozka.DPH_STAV_CHOICES):
            if new_dph == NakladPolozka.DPH_STAV_BEZ and polozka.kategorie_id:
                kat = NakladKategorie.objects.filter(pk=polozka.kategorie_id).first()
                if kat and kat.typ_dph != NakladKategorie.TYP_DPH_BEZ:
                    return _no_store_response(
                        {'error': 'bez_dph lze nastavit jen u kategorií bez DPH (mzdy, odvody…)'},
                        status.HTTP_400_BAD_REQUEST,
                    )
            polozka.dph_stav = new_dph

    if data.get('zaradit'):
        if not polozka.kategorie_id:
            return _no_store_response({'error': 'Pro zařazení vyberte kategorii'}, status.HTTP_400_BAD_REQUEST)
        polozka.stav = NakladPolozka.STAV_RUCNE
        polozka.ignorovat = False
        polozka.dph_stav = resolve_dph_stav(polozka.kategorie_id, polozka.typ_platby)

    kategorie_touched = 'kategorie_id' in data or bool(data.get('zaradit'))
    ignorovat_on = bool(data.get('ignorovat')) if 'ignorovat' in data else False

    polozka.upravil_user_id = request.user.id
    polozka.upraveno = timezone.now()
    polozka.save()

    log_finance_audit(request, 'naklad_update', f'id={polozka.id}')
    payload = serialize_naklad_polozka(polozka)
    if (kategorie_touched and polozka.kategorie_id and not polozka.ignorovat) or ignorovat_on:
        payload['pravidlo_navrh'] = navrh_pravidla_from_polozka(
            polozka, ignorovat=polozka.ignorovat,
        )
    return _no_store_response(payload)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidla_list_create(request):
    if request.method == 'GET':
        log_finance_audit(request, 'pravidla_list')
        qs = FioKategorizacniPravidlo.objects.select_related('kategorie').order_by('-id')
        return _no_store_response([serialize_pravidlo(r) for r in qs[:200]])

    data = request.data
    text_shoda = data.get('text_shoda') or FioKategorizacniPravidlo.TEXT_SHODA_OBSAHUJE
    if text_shoda not in (
        FioKategorizacniPravidlo.TEXT_SHODA_OBSAHUJE,
        FioKategorizacniPravidlo.TEXT_SHODA_PRESNE,
    ):
        text_shoda = FioKategorizacniPravidlo.TEXT_SHODA_OBSAHUJE
    rule = FioKategorizacniPravidlo.objects.create(
        protiucet=(data.get('protiucet') or '')[:64],
        zprava_obsahuje=(data.get('zprava_obsahuje') or '')[:200],
        text_shoda=text_shoda,
        vs=(data.get('vs') or '')[:32],
        kategorie_id=data.get('kategorie_id') or None,
        prodejna_id=data.get('prodejna_id') or None,
        ignorovat=bool(data.get('ignorovat')),
        vytvoril_user_id=request.user.id,
    )
    log_finance_audit(request, 'pravidlo_create', f'id={rule.id}')
    return _no_store_response(serialize_pravidlo(rule), status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidlo_from_polozka(request):
    """Upsert pravidla z položky po potvrzení v UI."""
    data = request.data or {}
    try:
        polozka_id = int(data.get('polozka_id'))
    except (TypeError, ValueError):
        return _no_store_response({'error': 'Chybí polozka_id'}, status.HTTP_400_BAD_REQUEST)
    try:
        polozka = NakladPolozka.objects.get(pk=polozka_id)
    except NakladPolozka.DoesNotExist:
        return _no_store_response({'error': 'Položka nenalezena'}, status.HTTP_404_NOT_FOUND)

    meta = upsert_pravidlo_from_polozka(
        polozka, user_id=request.user.id, overrides=data,
    )
    if not meta.get('pravidlo_id'):
        return _no_store_response(
            {'error': 'Pravidlo nemá protiúčet ani text zprávy'},
            status.HTTP_400_BAD_REQUEST,
        )
    log_finance_audit(request, 'pravidlo_from_polozka', f'id={meta["pravidlo_id"]} polozka={polozka_id}')
    rule = FioKategorizacniPravidlo.objects.select_related('kategorie').get(pk=meta['pravidlo_id'])
    payload = serialize_pravidlo(rule)
    payload.update(meta)
    return _no_store_response(payload)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidlo_detail(request, pravidlo_id):
    try:
        rule = FioKategorizacniPravidlo.objects.select_related('kategorie').get(pk=pravidlo_id)
    except FioKategorizacniPravidlo.DoesNotExist:
        return _no_store_response({'error': 'Pravidlo nenalezeno'}, status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        rule.delete()
        log_finance_audit(request, 'pravidlo_delete', f'id={pravidlo_id}')
        return _no_store_response({'ok': True})

    data = request.data
    updatable = (
        'protiucet', 'zprava_obsahuje', 'vs', 'text_shoda',
        'kategorie_id', 'prodejna_id', 'ignorovat', 'aktivni',
    )
    for field in updatable:
        if field not in data:
            continue
        val = data[field]
        if field in ('protiucet', 'zprava_obsahuje', 'vs'):
            val = (val or '')[:64 if field == 'protiucet' else 200 if field == 'zprava_obsahuje' else 32]
        if field == 'text_shoda' and val not in (
            FioKategorizacniPravidlo.TEXT_SHODA_OBSAHUJE,
            FioKategorizacniPravidlo.TEXT_SHODA_PRESNE,
        ):
            continue
        if field in ('kategorie_id', 'prodejna_id'):
            val = val or None
        setattr(rule, field, val)
    rule.save()
    log_finance_audit(request, 'pravidlo_update', f'id={pravidlo_id}')
    return _no_store_response(serialize_pravidlo(rule))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidlo_preview(request):
    """Náhled shod pravidla – před uložením nebo aplikací."""
    data = request.data
    scope = data.get('scope') or 'nezarazene'
    if scope not in ('nezarazene', 'vse_odchozi'):
        scope = 'nezarazene'
    limit = min(int(data.get('limit') or 50), 100)

    existing = None
    pravidlo_id = data.get('pravidlo_id')
    if pravidlo_id:
        try:
            existing = FioKategorizacniPravidlo.objects.get(pk=pravidlo_id)
        except FioKategorizacniPravidlo.DoesNotExist:
            return _no_store_response({'error': 'Pravidlo nenalezeno'}, status.HTTP_404_NOT_FOUND)

    from .services import preview_pravidlo, rule_from_preview_payload

    rule = rule_from_preview_payload(data, existing)
    result = preview_pravidlo(rule, scope=scope, limit=limit)
    log_finance_audit(request, 'pravidlo_preview', f'scope={scope} total={result["total"]}')
    return _no_store_response(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidlo_apply(request, pravidlo_id):
    """Zpětně zařadí už importované nezařazené platby podle jednoho pravidla."""
    try:
        rule = FioKategorizacniPravidlo.objects.get(pk=pravidlo_id, aktivni=True)
    except FioKategorizacniPravidlo.DoesNotExist:
        return _no_store_response({'error': 'Pravidlo nenalezeno'}, status.HTTP_404_NOT_FOUND)
    if not pravidlo_ma_klic(rule):
        return _no_store_response(
            {'error': 'Pravidlo nemá protiúčet, VS, text zprávy ani rozsah částky'},
            status.HTTP_400_BAD_REQUEST,
        )
    if not rule.ignorovat and not rule.kategorie_id:
        return _no_store_response(
            {'error': 'Pravidlo nemá kategorii ani příznak ignorovat'},
            status.HTTP_400_BAD_REQUEST,
        )
    result = apply_pravidlo_to_nezarazene(rule)
    log_finance_audit(
        request, 'pravidlo_apply',
        f'id={pravidlo_id} updated={result["updated"]} scanned={result["scanned"]}',
    )
    payload = serialize_pravidlo(rule)
    payload.update(result)
    return _no_store_response(payload)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def pravidla_apply_all(request):
    """Zpětně zařadí nezařazené platby všemi vestavěnými i DB pravidly."""
    result = apply_all_pravidla_to_nezarazene()
    log_finance_audit(
        request, 'pravidla_apply_all',
        f'updated={result["updated"]} scanned={result["scanned"]}',
    )
    return _no_store_response(result)


def _parse_invoice_store_param(raw, store_ids):
    """Vrátí (selected, error_response). selected je int nebo 'all'."""
    if raw in (None, '', 'all'):
        if raw == 'all' or store_ids is None:
            return 'all', None
        return None, None
    try:
        selected_id = int(raw)
    except (TypeError, ValueError):
        return None, _no_store_response(
            {'error': 'Neplatná prodejna'},
            status.HTTP_400_BAD_REQUEST,
        )
    if store_ids is not None and selected_id not in store_ids:
        return None, _no_store_response(
            {'error': 'K této prodejně nemáte přístup'},
            status.HTTP_403_FORBIDDEN,
        )
    return selected_id, None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_invoice_view
def naklady_ceka_na_fakturu(request):
    """Výdaje čekající na fakturu.

    Admin vidí vše. Prodejce a brigádník výchozí domácí prodejnu,
    při probíhající směně jinde tu prodejnu. `prodejna_id=all` vrátí
    všechny jejich chybějící faktury.
    """
    log_finance_audit(request, 'naklady_ceka_na_fakturu')
    ctx = invoice_prodejny_context(request.user)
    qs = (
        qs_ceka_na_fakturu()
        .select_related('kategorie', 'doklad')
        .order_by('-datum', '-id')
    )
    store_ids = accessible_store_ids(request.user)
    if store_ids is not None:
        qs = qs.filter(prodejna_id__in=store_ids)
    qs = naklady_qs_for_invoice_user(qs, request.user)

    counts = {
        row['prodejna_id']: row['n']
        for row in qs.values('prodejna_id').annotate(n=Count('id'))
    }
    prodejny = ctx['prodejny']
    if prodejny is not None:
        for row in prodejny:
            row['pocet'] = counts.get(row['id'], 0)
    pocet_vse = sum(counts.values())

    raw = request.GET.get('prodejna_id')
    selected, error = _parse_invoice_store_param(raw, store_ids)
    if error:
        return error
    if selected is None:
        selected = ctx['default_prodejna_id'] if ctx['default_prodejna_id'] else 'all'
    if selected != 'all':
        qs = qs.filter(prodejna_id=selected)

    return _no_store_response({
        'items': serialize_naklad_polozky(qs[:300]),
        'prodejny': prodejny,
        'default_prodejna_id': ctx['default_prodejna_id'],
        'domaci_prodejna_id': ctx['domaci_prodejna_id'],
        'aktualni_smena_prodejna_id': ctx['aktualni_smena_prodejna_id'],
        'prodejna_id': selected,
        'pocet_vse': pocet_vse,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
@finance_invoice_view
def doklad_upload(request):
    """Nahrání faktury k položce, nebo bez platby (osiřelá FA → auto VS později)."""
    upload = request.FILES.get('file')
    if not upload:
        return _no_store_response({'error': 'Chybí soubor (file)'}, status.HTTP_400_BAD_REQUEST)

    raw_polozka = request.data.get('naklad_polozka_id')
    if raw_polozka in (None, '', 'null', 'undefined'):
        # Admin: FA před platbou. Prodejce: jen ke svým výdejům (musí mít polozka_id).
        if not is_finance_admin(request.user):
            return _no_store_response(
                {'error': 'Chybí naklad_polozka_id'},
                status.HTTP_400_BAD_REQUEST,
            )
        try:
            doklad = create_orphan_doklad(upload, user_id=request.user.id)
        except ValueError as exc:
            return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
        log_finance_audit(request, 'doklad_upload_orphan', f'doklad={doklad.id}')
        return _no_store_response({
            'doklad': serialize_doklad(doklad, include_polozka=True),
            'polozka': None,
        }, status.HTTP_201_CREATED)

    try:
        polozka_id = int(raw_polozka)
    except (TypeError, ValueError):
        return _no_store_response({'error': 'Neplatné naklad_polozka_id'}, status.HTTP_400_BAD_REQUEST)

    try:
        polozka = NakladPolozka.objects.get(pk=polozka_id)
    except NakladPolozka.DoesNotExist:
        return _no_store_response({'error': 'Položka nenalezena'}, status.HTTP_404_NOT_FOUND)

    if not user_can_upload_doklad(request.user, polozka):
        return _no_store_response({'error': 'Nemáte oprávnění k této položce'}, status.HTTP_403_FORBIDDEN)

    try:
        doklad = link_doklad_to_polozka(
            polozka,
            upload,
            dodavatel_nazev=request.data.get('dodavatel_nazev', ''),
            cislo_faktury=request.data.get('cislo_faktury', ''),
            castka_bez_dph=request.data.get('castka_bez_dph'),
            dph_castka=request.data.get('dph_castka'),
            dph_sazba=request.data.get('dph_sazba'),
            user_id=request.user.id,
        )
    except ValueError as exc:
        return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)

    from .ucetni_pravidla import uloz_volbu_spotreby
    from .prijata_navrh import dopln_ucetni_navrh
    if request.data.get('spotreba_druh'):
        uloz_volbu_spotreby(doklad, str(request.data.get('spotreba_druh') or ''), potvrdit=False)
        dopln_ucetni_navrh(doklad)
        doklad.save(update_fields=['match_detail', 'upraveno'])
    log_finance_audit(request, 'doklad_upload', f'polozka={polozka.id} doklad={doklad.id}')
    polozka.refresh_from_db()
    return _no_store_response({
        'doklad': serialize_doklad(doklad, include_polozka=True),
        'polozka': serialize_naklad_polozka(polozka),
    }, status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklady_ke_kontrole(request):
    """Fronta faktur ke kontrole před Flexi."""
    log_finance_audit(request, 'doklady_ke_kontrole')
    qs = FinanceDoklad.objects.filter(
        stav__in=(
            FinanceDoklad.STAV_CEKA_NA_OCR,
            FinanceDoklad.STAV_KE_KONTROLE,
            FinanceDoklad.STAV_NOVA,
        ),
    ).exclude(
        druh=FinanceDoklad.DRUH_DOBROPIS,
    ).select_related('naklad_polozka').order_by('-vytvoreno')
    from .prijata_navrh import sestav_navrh

    rows = []
    for doklad in qs[:100]:
        row = serialize_doklad(doklad, include_polozka=True)
        if doklad.druh != FinanceDoklad.DRUH_DOBROPIS:
            row['ucetni_navrh'] = sestav_navrh(doklad)
        rows.append(row)
    return _no_store_response(rows)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_schvalit(request, doklad_id: int):
    try:
        doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    from .ucetni_pravidla import spotreba_ceka_potvrzeni
    polozka = doklad.naklad_polozka
    if spotreba_ceka_potvrzeni(
        polozka.popis if polozka else '',
        doklad.dodavatel_nazev or '',
        (doklad.match_detail or {}).get('spotreba'),
    ):
        return _no_store_response(
            {'error': 'Nejdřív vyberte kategorii spotřeby.'},
            status.HTTP_400_BAD_REQUEST,
        )
    doklad = schvalit_doklad(doklad, request.user.id)
    log_finance_audit(request, 'doklad_schvalit', f'id={doklad_id}')
    return _no_store_response(serialize_doklad(doklad, include_polozka=True))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_odeslat_flexi(request, doklad_id: int):
    try:
        doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    if doklad.stav not in (
        FinanceDoklad.STAV_SCHVALENO,
        FinanceDoklad.STAV_ODESLANO_FLEXI,
    ):
        return _no_store_response(
            {'error': 'Nejdřív schvalte doklad'},
            status.HTTP_400_BAD_REQUEST,
        )
    if doklad.druh == FinanceDoklad.DRUH_DOBROPIS:
        doklad = odeslat_dobropis_do_flexi(doklad, reuse_existing=True)
    else:
        doklad = odeslat_doklad_do_flexi(doklad)
    log_finance_audit(request, 'doklad_odeslat_flexi', f'id={doklad_id}')
    payload = serialize_doklad(doklad, include_polozka=True)
    flexi = payload.get('flexi') or {}
    if not flexi.get('ok'):
        return _no_store_response(
            {**payload, 'error': flexi.get('error') or 'Odeslání do Flexi selhalo'},
            status.HTTP_502_BAD_GATEWAY,
        )
    return _no_store_response(payload)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_zamitnout(request, doklad_id: int):
    try:
        doklad = FinanceDoklad.objects.get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    duvod = (request.data.get('duvod') or '')[:500]
    doklad = zamitnout_doklad(doklad, request.user.id, duvod=duvod)
    log_finance_audit(request, 'doklad_zamitnout', f'id={doklad_id}')
    return _no_store_response(serialize_doklad(doklad, include_polozka=True))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_reprocess_ocr(request, doklad_id: int):
    try:
        doklad = process_doklad_ocr(doklad_id, overwrite_empty=False, refresh_amounts=True)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    log_finance_audit(request, 'doklad_reprocess_ocr', f'id={doklad_id}')
    return _no_store_response(serialize_doklad(doklad, include_polozka=True))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_nahled_strany(request, doklad_id: int):
    """PNG náhled stránky PDF/fotky pro ruční opravu vyčítání."""
    from django.http import HttpResponse
    from pathlib import Path
    from .extract_train import pocet_stran, render_strana_png

    try:
        doklad = FinanceDoklad.objects.get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    if not doklad.soubor:
        return _no_store_response({'error': 'Chybí soubor'}, status.HTTP_400_BAD_REQUEST)
    path = Path(settings.MEDIA_ROOT) / doklad.soubor
    if not path.is_file():
        return _no_store_response({'error': 'Soubor nenalezen'}, status.HTTP_404_NOT_FOUND)
    if request.query_params.get('meta') == '1':
        return _no_store_response({'pages': pocet_stran(path)})
    try:
        page = int(request.query_params.get('page') or 1)
    except ValueError:
        page = 1
    try:
        png = render_strana_png(path, strana=page, dpi=140)
    except Exception as exc:
        return _no_store_response({'error': str(exc)[:300]}, status.HTTP_500_INTERNAL_SERVER_ERROR)
    resp = HttpResponse(png, content_type='image/png')
    resp['Cache-Control'] = 'no-store'
    return resp


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_extract_sablony(request, doklad_id: int):
    from .extract_train import sablony_pro_doklad, serialize_sablona

    try:
        doklad = FinanceDoklad.objects.get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    rows = sablony_pro_doklad(doklad)
    # unikátní pole (nejnovější)
    seen = set()
    out = []
    for row in rows:
        if row.pole in seen:
            continue
        seen.add(row.pole)
        out.append(serialize_sablona(row))
    return _no_store_response(out)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_extract_oprava(request, doklad_id: int):
    """Uloží oblast na FA jako šablonu vyčítání a doplní hodnotu na doklad."""
    from .extract_train import serialize_sablona, uloz_opravu

    try:
        doklad = FinanceDoklad.objects.get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    data = request.data or {}
    try:
        sablona, hodnota = uloz_opravu(
            doklad,
            pole=str(data.get('pole') or ''),
            strana=int(data.get('strana') or 1),
            x=float(data.get('x')),
            y=float(data.get('y')),
            w=float(data.get('w')),
            h=float(data.get('h')),
            hodnota=str(data.get('hodnota') or ''),
            user_id=request.user.id,
        )
    except (TypeError, ValueError) as exc:
        return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        return _no_store_response({'error': str(exc)[:300]}, status.HTTP_500_INTERNAL_SERVER_ERROR)
    doklad.refresh_from_db()
    log_finance_audit(
        request, 'doklad_extract_oprava',
        f'id={doklad_id} pole={sablona.pole} hodnota={hodnota}',
    )
    return _no_store_response({
        'doklad': serialize_doklad(doklad, include_polozka=True),
        'sablona': serialize_sablona(sablona),
        'hodnota': hodnota,
    })


def _doklad_response(doklad: FinanceDoklad, user, *, include_polozka: bool = False):
    payload = serialize_doklad(doklad, include_polozka=include_polozka)
    payload['lze_upravit'] = user_can_edit_doklad(user, doklad)
    return payload


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@finance_invoice_view
def doklad_update(request, doklad_id: int):
    try:
        doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    if request.method == 'DELETE':
        if not user_can_delete_doklad(request.user, doklad):
            return _no_store_response(
                {'error': 'Doklad už je ve Flexi, nebo k němu nemáte oprávnění.'},
                status.HTTP_403_FORBIDDEN,
            )
        try:
            smazat_doklad(doklad)
        except ValueError as exc:
            return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
        log_finance_audit(request, 'doklad_delete', f'id={doklad_id}')
        return _no_store_response(None, status.HTTP_204_NO_CONTENT)
    if not user_can_edit_doklad(request.user, doklad):
        return _no_store_response(
            {'error': 'Doklad už je schválený, nebo k němu nemáte oprávnění.'},
            status.HTTP_403_FORBIDDEN,
        )
    if doklad.druh == FinanceDoklad.DRUH_DOBROPIS:
        try:
            doklad = aktualizuj_dobropis(doklad, request.data)
        except ValueError as exc:
            return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
        log_finance_audit(request, 'dobropis_update', f'id={doklad_id}')
        return _no_store_response(serialize_doklad(doklad))

    data = request.data
    text_fields = ('dodavatel_nazev', 'cislo_faktury', 'dodavatel_ico', 'vs')
    for field in text_fields:
        if field in data:
            maxlen = FinanceDoklad._meta.get_field(field).max_length or 200
            setattr(doklad, field, str(data[field] or '')[:maxlen])

    from decimal import Decimal, InvalidOperation
    for field in ('castka_bez_dph', 'dph_castka', 'castka_celkem'):
        if field in data:
            raw = data[field]
            if raw in (None, ''):
                setattr(doklad, field, None)
            else:
                try:
                    setattr(doklad, field, Decimal(str(raw).replace(',', '.')))
                except InvalidOperation:
                    return _no_store_response({'error': f'Neplatná částka: {field}'}, status.HTTP_400_BAD_REQUEST)

    if 'dph_sazba' in data and data['dph_sazba'] not in (None, ''):
        try:
            doklad.dph_sazba = int(data['dph_sazba'])
        except (TypeError, ValueError):
            return _no_store_response({'error': 'Neplatná sazba DPH'}, status.HTTP_400_BAD_REQUEST)

    from .faktura_match import match_doklad_to_polozka
    from .ucetni_pravidla import uloz_volbu_spotreby
    match = match_doklad_to_polozka(doklad, doklad.naklad_polozka)
    predchozi_spotreba = (doklad.match_detail or {}).get('spotreba')
    doklad.match_stav = match['stav']
    doklad.match_detail = match
    if isinstance(predchozi_spotreba, dict):
        doklad.match_detail['spotreba'] = predchozi_spotreba
    if 'spotreba_druh' in data:
        uloz_volbu_spotreby(
            doklad,
            str(data.get('spotreba_druh') or ''),
            potvrdit=bool(data.get('spotreba_potvrdit')) and is_finance_admin(request.user),
        )
    from .prijata_navrh import dopln_ucetni_navrh
    dopln_ucetni_navrh(doklad)
    doklad.stav = FinanceDoklad.STAV_KE_KONTROLE
    doklad.upraveno = timezone.now()
    doklad.save()

    if not doklad.naklad_polozka_id:
        from .doklady import try_auto_link_doklad
        try_auto_link_doklad(doklad)
        doklad.refresh_from_db()

    from .faktura_process import maybe_auto_schvalit_pokladnu
    doklad = maybe_auto_schvalit_pokladnu(doklad)

    log_finance_audit(request, 'doklad_update', f'id={doklad_id}')
    return _no_store_response(_doklad_response(doklad, request.user, include_polozka=True))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
@finance_invoice_view
def doklad_replace_file(request, doklad_id: int):
    """Výměna souboru u nahrané faktury, dokud ji admin neschválí."""
    try:
        doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    if not user_can_edit_doklad(request.user, doklad):
        return _no_store_response(
            {'error': 'Doklad už je schválený, nebo k němu nemáte oprávnění.'},
            status.HTTP_403_FORBIDDEN,
        )
    upload = request.FILES.get('file')
    if not upload:
        return _no_store_response({'error': 'Chybí soubor (file)'}, status.HTTP_400_BAD_REQUEST)
    try:
        doklad = replace_doklad_file(doklad, upload)
    except ValueError as exc:
        return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
    log_finance_audit(request, 'doklad_replace_file', f'id={doklad_id}')
    return _no_store_response(_doklad_response(doklad, request.user, include_polozka=True))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_invoice_view
def doklady_list(request):
    """Seznam faktur.

    Query `stav`:
    - `k_oprave` (výchozí) – nahrané, ještě editovatelné
    - `ke_kontrole` – fronta pro admina (OCR / schválení)
    - `hotovo` – schválené / ve Flexi
    - `vse` – vše kromě dobropisů
    """
    log_finance_audit(request, 'doklady_list')
    stav_filtr = (request.GET.get('stav') or 'k_oprave').strip().lower()
    admin = is_finance_admin(request.user)

    qs = FinanceDoklad.objects.exclude(
        druh=FinanceDoklad.DRUH_DOBROPIS,
    ).select_related('naklad_polozka')

    if stav_filtr == 'ke_kontrole':
        qs = qs.filter(
            stav__in=(
                FinanceDoklad.STAV_CEKA_NA_OCR,
                FinanceDoklad.STAV_KE_KONTROLE,
                FinanceDoklad.STAV_NOVA,
            ),
        )
    elif stav_filtr == 'hotovo':
        qs = qs.filter(
            stav__in=(
                FinanceDoklad.STAV_SCHVALENO,
                FinanceDoklad.STAV_ODESLANO_FLEXI,
                FinanceDoklad.STAV_SPAROVANA,
            ),
        )
    elif stav_filtr == 'vse':
        pass
    else:
        # k_oprave + neznámé hodnoty → zpětná kompatibilita
        qs = qs.filter(stav__in=DOKLAD_STAV_K_OPRAVE)

    store_ids = accessible_store_ids(request.user)
    if store_ids is not None:
        # Běžný uživatel: jen FA navázané na výdej jeho prodejen (bez orphan).
        qs = qs.filter(naklad_polozka__prodejna_id__in=store_ids)
    if not admin:
        qs = qs.filter(naklad_polozka__zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA)

    include_navrh = admin and stav_filtr in ('ke_kontrole', 'vse')
    if include_navrh:
        from .prijata_navrh import sestav_navrh

    rows = []
    for doklad in qs.order_by('-vytvoreno')[:200]:
        row = _doklad_response(doklad, request.user, include_polozka=True)
        if include_navrh and doklad.stav in (
            FinanceDoklad.STAV_CEKA_NA_OCR,
            FinanceDoklad.STAV_KE_KONTROLE,
            FinanceDoklad.STAV_NOVA,
        ):
            row['ucetni_navrh'] = sestav_navrh(doklad)
        rows.append(row)
    return _no_store_response(rows)


def _dobropis_response(doklad: FinanceDoklad, *, created: bool):
    payload = serialize_doklad(doklad)
    flexi = payload.get('flexi') or {}
    if not flexi.get('ok'):
        return _no_store_response(
            {**payload, 'error': flexi.get('error') or 'Zápis do Flexi selhal'},
            status.HTTP_502_BAD_GATEWAY,
        )
    code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return _no_store_response(payload, code)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
@finance_admin_view
def dobropisy(request):
    """Testovací zápis přijatého dobropisu Partnertele. Jen admin."""
    if request.method == 'GET':
        log_finance_audit(request, 'dobropisy_list')
        qs = FinanceDoklad.objects.filter(
            druh=FinanceDoklad.DRUH_DOBROPIS,
        ).order_by('-vytvoreno')
        return _no_store_response([serialize_doklad(d) for d in qs[:50]])

    files = list(request.FILES.getlist('files'))
    single = request.FILES.get('file')
    manual = request.data.get('castka_celkem') not in (None, '')
    if files or (single and not manual):
        batch = files or [single]
        doklady = []
        chyby = []
        for upload in batch:
            try:
                doklad = ulozit_dobropis_ze_souboru(upload, user_id=request.user.id)
            except ValueError as exc:
                chyby.append({'soubor': getattr(upload, 'name', ''), 'error': str(exc)})
                continue
            log_finance_audit(request, 'dobropis_upload', f'doklad={doklad.id} cislo={doklad.cislo_faktury}')
            doklady.append(serialize_doklad(doklad))
        if not doklady and chyby:
            return _no_store_response(
                {'doklady': [], 'chyby': chyby, 'error': chyby[0]['error']},
                status.HTTP_400_BAD_REQUEST,
            )
        return _no_store_response(
            {'doklady': doklady, 'chyby': chyby},
            status.HTTP_201_CREATED,
        )

    if not single:
        return _no_store_response({'error': 'Chybí soubor dobropisu'}, status.HTTP_400_BAD_REQUEST)
    try:
        doklad = vytvor_dobropis_partnertele(
            uploaded_file=single,
            cislo=request.data.get('cislo_faktury') or '',
            datum=request.data.get('datum_vystaveni') or '',
            castka=request.data.get('castka_celkem'),
            dph=request.data.get('dph_castka'),
            vs=request.data.get('vs') or '',
            popis=request.data.get('popis') or '',
            user_id=request.user.id,
        )
    except ValueError as exc:
        return _no_store_response({'error': str(exc)}, status.HTTP_400_BAD_REQUEST)
    log_finance_audit(request, 'dobropis_create', f'doklad={doklad.id} flexi={doklad.flexi_id}')
    return _dobropis_response(doklad, created=True)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def dobropis_flexi_retry(request, doklad_id: int):
    """Opakuje zápis. Když doklad ve Flexi už je, jen doplní přílohu."""
    try:
        doklad = FinanceDoklad.objects.get(pk=doklad_id, druh=FinanceDoklad.DRUH_DOBROPIS)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Dobropis nenalezen'}, status.HTTP_404_NOT_FOUND)
    doklad = odeslat_dobropis_do_flexi(doklad, reuse_existing=True)
    log_finance_audit(request, 'dobropis_flexi_retry', f'doklad={doklad.id} flexi={doklad.flexi_id}')
    return _dobropis_response(doklad, created=False)


def _ucetni_obdobi(params) -> tuple[int, int] | None:
    from datetime import timedelta

    dnes = date.today()
    predchozi = dnes.replace(day=1) - timedelta(days=1)
    try:
        rok = int(params.get('rok') or predchozi.year)
        mesic = int(params.get('mesic') or predchozi.month)
    except (TypeError, ValueError):
        return None
    if mesic < 1 or mesic > 12 or rok < 2000 or rok > 2100:
        return None
    return rok, mesic


def _vydane_flexi(rok: int, mesic: int) -> int | None:
    from .dph_kontrola import posledni_den
    from .flexi_client import FlexiClient, FlexiError
    from .secrets import is_flexi_sync_enabled

    if not is_flexi_sync_enabled():
        return None
    try:
        client = FlexiClient()
    except FlexiError:
        return None
    start = date(rok, mesic, 1)
    end = posledni_den(rok, mesic)
    expr = f"datVyst >= '{start.isoformat()}' and datVyst <= '{end.isoformat()}'"
    try:
        return client.count_evidence('faktura-vydana', expr)
    except FlexiError:
        return None


def _radky_mesice(rok: int, mesic: int) -> tuple[list, str]:
    from .vykupy import nacti_radky_prodeje

    try:
        return nacti_radky_prodeje(rok, mesic), ''
    except Exception as exc:
        logger_msg = str(exc)[:200]
        return [], logger_msg


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def doklad_zalozit_flexi(request, doklad_id: int):
    """Po potvrzení založí přijatou FA. Neznámý případ zůstane ve frontě."""
    from .prijata_navrh import zalozit_prijatou_ve_flexi

    try:
        doklad = FinanceDoklad.objects.select_related('naklad_polozka').get(pk=doklad_id)
    except FinanceDoklad.DoesNotExist:
        return _no_store_response({'error': 'Doklad nenalezen'}, status.HTTP_404_NOT_FOUND)
    result = zalozit_prijatou_ve_flexi(
        doklad,
        firma_kod=str(request.data.get('firma_kod') or ''),
        popis=str(request.data.get('popis') or ''),
        user_id=request.user.id,
    )
    log_finance_audit(request, 'doklad_zalozit_flexi', f'id={doklad_id} ok={result.get("ok")}')
    doklad.refresh_from_db()
    payload = serialize_doklad(doklad, include_polozka=True)
    payload['flexi'] = result
    if result.get('ucetni_navrh'):
        payload['ucetni_navrh'] = result['ucetni_navrh']
    if result.get('ok'):
        return _no_store_response(payload)
    code = status.HTTP_400_BAD_REQUEST if result.get('fronta') else status.HTTP_502_BAD_GATEWAY
    return _no_store_response(
        {**payload, 'error': result.get('error') or 'Zápis do Flexi selhal'},
        code,
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_upominka(request):
    from .prijata_navrh import stav_upominky

    log_finance_audit(request, 'ucetni_upominka')
    return _no_store_response(stav_upominky(request.query_params.get('vs') or ''))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_prekontace_seznam(request):
    """Návrhy předkontace u neúplných pohybů. Nic nezapisuje."""
    from .banka_prekontace import seznam_navrhu, shadow_report

    rok = request.query_params.get('rok')
    mesic = request.query_params.get('mesic')
    try:
        rok_i = int(rok) if rok not in (None, '') else None
        mesic_i = int(mesic) if mesic not in (None, '') else None
        limit = int(request.query_params.get('limit') or 40)
    except (TypeError, ValueError):
        return _no_store_response({'error': 'Neplatný filtr'}, status.HTTP_400_BAD_REQUEST)
    if str(request.query_params.get('shadow') or '').lower() in ('1', 'true', 'yes'):
        report = shadow_report(rok=rok_i, mesic=mesic_i, limit=limit)
        log_finance_audit(request, 'ucetni_prekontace_shadow', f'n={report.get("pocet")}')
        return _no_store_response(report)
    rows = seznam_navrhu(rok=rok_i, mesic=mesic_i, limit=limit)
    log_finance_audit(request, 'ucetni_prekontace_seznam', f'n={len(rows)}')
    return _no_store_response({'items': rows, 'pocet': len(rows)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_prekontace_nahled(request, polozka_id: int):
    """Jeden reálný případ: návrh + čtení Flexi. Bez zápisu."""
    from .banka_prekontace import dry_run_jeden

    no_flexi = str(request.query_params.get('no_flexi') or '').lower() in ('1', 'true', 'yes')
    result = dry_run_jeden(polozka_id, lookup_flexi=not no_flexi)
    log_finance_audit(request, 'ucetni_prekontace_nahled', f'id={polozka_id}')
    if not result.get('ok') and result.get('error'):
        return _no_store_response(result, status.HTTP_404_NOT_FOUND)
    return _no_store_response(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_prekontace_apply(request, polozka_id: int):
    """
    Zápis protiúčtu na jeden existující Flexi pohyb po ruční kontrole.
    Tělo: { "confirm": true, "flexi_id": "…" } — flexi_id povinné při vícenásobné shodě.
    """
    from .banka_prekontace import apply_jeden

    if not request.data.get('confirm'):
        return _no_store_response(
            {'error': 'Potvrď zápis polem confirm=true po kontrole náhledu.'},
            status.HTTP_400_BAD_REQUEST,
        )
    result = apply_jeden(
        polozka_id,
        flexi_id=str(request.data.get('flexi_id') or ''),
        user_id=request.user.id,
    )
    log_finance_audit(
        request,
        'ucetni_prekontace_apply',
        f'id={polozka_id} ok={result.get("ok")} zapsano={result.get("zapsano")}',
    )
    if result.get('zapsano'):
        return _no_store_response(result)
    return _no_store_response(
        {**result, 'error': result.get('error') or 'Nezapsáno'},
        status.HTTP_400_BAD_REQUEST,
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_vykupy(request):
    from .vykupy import priprav_vykupy

    obdobi = _ucetni_obdobi(request.query_params)
    if not obdobi:
        return _no_store_response({'error': 'Neplatné období'}, status.HTTP_400_BAD_REQUEST)
    rok, mesic = obdobi
    raw, chyba = _radky_mesice(rok, mesic)
    data = priprav_vykupy(raw)
    data['obdobi'] = f'{rok:04d}-{mesic:02d}'
    data['radky_nula'] = data['radky_nula'][:100]
    data['bazary'] = data['bazary'][:50]
    if chyba:
        data['prodej_chyba'] = chyba
    log_finance_audit(request, 'ucetni_vykupy', data['obdobi'])
    return _no_store_response(data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_vykupy_tabulka(request):
    from .vykupy import zapsat_vykupy

    obdobi = _ucetni_obdobi(request.data)
    if not obdobi:
        return _no_store_response({'error': 'Neplatné období'}, status.HTTP_400_BAD_REQUEST)
    rok, mesic = obdobi
    raw, chyba = _radky_mesice(rok, mesic)
    if chyba:
        return _no_store_response({'error': chyba}, status.HTTP_502_BAD_GATEWAY)
    data = zapsat_vykupy(raw)
    data['obdobi'] = f'{rok:04d}-{mesic:02d}'
    data['radky_nula'] = data['radky_nula'][:20]
    data['bazary'] = data['bazary'][:20]
    log_finance_audit(request, 'ucetni_vykupy_tabulka', data['obdobi'])
    zapis = data.get('zapis') or {}
    if zapis.get('ok') or zapis.get('skipped'):
        return _no_store_response(data)
    return _no_store_response(
        {**data, 'error': zapis.get('error') or 'Zápis tabulky selhal'},
        status.HTTP_502_BAD_GATEWAY,
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@finance_admin_view
def ucetni_dph(request):
    from .dph_kontrola import kontrola_pred_dph, posledni_den

    obdobi = _ucetni_obdobi(request.query_params)
    if not obdobi:
        return _no_store_response({'error': 'Neplatné období'}, status.HTTP_400_BAD_REQUEST)
    rok, mesic = obdobi
    start = date(rok, mesic, 1)
    end = posledni_den(rok, mesic)
    raw, chyba = _radky_mesice(rok, mesic)
    otevrene = FinanceDoklad.objects.filter(
        druh=FinanceDoklad.DRUH_FAKTURA,
        datum_vystaveni__gte=start,
        datum_vystaveni__lte=end,
    ).exclude(stav__in=(
        FinanceDoklad.STAV_ZAMITNUTO,
        FinanceDoklad.STAV_ODESLANO_FLEXI,
    )).count()
    pokladna = NakladPolozka.objects.filter(
        zdroj=NakladPolozka.ZDROJ_SYMPLIO_POKLADNA,
        datum__gte=start,
        datum__lte=end,
        ignorovat=False,
    ).count()
    doklady = {str(row.get('doklad') or '').strip() for row in raw if str(row.get('doklad') or '').strip()}
    report = kontrola_pred_dph(
        rok=rok,
        mesic=mesic,
        radky=raw,
        prijate_otevrene=otevrene,
        pokladna_pohybu=pokladna,
        vydane_flexi=_vydane_flexi(rok, mesic),
        prodejnich_dokladu=len(doklady),
        priznani=request.query_params.get('priznani'),
        vynosy=request.query_params.get('vynosy'),
        cisty_zisk=request.query_params.get('cisty_zisk'),
        allegro=request.query_params.get('allegro') or '',
    )
    if chyba:
        report['prodej_chyba'] = chyba
    log_finance_audit(request, 'ucetni_dph', report['obdobi'])
    return _no_store_response(report)
