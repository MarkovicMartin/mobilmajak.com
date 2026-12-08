"""Payroll a docházka – admin API."""
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from users.models import WebUser

from .models import MzdovaOdmenaMesic, MzdovaPenalizaceMesic, MzdovyStit, Smena, SmenaDochazka
from .payroll_service import build_payroll_preview
from .attendance_service import (
    _board_store_bucket,
    attendance_state_from_history,
    ensure_auto_close_open_shifts,
    build_absent_stores_report,
    build_today_work_board,
    format_local_hm,
    format_local_iso,
    shift_window,
    work_hours_from_history,
)
from .camera_integration import camera_module_status
from .camera_motion import build_pilot_motion_report


def _month_sales_queryset(rok, mesic_cislo):
    from analytics.models import WebProdejeAll
    from analytics.views import _salesperson_month_filter

    mesic_date = date(rok, mesic_cislo, 1)
    return WebProdejeAll.objects.filter(_salesperson_month_filter(mesic_date))


def _require_admin(request):
    if getattr(request.user, 'role', None) != 'ADMIN':
        return Response({'error': 'Nemáte oprávnění'}, status=status.HTTP_403_FORBIDDEN)
    return None


def _require_admin_or_vedouci(request):
    if getattr(request.user, 'role', None) not in ('ADMIN', 'VEDOUCI'):
        return Response({'error': 'Nemáte oprávnění'}, status=status.HTTP_403_FORBIDDEN)
    return None


def _parse_mesic(mesic):
    try:
        rok, mesic_cislo = map(int, mesic.split('-'))
        return rok, mesic_cislo, date(rok, mesic_cislo, 1)
    except (ValueError, AttributeError):
        return None


