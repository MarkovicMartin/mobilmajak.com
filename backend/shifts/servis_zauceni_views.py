"""API kapacit a blokací zaučování servisu (Globus / Zlín)."""

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from shifts.servis_zauceni import (
    ServisZauceniChyba,
    can_manage_kapacitu,
    parse_datum,
    seznam_kapacit,
    seznam_volnych,
    zablokovat,
    zaloz_kapacitu,
    zaloz_kapacity,
    zrus_kapacitu,
    zrusit_blokaci,
)
from shifts.vyjezd import first_day


def _parse_mesic(raw):
    try:
        rok, mesic = map(int, (raw or '').split('-'))
        if not 1 <= mesic <= 12:
            raise ValueError
        return first_day(rok, mesic)
    except (TypeError, ValueError):
        return None


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def kapacity(request):
    if request.method == 'GET':
        if not can_manage_kapacitu(request.user):
            return Response(
                {'error': 'Kapacity spravuje admin nebo vedoucí Globus / Zlín.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        mesic = _parse_mesic(request.GET.get('mesic'))
        od = None
        if not mesic and request.GET.get('od'):
            try:
                od = parse_datum(request.GET.get('od'))
            except ServisZauceniChyba as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = seznam_kapacit(
                mesic=mesic,
                od=od,
                prodejna_id=request.GET.get('prodejna_id'),
                user=request.user,
            )
        except ServisZauceniChyba as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        payload['muze_spravovat'] = True
        return Response(payload)

    if not can_manage_kapacitu(request.user):
        return Response(
            {'error': 'Kapacitu zakládá admin nebo vedoucí Globus / Zlín.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    try:
        kapacita = int(request.data.get('kapacita') or 1)
    except (TypeError, ValueError):
        return Response({'error': 'Neplatná kapacita.'}, status=status.HTTP_400_BAD_REQUEST)

    prodejna_id = request.data.get('prodejna_id')
    zaucovatel_id = request.data.get('zaucovatel_id')
    raw_dates = request.data.get('datumy')
    if raw_dates is not None:
        if not isinstance(raw_dates, (list, tuple)) or not raw_dates:
            return Response({'error': 'Vyber aspoň jeden den.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            dates = [parse_datum(item) for item in raw_dates]
            result = zaloz_kapacity(
                request.user,
                dates,
                kapacita=kapacita,
                prodejna_id=prodejna_id,
                zaucovatel_id=zaucovatel_id,
            )
        except ServisZauceniChyba as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        ref = dates[0]
        payload = seznam_kapacit(
            mesic=first_day(ref.year, ref.month),
            prodejna_id=result.get('prodejna_id') or prodejna_id,
            user=request.user,
        )
        payload['muze_spravovat'] = True
        payload.update(result)
        return Response(payload, status=status.HTTP_201_CREATED)

    try:
        datum = parse_datum(request.data.get('datum'))
        row = zaloz_kapacitu(
            request.user,
            datum,
            kapacita=kapacita,
            prodejna_id=prodejna_id,
            zaucovatel_id=zaucovatel_id,
        )
    except ServisZauceniChyba as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    payload = seznam_kapacit(
        mesic=first_day(row.datum.year, row.datum.month),
        prodejna_id=row.prodejna_id,
        user=request.user,
    )
    payload['muze_spravovat'] = True
    payload['vytvoreno_id'] = row.id
    payload['vytvoreno'] = 1
    return Response(payload, status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def kapacita_detail(request, kapacita_id):
    try:
        zrus_kapacitu(request.user, kapacita_id)
    except ServisZauceniChyba as exc:
        code = status.HTTP_403_FORBIDDEN if 'admin' in str(exc).lower() or 'vedoucí' in str(exc) else status.HTTP_400_BAD_REQUEST
        if 'nenalezena' in str(exc):
            code = status.HTTP_404_NOT_FOUND
        return Response({'error': str(exc)}, status=code)
    return Response({'ok': True})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def volne(request):
    return Response(seznam_volnych(request.user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def zablokovat_termin(request):
    try:
        kapacita_id = int(request.data.get('kapacita_id'))
    except (TypeError, ValueError):
        return Response({'error': 'Chybí kapacita_id.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        navrh = zablokovat(request.user, kapacita_id)
    except ServisZauceniChyba as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    payload = seznam_volnych(request.user)
    payload['navrh_id'] = navrh.id
    payload['mesic'] = f'{navrh.mesic.year:04d}-{navrh.mesic.month:02d}'
    return Response(payload)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def zrusit_termin(request):
    try:
        navrh_id = int(request.data.get('navrh_id'))
    except (TypeError, ValueError):
        return Response({'error': 'Chybí navrh_id.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        zrusit_blokaci(request.user, navrh_id)
    except ServisZauceniChyba as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(seznam_volnych(request.user))
