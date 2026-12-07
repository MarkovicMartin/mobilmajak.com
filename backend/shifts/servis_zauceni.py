"""Volné termíny zaučování na servisu Globus – kapacita a blokace."""

from __future__ import annotations

from datetime import date, datetime

from django.db import transaction
from django.db.models import Count, Q

from shifts.models import ServisZauceniKapacita, VyjezdNavrh
from shifts.vyjezd import (
    VyjezdChyba,
    first_day,
    je_prodejce_vyjezdu,
    mesic_nazev,
    notifikuj_zmenu,
    pocet_vyjezdu,
    pool_key_for_store,
    store_open_on,
    _jmeno,
    _stores_by_key,
)
from stores.models import Prodejna

SERVIS_UROVNE_ZAUCENI = frozenset({'zadna', 'zauceni'})


class ServisZauceniChyba(Exception):
    pass


def globus_store() -> Prodejna | None:
    return _stores_by_key().get('globus')


def je_globus_store(store) -> bool:
    return pool_key_for_store(store) == 'globus'


def can_manage_kapacitu(user) -> bool:
    if getattr(user, 'role', None) == 'ADMIN':
        return True
    if getattr(user, 'role', None) != 'VEDOUCI':
        return False
    store = globus_store()
    if not store:
        return False
    return store.vedouci_user_id == user.id


def muze_blokovat_zauceni(user) -> bool:
    if not je_prodejce_vyjezdu(user):
        return False
    return getattr(user, 'servis_uroven', 'zadna') in SERVIS_UROVNE_ZAUCENI


def _obsazeno_qs(kapacita: ServisZauceniKapacita):
    return VyjezdNavrh.objects.filter(
        kapacita=kapacita,
        typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
        stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
    )


def obsazeno_pocet(kapacita: ServisZauceniKapacita) -> int:
    return _obsazeno_qs(kapacita).count()


def volnych_mist(kapacita: ServisZauceniKapacita) -> int:
    return max(0, kapacita.kapacita - obsazeno_pocet(kapacita))


def _serialize_kapacita(row: ServisZauceniKapacita, *, with_bookings: bool = True) -> dict:
    bookings = []
    occupied = 0
    if with_bookings:
        navrhy = list(
            _obsazeno_qs(row).select_related('user').order_by('datum', 'id')
        )
        occupied = len(navrhy)
        bookings = [
            {
                'navrh_id': n.id,
                'user_id': n.user_id,
                'jmeno': _jmeno(n.user),
                'stav': n.stav,
            }
            for n in navrhy
        ]
    else:
        occupied = obsazeno_pocet(row)
    return {
        'id': row.id,
        'datum': row.datum.isoformat(),
        'prodejna_id': row.prodejna_id,
        'prodejna_nazev': row.prodejna.nazev,
        'kapacita': row.kapacita,
        'obsazeno': occupied,
        'volno': max(0, row.kapacita - occupied),
        'aktivni': row.aktivni,
        'prihlasky': bookings,
    }


def seznam_kapacit(*, od: date | None = None, mesic: date | None = None) -> dict:
    store = globus_store()
    if not store:
        return {'polozky': [], 'muze_spravovat': False}
    qs = ServisZauceniKapacita.objects.filter(
        prodejna=store,
        aktivni=True,
    ).select_related('prodejna').order_by('datum')
    if mesic is not None:
        qs = qs.filter(datum__year=mesic.year, datum__month=mesic.month)
    elif od is not None:
        qs = qs.filter(datum__gte=od)
    return {
        'polozky': [_serialize_kapacita(row) for row in qs],
        'prodejna_id': store.id,
        'prodejna_nazev': store.nazev,
    }