def _attendance_state(history):
    return attendance_state_from_history(history)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_preview(request):
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    if not _parse_mesic(mesic):
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    prodejna = request.GET.get('prodejna')
    base_only = request.GET.get('base_only') in ('1', 'true', 'True')
    data = build_payroll_preview(mesic, prodejna_id=prodejna, base_only=base_only)
    return Response(data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_manual_revision(request):
    """Lehká kontrola změn manuálních úprav (odměny, penalizace)."""
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    _, _, mesic_date = parsed
    from .payroll_manual import manual_payroll_revision

    return Response({
        'mesic': mesic,
        'manual_revision': manual_payroll_revision(mesic_date),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_merge_manual(request):
    """Aplikuje aktuální manuální úpravy na řádky z cache (bez přepočtu provizí)."""
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.data.get('mesic')
    rows = request.data.get('rows')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    if not _parse_mesic(mesic):
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(rows, list):
        return Response({'error': 'Chybí řádky výplaty'}, status=status.HTTP_400_BAD_REQUEST)
    from .payroll_manual import merge_manual_into_rows

    merged, manual_revision = merge_manual_into_rows(rows, mesic)
    celkem_bodu = int(round(sum(r.get('celkem_body', 0) for r in merged)))
    return Response({
        'mesic': mesic,
        'manual_revision': manual_revision,
        'celkem_bodu': celkem_bodu,
        'rows': merged,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_discounted_services(request):
    """Služby se slevou ≥ 20 % – bez příplatku v odměňování (ADMIN)."""
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    rok, mesic_cislo, _mesic_date = parsed
    from analytics.service_commission import (
        discounted_services_summary,
        list_discounted_service_sales,
    )

    qs = _month_sales_queryset(rok, mesic_cislo)
    prodejna = request.GET.get('prodejna')
    if prodejna:
        qs = qs.filter(stredisko=prodejna)

    rows_only = request.GET.get('rows_only') in ('1', 'true', 'True')
    if rows_only:
        from analytics.service_commission import all_discounted_services_q

        seller_ids = (
            qs.filter(all_discounted_services_q(), id_prodejce__isnull=False)
            .values_list('id_prodejce', flat=True)
            .distinct()
        )
        users_map = {
            u.id: f'{u.jmeno} {u.prijmeni}'.strip()
            for u in WebUser.objects.filter(id__in=seller_ids)
        }
        rows = list_discounted_service_sales(qs, users_map=users_map)
        excluded_total = sum(int(r.get('vyloucene_body') or 0) for r in rows)
        return Response({
            'mesic': mesic,
            'count': len(rows),
            'vyloucene_body_celkem': excluded_total,
            'rows': rows,
        })

    summary = discounted_services_summary(qs)
    return Response({
        'mesic': mesic,
        'count': summary['count'],
        'vyloucene_body_celkem': summary['vyloucene_body_celkem'],
        'rows': [],
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_dobropisy(request):
    """Dobropisy (vratky) po zaměstnancích – přehled položek za měsíc (ADMIN)."""
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    rok, mesic_cislo, _mesic_date = parsed
    from analytics.dobropisy import (
        dobropis_polozka_q,
        dobropisy_summary_by_prodejce,
        dobropisy_totals,
        list_dobropisy,
        pairing_totals_from_rows,
    )
    import calendar

    qs = _month_sales_queryset(rok, mesic_cislo)
    prodejna = request.GET.get('prodejna')
    if prodejna:
        qs = qs.filter(stredisko=prodejna)
    user_id = request.GET.get('user_id')
    if user_id:
        try:
            qs = qs.filter(id_prodejce=int(user_id))
        except (TypeError, ValueError):
            return Response({'error': 'Neplatné user_id'}, status=status.HTTP_400_BAD_REQUEST)

    rows_only = request.GET.get('rows_only') in ('1', 'true', 'True')
    seller_ids = (
        qs.filter(dobropis_polozka_q(), id_prodejce__isnull=False)
        .values_list('id_prodejce', flat=True)
        .distinct()
    )
    users_map = {
        u.id: f'{u.jmeno} {u.prijmeni}'.strip()
        for u in WebUser.objects.filter(id__in=seller_ids)
    }
    last_day = calendar.monthrange(rok, mesic_cislo)[1]
    month_end = date(rok, mesic_cislo, last_day)
    if rows_only:
        rows = list_dobropisy(qs, users_map=users_map, month_end=month_end)
        return Response({
            'mesic': mesic,
            'rows': rows,
            'pairing_totals': pairing_totals_from_rows(rows),
        })

    totals = dobropisy_totals(qs)
    summary = dobropisy_summary_by_prodejce(qs, users_map=users_map)
    return Response({
        'mesic': mesic,
        'totals': totals,
        'summary': summary,
        'rows': [],
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_vydejky(request):
    """Skladové výdejky (ruční / spotřeba / reklamace) – přehled za měsíc (ADMIN)."""
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    rok, mesic_cislo, _mesic_date = parsed
    from analytics.vydejky import (
        duvod_totals_from_rows,
        list_vydejky,
        vydejky_queryset_for_month,
        vydejky_summary_by_spravce,
        vydejky_totals,
    )

    qs = vydejky_queryset_for_month(rok, mesic_cislo)
    duvod_kategorie = request.GET.get('duvod')
    sklad_typ = request.GET.get('sklad_typ')
    spravce = request.GET.get('spravce')
    subtype_raw = request.GET.get('subtype')
    if spravce:
        qs = qs.filter(spravce=spravce)
    if subtype_raw:
        try:
            qs = qs.filter(symplio_subtype=int(subtype_raw))
        except (TypeError, ValueError):
            pass

    rows_only = request.GET.get('rows_only') in ('1', 'true', 'True')
    if rows_only:
        rows = list_vydejky(qs, duvod_kategorie=duvod_kategorie or None, sklad_typ=sklad_typ or None)
        return Response({
            'mesic': mesic,
            'rows': rows,
            'duvod_totals': duvod_totals_from_rows(rows),
        })

    totals = vydejky_totals(qs)
    summary = vydejky_summary_by_spravce(qs)
    return Response({
        'mesic': mesic,
        'totals': totals,
        'summary': summary,
        'rows': [],
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_odmena(request):
    denied = _require_admin(request)
    if denied:
        return denied
    user_id = request.data.get('user_id')
    mesic = request.data.get('mesic')
    if not user_id or not mesic:
        return Response({'error': 'Chybí user_id nebo mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    _, _, mesic_date = parsed
    try:
        castka = float(request.data.get('castka') or 0)
    except (TypeError, ValueError):
        return Response({'error': 'Neplatná castka'}, status=status.HTTP_400_BAD_REQUEST)
    if castka <= 0:
        return Response({'error': 'Castka musí být větší než 0'}, status=status.HTTP_400_BAD_REQUEST)
    poznamka = (request.data.get('poznamka') or '').strip()
    user = WebUser.objects.filter(id=user_id).first()
    if not user:
        return Response({'error': 'Uživatel nenalezen'}, status=status.HTTP_404_NOT_FOUND)
    row = MzdovaOdmenaMesic.objects.create(
        user=user,
        mesic=mesic_date,
        castka=castka,
        poznamka=poznamka,
        vytvoril=request.user,
    )
    return Response({
        'user_id': user.id,
        'mesic': mesic,
        'odmena': {
            'id': row.id,
            'castka': float(row.castka),
            'poznamka': row.poznamka or '',
            'vytvoril_jmeno': (
                f'{request.user.jmeno} {request.user.prijmeni}'.strip()
                if request.user else None
            ),
        },
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_penalizace(request):
    """Přidá jednu nebo více srážek z provize (procenta nebo fixní body)."""
    denied = _require_admin(request)
    if denied:
        return denied
    user_id = request.data.get('user_id')
    mesic = request.data.get('mesic')
    if not user_id or not mesic:
        return Response({'error': 'Chybí user_id nebo mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    _, _, mesic_date = parsed
    user = WebUser.objects.filter(id=user_id).first()
    if not user:
        return Response({'error': 'Uživatel nenalezen'}, status=status.HTTP_404_NOT_FOUND)

    raw_polozky = request.data.get('polozky')
    if raw_polozky is None:
        duvod = (request.data.get('duvod') or '').strip()
        if not duvod:
            return Response({'error': 'Chybí důvod srážky'}, status=status.HTTP_400_BAD_REQUEST)
        raw_polozky = [{
            'duvod': duvod,
            'typ': request.data.get('typ') or MzdovaPenalizaceMesic.TYP_PROCENTA,
            'hodnota': request.data.get('hodnota', 10),
        }]
    if not isinstance(raw_polozky, list) or not raw_polozky:
        return Response({'error': 'Chybí položky penalizace'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        created = _uloz_penalizace(user, mesic_date, raw_polozky, request.user)
    except ValueError as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    return Response({
        'user_id': user.id,
        'mesic': mesic,
        'count': len(created),
        'penalizace': [
            {
                'id': row.id,
                'duvod': row.duvod,
                'typ': row.typ,
                'hodnota': float(row.hodnota),
                'zruseno_stitem': bool(getattr(row, 'zruseno_stitem', False)),
                'vytvoreno': row.vytvoreno.isoformat() if row.vytvoreno else None,
                'vytvoril_jmeno': (
                    f'{row.vytvoril.jmeno} {row.vytvoril.prijmeni}'.strip()
                    if row.vytvoril_id else None
                ),
            }
            for row in created
        ],
    }, status=status.HTTP_201_CREATED)


def _je_srazka_deset_procent(typ, hodnota):
    return typ == MzdovaPenalizaceMesic.TYP_PROCENTA and hodnota == Decimal('10')


def _uloz_penalizace(user, mesic_date, raw_polozky, vytvoril):
    created = []
    with transaction.atomic():
        stit = (
            MzdovyStit.objects.select_for_update()
            .filter(user=user, penalizace__isnull=True)
            .order_by('vytvoreno', 'id')
            .first()
        )
        for item in raw_polozky:
            if not isinstance(item, dict):
                raise ValueError('Neplatný formát položky')
            duvod = (item.get('duvod') or '').strip()
            if not duvod:
                raise ValueError('Každá penalizace musí mít důvod')
            typ = (item.get('typ') or MzdovaPenalizaceMesic.TYP_PROCENTA).strip()
            if typ not in (MzdovaPenalizaceMesic.TYP_PROCENTA, MzdovaPenalizaceMesic.TYP_FIXNI):
                raise ValueError('Neplatný typ srážky')
            try:
                hodnota = Decimal(str(item.get('hodnota', 10)))
            except Exception as exc:
                raise ValueError('Neplatná hodnota srážky') from exc
            if hodnota <= 0:
                raise ValueError('Hodnota srážky musí být větší než 0')
            if typ == MzdovaPenalizaceMesic.TYP_PROCENTA and hodnota > 100:
                raise ValueError('Procenta max. 100')
            row = MzdovaPenalizaceMesic.objects.create(
                user=user,
                mesic=mesic_date,
                duvod=duvod,
                typ=typ,
                hodnota=hodnota,
                vytvoril=vytvoril,
            )
            if stit is not None and _je_srazka_deset_procent(typ, hodnota):
                stit.penalizace = row
                stit.save(update_fields=['penalizace'])
                row.zruseno_stitem = True
                stit = None
            created.append(row)
    return created


def _stit_payload(user):
    from .payroll_manual import pick_stit, serialize_stit

    stity = list(
        MzdovyStit.objects.filter(user=user).select_related('penalizace').order_by('vytvoreno', 'id')
    )
    return serialize_stit(pick_stit(stity))


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def payroll_stit(request):
    """GET: vlastní štít (admin může ?user_id=). POST: admin přidá jeden volný štít."""
    if request.method == 'GET':
        user = request.user
        user_id = request.GET.get('user_id')
        if user_id:
            denied = _require_admin(request)
            if denied:
                return denied
            user = WebUser.objects.filter(id=user_id).first()
            if not user:
                return Response({'error': 'Uživatel nenalezen'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'user_id': user.id, 'stit': _stit_payload(user)})

    denied = _require_admin(request)
    if denied:
        return denied
    user_id = request.data.get('user_id')
    if not user_id:
        return Response({'error': 'Chybí user_id'}, status=status.HTTP_400_BAD_REQUEST)
    user = WebUser.objects.filter(id=user_id).first()
    if not user:
        return Response({'error': 'Uživatel nenalezen'}, status=status.HTTP_404_NOT_FOUND)
    with transaction.atomic():
        if MzdovyStit.objects.select_for_update().filter(user=user, penalizace__isnull=True).exists():
            return Response({'error': 'Uživatel už má volný štít'}, status=status.HTTP_400_BAD_REQUEST)
        row = MzdovyStit.objects.create(user=user, vytvoril=request.user)
    return Response({
        'user_id': user.id,
        'stit': _stit_payload(user),
        'id': row.id,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_log(request):
    denied = _require_admin(request)
    if denied:
        return denied
    mesic = request.GET.get('mesic')
    if not mesic:
        return Response({'error': 'Chybí parametr mesic'}, status=status.HTTP_400_BAD_REQUEST)
    parsed = _parse_mesic(mesic)
    if not parsed:
        return Response({'error': 'Neplatný formát měsíce'}, status=status.HTTP_400_BAD_REQUEST)
    rok, mesic_cislo, _ = parsed
    today = date.today()
    tolerance_min = 30

    smeny = Smena.objects.filter(
        datum__year=rok,
        datum__month=mesic_cislo,
        typ_smeny='prace',
        aktivni=True,
    ).select_related('user', 'prodejna').prefetch_related('dochazka')

    entries = []
    for smena in smeny.order_by('-datum', 'user__prijmeni'):
        history = list(smena.dochazka.all())
        stav, prichod, odchod = _attendance_state(history)
        plan_od, plan_do = shift_window(smena)

        problem = False
        problem_duvod = ''
        if stav == 'otevreno':
            if smena.datum < today:
                problem = True
                problem_duvod = 'zapomenuty_odchod'
            elif timezone.now() > plan_do + timedelta(minutes=tolerance_min):
                problem = True
                problem_duvod = 'po_konci_smeny_bez_odchodu'
        elif stav == 'bez_zaznamu' and smena.datum < today:
            problem = True
            problem_duvod = 'zadna_dochazka'

        if prichod:
            konec_od = format_local_hm(prichod.cas)
        else:
            konec_od = plan_od.strftime('%H:%M')
        if odchod:
            konec_do = format_local_hm(odchod.cas)
        else:
            konec_do = 'otevřeno' if stav == 'otevreno' else plan_do.strftime('%H:%M')

        entries.append({
            'smena_id': smena.id,
            'user_id': smena.user_id,
            'jmeno': f'{smena.user.jmeno} {smena.user.prijmeni}'.strip(),
            'datum': smena.datum.isoformat(),
            'prodejna': _board_store_bucket(smena)['prodejna_nazev'],
            'plan_od': smena.cas_od.strftime('%H:%M'),
            'plan_do': smena.cas_do.strftime('%H:%M'),
            'cas_rozsah_od': konec_od,
            'cas_rozsah_do': konec_do,
            'stav': stav,
            'problem': problem,
            'problem_duvod': problem_duvod,
            'hodiny_z_dochozky': work_hours_from_history(history, now=timezone.now()),
            'akce': [
                {
                    'typ_akce': d.typ_akce,
                    'cas': format_local_iso(d.cas),
                }
                for d in sorted(history, key=lambda x: x.cas)
            ],
        })

    return Response({
        'mesic': mesic,
        'entries': entries,
        'problemy_count': sum(1 for e in entries if e['problem']),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_open(request):
    denied = _require_admin(request)
    if denied:
        return denied
    today = date.today()
    smeny = Smena.objects.filter(
        datum__lte=today,
        typ_smeny='prace',
        aktivni=True,
    ).select_related('user', 'prodejna').prefetch_related('dochazka')

    open_list = []
    for smena in smeny:
        history = list(smena.dochazka.all())
        stav, prichod, odchod = _attendance_state(history)
        if stav != 'otevreno':
            continue
        open_list.append({
            'smena_id': smena.id,
            'user_id': smena.user_id,
            'jmeno': f'{smena.user.jmeno} {smena.user.prijmeni}'.strip(),
            'datum': smena.datum.isoformat(),
            'prodejna': _board_store_bucket(smena)['prodejna_nazev'],
            'prichod': format_local_hm(prichod.cas) if prichod else None,
            'plan_do': smena.cas_do.strftime('%H:%M'),
        })
    return Response({'open': open_list})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_my_status(request):
    """Stav docházky pro přihlášeného – upozornění na zapomenutý odchod."""
    user = request.user
    ensure_auto_close_open_shifts(user=user, max_days_back=2)
    today = date.today()
    yesterday = today - timedelta(days=1)

    warnings = []
    for day in (yesterday, today):
        smeny = Smena.objects.filter(
            user=user,
            datum=day,
            typ_smeny='prace',
            aktivni=True,
        ).prefetch_related('dochazka')
        for smena in smeny:
            history = list(smena.dochazka.all())
            stav, prichod, _odchod = _attendance_state(history)
            if stav != 'otevreno':
                continue
            _plan_od, plan_do = shift_window(smena)
            if day < today or timezone.now() > plan_do:
                warnings.append({
                    'typ': 'zapomenuty_odchod',
                    'datum': smena.datum.isoformat(),
                    'smena_id': smena.id,
                    'zprava': f'Chybí odchod ze směny {smena.datum.strftime("%d.%m.%Y")}',
                })

    return Response({'warnings': warnings})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_absent_stores(request):
    """
    Admin/vedoucí: prodejny kde právě běží směna, ale zaměstnanec nezaklikl příchod.
    """
    denied = _require_admin_or_vedouci(request)
    if denied:
        return denied
    report = build_absent_stores_report()
    report['camera'] = camera_module_status()
    report['pilot_stores'] = build_pilot_motion_report()
    return Response(report)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_today_board(request):
    """Admin/vedoucí: dnešní směny po prodejnách se stavy příchodů."""
    denied = _require_admin_or_vedouci(request)
    if denied:
        return denied
    return Response(build_today_work_board())


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_flexi_sync(request):
    """Manuální zápis výplaty do ABRA Flexi pro vybrané user_ids.

    Body: { mesic: YYYY-MM, user_ids: [int], apply?: true, hours_only?: true }.
    Default hours_only=True (jen vstupy; PPP/příplatky počítá ABRA).
    Automatika FLEXI_PAYROLL_AUTO_SYNC je OFF — tento endpoint je jediná cesta z UI.
    """
    denied = _require_admin(request)
    if denied:
        return denied

    from .flexi_payroll_sync import (
        FLEXI_PAYROLL_AUTO_SYNC,
        FlexiPayrollSyncError,
        sync_user_month,
    )

    body = request.data if isinstance(request.data, dict) else {}
    mesic = (body.get('mesic') or '').strip()
    if not mesic or not _parse_mesic(mesic):
        return Response({'error': 'Neplatný mesic (YYYY-MM)'}, status=status.HTTP_400_BAD_REQUEST)

    raw_ids = body.get('user_ids') or []
    if not isinstance(raw_ids, list) or not raw_ids:
        return Response({'error': 'Chybí user_ids'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        user_ids = [int(x) for x in raw_ids]
    except (TypeError, ValueError):
        return Response({'error': 'user_ids musí být čísla'}, status=status.HTTP_400_BAD_REQUEST)

    apply = body.get('apply', True)
    if isinstance(apply, str):
        apply = apply.lower() in ('1', 'true', 'yes')
    hours_only = body.get('hours_only', True)
    if isinstance(hours_only, str):
        hours_only = hours_only.lower() in ('1', 'true', 'yes')

    results = []
    errors = []
    for uid in user_ids:
        try:
            result = sync_user_month(
                mesic=mesic,
                user_ref=str(uid),
                apply=bool(apply),
                hours_only=bool(hours_only),
            )
            plan = result.get('plan')
            totals = result.get('mzda_totals') or {}
            results.append({
                'user_id': uid,
                'jmeno': getattr(plan, 'jmeno', None) or (result.get('osoba') or {}).get('nazev'),
                'applied': bool(result.get('applied')),
                'hours_only': bool(result.get('hours_only')),
                'assertions': list(getattr(plan, 'assertions', None) or []),
                'dobirka': totals.get('dobirka'),
                'hrubaMzda': totals.get('hrubaMzda'),
                'cistaMzda': totals.get('cistaMzda'),
            })
        except FlexiPayrollSyncError as exc:
            errors.append({'user_id': uid, 'error': str(exc)})
        except Exception as exc:
            errors.append({'user_id': uid, 'error': str(exc)})

    return Response({
        'mesic': mesic,
        'apply': bool(apply),
        'hours_only': bool(hours_only),
        'auto_sync_enabled': bool(FLEXI_PAYROLL_AUTO_SYNC),
        'ok': results,
        'errors': errors,
    })