def zaloz_kapacitu(user, datum: date, kapacita: int = 1) -> ServisZauceniKapacita:
    if not can_manage_kapacitu(user):
        raise ServisZauceniChyba('Kapacitu zakládá admin nebo vedoucí Globus.')
    store = globus_store()
    if not store:
        raise ServisZauceniChyba('Prodejna Globus není v systému.')
    if kapacita < 1:
        raise ServisZauceniChyba('Kapacita musí být aspoň 1.')
    if datum < date.today():
        raise ServisZauceniChyba('Nelze založit kapacitu v minulosti.')
    if not store_open_on(store, datum):
        raise ServisZauceniChyba('Globus má ten den zavřeno.')
    existing = ServisZauceniKapacita.objects.filter(prodejna=store, datum=datum).first()
    if existing:
        if existing.aktivni:
            raise ServisZauceniChyba('Na tento den už kapacita existuje.')
        existing.aktivni = True
        existing.kapacita = kapacita
        existing.vytvoril = user
        existing.save(update_fields=['aktivni', 'kapacita', 'vytvoril', 'upraveno'])
        return existing
    return ServisZauceniKapacita.objects.create(
        datum=datum,
        prodejna=store,
        kapacita=kapacita,
        vytvoril=user,
        aktivni=True,
    )


def zaloz_kapacity(user, dates: list[date], kapacita: int = 1) -> dict:
    """Vícenásobné založení. Už aktivní dny přeskočí."""
    if not dates:
        raise ServisZauceniChyba('Vyber aspoň jeden den.')
    created = []
    skipped = []
    chyby = []
    for day in sorted(set(dates)):
        try:
            store = globus_store()
            if store:
                existing = ServisZauceniKapacita.objects.filter(
                    prodejna=store, datum=day, aktivni=True,
                ).first()
                if existing:
                    skipped.append(day.isoformat())
                    continue
            created.append(zaloz_kapacitu(user, day, kapacita=kapacita))
        except ServisZauceniChyba as exc:
            chyby.append({'datum': day.isoformat(), 'error': str(exc)})
    return {
        'vytvoreno': len(created),
        'preskoceno': len(skipped),
        'ids': [row.id for row in created],
        'chyby': chyby,
    }


def zrus_kapacitu(user, kapacita_id: int) -> None:
    if not can_manage_kapacitu(user):
        raise ServisZauceniChyba('Kapacitu ruší admin nebo vedoucí Globus.')
    try:
        row = ServisZauceniKapacita.objects.select_related('prodejna').get(pk=kapacita_id)
    except ServisZauceniKapacita.DoesNotExist as exc:
        raise ServisZauceniChyba('Kapacita nenalezena.') from exc
    if not je_globus_store(row.prodejna):
        raise ServisZauceniChyba('Kapacita musí být na Globusu.')
    if _obsazeno_qs(row).filter(stav=VyjezdNavrh.STAV_POTVRZENO).exists():
        raise ServisZauceniChyba('Den má potvrzenou směnu – nelze smazat, jen zrušit volné.')
    # Zruš nepotvrzené blokace a deaktivuj slot.
    with transaction.atomic():
        open_navrhy = list(_obsazeno_qs(row).filter(stav=VyjezdNavrh.STAV_NAVRH))
        if open_navrhy:
            VyjezdNavrh.objects.filter(id__in=[n.id for n in open_navrhy]).update(
                stav=VyjezdNavrh.STAV_ZRUSENO,
            )
            for navrh in open_navrhy:
                notifikuj_zmenu(navrh)
        row.aktivni = False
        row.save(update_fields=['aktivni', 'upraveno'])


def seznam_volnych(user) -> dict:
    if not muze_blokovat_zauceni(user):
        return {'polozky': [], 'muze_blokovat': False}
    store = globus_store()
    if not store:
        return {'polozky': [], 'muze_blokovat': True}
    today = date.today()
    qs = (
        ServisZauceniKapacita.objects.filter(
            prodejna=store,
            aktivni=True,
            datum__gte=today,
        )
        .annotate(
            obsazeno_count=Count(
                'navrhy',
                filter=Q(
                    navrhy__typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
                    navrhy__stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
                ),
            )
        )
        .select_related('prodejna')
        .order_by('datum')
    )
    moje = {
        n.kapacita_id: n
        for n in VyjezdNavrh.objects.filter(
            user=user,
            typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
            stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
            kapacita_id__isnull=False,
        )
    }
    polozky = []
    for row in qs:
        occupied = row.obsazeno_count or 0
        free = max(0, row.kapacita - occupied)
        mine = moje.get(row.id)
        if free <= 0 and not mine:
            continue
        polozky.append({
            'id': row.id,
            'datum': row.datum.isoformat(),
            'prodejna_nazev': row.prodejna.nazev,
            'kapacita': row.kapacita,
            'obsazeno': occupied,
            'volno': free,
            'moje_navrh_id': mine.id if mine else None,
            'moje_stav': mine.stav if mine else None,
            'mesic': f'{row.datum.year:04d}-{row.datum.month:02d}',
            'mesic_nazev': mesic_nazev(row.datum.year, row.datum.month),
        })
    return {'polozky': polozky, 'muze_blokovat': True}


def zablokovat(user, kapacita_id: int) -> VyjezdNavrh:
    if not muze_blokovat_zauceni(user):
        raise ServisZauceniChyba('Termín můžou blokovat jen lidé bez plného servisu.')
    try:
        slot = ServisZauceniKapacita.objects.select_related('prodejna').get(
            pk=kapacita_id,
            aktivni=True,
        )
    except ServisZauceniKapacita.DoesNotExist as exc:
        raise ServisZauceniChyba('Termín nenalezen.') from exc
    if not je_globus_store(slot.prodejna):
        raise ServisZauceniChyba('Termín musí být na Globusu.')
    if slot.datum < date.today():
        raise ServisZauceniChyba('Termín už prošel.')
    if not store_open_on(slot.prodejna, slot.datum):
        raise ServisZauceniChyba('Globus má ten den zavřeno.')

    mesic_den = first_day(slot.datum.year, slot.datum.month)
    quota = pocet_vyjezdu(slot.datum.year, slot.datum.month)

    with transaction.atomic():
        slot = ServisZauceniKapacita.objects.select_for_update().get(pk=slot.pk)
        if VyjezdNavrh.objects.filter(
            user=user,
            kapacita=slot,
            typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
            stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
        ).exists():
            raise ServisZauceniChyba('Tento termín už máš zablokovaný.')
        if volnych_mist(slot) <= 0:
            raise ServisZauceniChyba('Termín je plný.')

        aktivni = list(
            VyjezdNavrh.objects.select_for_update().filter(
                user=user,
                mesic=mesic_den,
                stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
            ).order_by('datum', 'id')
        )
        if any(n.datum == slot.datum for n in aktivni):
            raise ServisZauceniChyba('Na tento den už máš výjezd.')

        if len(aktivni) >= quota:
            classic = [
                n for n in aktivni
                if n.typ == VyjezdNavrh.TYP_PRODEJNA and n.stav == VyjezdNavrh.STAV_NAVRH
            ]
            if not classic:
                raise ServisZauceniChyba(
                    'Měsíční kvóta výjezdů je plná potvrzenými směnami. '
                    'Zruš nejdřív potvrzený výjezd u vedoucího.'
                )
            # Uvolní jeden nepotvrzený klasický výjezd (nejpozdější).
            victim = classic[-1]
            victim.stav = VyjezdNavrh.STAV_ZRUSENO
            victim.save(update_fields=['stav', 'upraveno'])

        navrh = VyjezdNavrh.objects.create(
            user=user,
            mesic=mesic_den,
            datum=slot.datum,
            prodejna=slot.prodejna,
            typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
            kapacita=slot,
            stav=VyjezdNavrh.STAV_NAVRH,
        )
        notifikuj_zmenu(navrh)
        return navrh


def zrusit_blokaci(user, navrh_id: int) -> None:
    try:
        navrh = VyjezdNavrh.objects.select_related('prodejna').get(pk=navrh_id)
    except VyjezdNavrh.DoesNotExist as exc:
        raise ServisZauceniChyba('Blokace nenalezena.') from exc
    if navrh.user_id != user.id:
        raise ServisZauceniChyba('Můžeš zrušit jen vlastní blokaci.')
    if navrh.typ != VyjezdNavrh.TYP_SERVIS_ZAUCENI:
        raise ServisZauceniChyba('Nejde o zaučování servisu.')
    if navrh.stav != VyjezdNavrh.STAV_NAVRH:
        raise ServisZauceniChyba('Potvrzenou směnu už nejde zrušit sám.')
    navrh.stav = VyjezdNavrh.STAV_ZRUSENO
    navrh.save(update_fields=['stav', 'upraveno'])
    notifikuj_zmenu(navrh)


def parse_datum(raw) -> date:
    try:
        return datetime.strptime(raw or '', '%Y-%m-%d').date()
    except (TypeError, ValueError) as exc:
        raise ServisZauceniChyba('Neplatné datum (YYYY-MM-DD).') from exc
