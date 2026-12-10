"""Volné termíny zaučování servisu – Globus (Gabriel) a Zlín (Kováčik)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from shifts.models import ServisZauceniKapacita, VyjezdNavrh
from shifts.vyjezd import (
    first_day,
    muze_vyjezdy_ui,
    mesic_nazev,
    notifikuj_zmenu,
    pocet_vyjezdu,
    pool_key_for_store,
    store_open_on,
    _jmeno,
    _stores_by_key,
)
from stores.models import Prodejna
from users.models import WebUser

logger = logging.getLogger(__name__)

SERVIS_UROVNE_ZAUCENI = frozenset({'zadna', 'zauceni'})
# Přihlášení na termín jde nejpozději tolik dní před zaučením.
MIN_DNU_PRED_PRIHLASENIM = 7
# Prodejny, kde se dá otevřít kapacita zaučování.
ZAUCENI_PRODEJNY = frozenset({'globus', 'zlin'})
# Série zaučovatelů (výchozí při přidání = přihlášený uživatel).
SERIE_ZAUCITELU = ('gabriel', 'kovacik', 'markovic')
# Legacy fallback pro starší kapacity bez vyplněného zaucovatel.
ZAUCENI_STORE_DEFAULT = {
    'globus': 'gabriel',
    'zlin': 'kovacik',
}


class ServisZauceniChyba(Exception):
    pass


def zauceni_stores() -> dict[str, Prodejna]:
    by_key = _stores_by_key()
    return {key: by_key[key] for key in ZAUCENI_PRODEJNY if key in by_key}


def serie_zaucitelu() -> list[WebUser]:
    users = []
    seen = set()
    for username in SERIE_ZAUCITELU:
        user = WebUser.objects.filter(
            uzivatelske_jmeno__iexact=username,
            aktivni=True,
        ).first()
        if user and user.id not in seen:
            users.append(user)
            seen.add(user.id)
    return users


def resolve_zaucovatel(user, zaucovatel_id=None) -> WebUser:
    """Default = kdo přidává. Jinak někdo ze série (nebo sám)."""
    if zaucovatel_id in (None, '', 0, '0'):
        return user
    try:
        zid = int(zaucovatel_id)
    except (TypeError, ValueError) as exc:
        raise ServisZauceniChyba('Neplatný zaučovatel.') from exc
    if zid == user.id:
        return user
    allowed_ids = {u.id for u in serie_zaucitelu()}
    allowed_ids.add(user.id)
    if zid not in allowed_ids:
        raise ServisZauceniChyba('Zaučovatel musí být ze série zaučování.')
    found = WebUser.objects.filter(pk=zid, aktivni=True).first()
    if not found:
        raise ServisZauceniChyba('Zaučovatel nenalezen.')
    return found


def je_zauceni_store(store) -> bool:
    return pool_key_for_store(store) in ZAUCENI_PRODEJNY


def store_key_of(store) -> str | None:
    return pool_key_for_store(store)


def managed_stores_for(user) -> list[Prodejna]:
    stores = list(zauceni_stores().values())
    if getattr(user, 'role', None) == 'ADMIN':
        return stores
    if getattr(user, 'role', None) != 'VEDOUCI':
        return []
    return [s for s in stores if s.vedouci_user_id == user.id]


def can_manage_kapacitu(user, store: Prodejna | None = None) -> bool:
    managed = managed_stores_for(user)
    if not managed:
        return False
    if store is None:
        return True
    return any(s.id == store.id for s in managed)


def muze_blokovat_zauceni(user) -> bool:
    # Včetně testovacího prodejce (excluded z reportů), ať jde vyzkoušet UI.
    if not muze_vyjezdy_ui(user):
        return False
    return getattr(user, 'servis_uroven', 'zadna') in SERVIS_UROVNE_ZAUCENI


def _zaucovatel_for_slot(row: ServisZauceniKapacita) -> WebUser | None:
    if row.zaucovatel_id:
        return row.zaucovatel
    if row.vytvoril_id:
        return row.vytvoril
    key = store_key_of(row.prodejna)
    username = ZAUCENI_STORE_DEFAULT.get(key or '')
    if username:
        return WebUser.objects.filter(
            uzivatelske_jmeno__iexact=username,
            aktivni=True,
        ).first()
    if row.prodejna and row.prodejna.vedouci_user_id:
        return WebUser.objects.filter(pk=row.prodejna.vedouci_user_id, aktivni=True).first()
    return None


def _zaucovatel_payload_user(user: WebUser | None) -> dict:
    if not user:
        return {'zaucovatel_id': None, 'zaucovatel_jmeno': ''}
    return {
        'zaucovatel_id': user.id,
        'zaucovatel_jmeno': _jmeno(user),
    }


def _serie_payload(current_user=None) -> list[dict]:
    rows = []
    seen = set()
    for user in serie_zaucitelu():
        rows.append({'id': user.id, 'jmeno': _jmeno(user)})
        seen.add(user.id)
    if current_user and current_user.id not in seen:
        rows.insert(0, {'id': current_user.id, 'jmeno': _jmeno(current_user)})
    return rows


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


def lze_prihlasit(datum: date, dnes: date | None = None) -> bool:
    dnes = dnes or date.today()
    return (datum - dnes).days >= MIN_DNU_PRED_PRIHLASENIM


def _datum_text(day: date) -> str:
    return f'{day.day}. {day.month}. {day.year}'


def _slack_uzivateli(user: WebUser | None, text: str) -> bool:
    if not user or not text:
        return False
    from tasks.slack_notify import send_slack_dm, slack_user_id_for_web_user

    slack_id = slack_user_id_for_web_user(user)
    if not slack_id:
        logger.warning('Slack zaučení: chybí Slack ID pro uživatele #%s', user.id)
        return False
    return bool(send_slack_dm(slack_id, text))


def notifikuj_prihlaseni(navrh: VyjezdNavrh, slot: ServisZauceniKapacita | None = None) -> bool:
    """DM zaučovateli, že se někdo přihlásil na jeho termín."""
    slot = slot or navrh.kapacita
    zaucovatel = _zaucovatel_for_slot(slot) if slot else None
    if not zaucovatel or zaucovatel.id == navrh.user_id:
        return False
    prodejna = navrh.prodejna.nazev if navrh.prodejna_id else ''
    text = (
        f'{_jmeno(navrh.user)} se přihlásil na tvé zaučování servisu '
        f'{_datum_text(navrh.datum)}'
        + (f' ({prodejna}).' if prodejna else '.')
    )
    try:
        return _slack_uzivateli(zaucovatel, text)
    except Exception:
        logger.exception('Slack při přihlášení na zaučení selhal (návrh #%s)', navrh.id)
        return False


def _text_pripomenuti(navrhy: list[VyjezdNavrh]) -> str:
    den = _datum_text(navrhy[0].datum)
    podle_prodejny: dict[str, list[str]] = {}
    for navrh in navrhy:
        nazev = navrh.prodejna.nazev if navrh.prodejna_id else 'prodejna'
        podle_prodejny.setdefault(nazev, []).append(_jmeno(navrh.user))
    if len(podle_prodejny) == 1:
        nazev, lide = next(iter(podle_prodejny.items()))
        return f'Zítra {den} máš zaučování servisu na {nazev}: {", ".join(lide)}.'
    radky = [f'Zítra {den} máš zaučování servisu:']
    for nazev, lide in podle_prodejny.items():
        radky.append(f'• {nazev}: {", ".join(lide)}')
    return '\n'.join(radky)


def pripomen_zauceni_den_pred(dnes: date | None = None, *, odeslat: bool = True) -> dict:
    """Den před směnou pošle zaučovateli Slack, kdo je přihlášený."""
    dnes = dnes or date.today()
    zitra = dnes + timedelta(days=1)
    rows = list(
        VyjezdNavrh.objects.filter(
            typ=VyjezdNavrh.TYP_SERVIS_ZAUCENI,
            stav__in=(VyjezdNavrh.STAV_NAVRH, VyjezdNavrh.STAV_POTVRZENO),
            datum=zitra,
            slack_den_pred_at__isnull=True,
        ).select_related(
            'user', 'prodejna',
            'kapacita__zaucovatel', 'kapacita__vytvoril', 'kapacita__prodejna',
        )
    )
    skupiny: dict[int, dict] = {}
    for navrh in rows:
        slot = navrh.kapacita
        zaucovatel = _zaucovatel_for_slot(slot) if slot else None
        if not zaucovatel or zaucovatel.id == navrh.user_id:
            continue
        skupiny.setdefault(zaucovatel.id, {'user': zaucovatel, 'navrhy': []})['navrhy'].append(navrh)

    odeslano = 0
    zpravy = []
    for bucket in skupiny.values():
        text = _text_pripomenuti(bucket['navrhy'])
        zpravy.append(text)
        if not odeslat:
            continue
        try:
            ok = _slack_uzivateli(bucket['user'], text)
        except Exception:
            logger.exception(
                'Slack připomínka zaučení selhala pro uživatele #%s',
                bucket['user'].id,
            )
            ok = False
        if not ok:
            continue
        VyjezdNavrh.objects.filter(id__in=[n.id for n in bucket['navrhy']]).update(
            slack_den_pred_at=timezone.now(),
        )
        odeslano += 1
    return {'skupin': len(skupiny), 'odeslano': odeslano, 'zpravy': zpravy}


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
    payload = {
        'id': row.id,
        'datum': row.datum.isoformat(),
        'prodejna_id': row.prodejna_id,
        'prodejna_nazev': row.prodejna.nazev,
        'prodejna_key': store_key_of(row.prodejna) or '',
        'kapacita': row.kapacita,
        'obsazeno': occupied,
        'volno': max(0, row.kapacita - occupied),
        'aktivni': row.aktivni,
        'prihlasky': bookings,
        'vytvoril_id': row.vytvoril_id,
        'vytvoril_jmeno': _jmeno(row.vytvoril) if row.vytvoril_id else '',
    }
    payload.update(_zaucovatel_payload_user(_zaucovatel_for_slot(row)))
    return payload


def resolve_store(prodejna_id=None, *, user=None) -> Prodejna:
    stores = zauceni_stores()
    if not stores:
        raise ServisZauceniChyba('Žádná prodejna pro zaučování není v systému.')
    if prodejna_id is not None:
        try:
            pid = int(prodejna_id)
        except (TypeError, ValueError) as exc:
            raise ServisZauceniChyba('Neplatná prodejna.') from exc
        for store in stores.values():
            if store.id == pid:
                if user is not None and not can_manage_kapacitu(user, store):
                    raise ServisZauceniChyba('Tuto prodejnu spravovat nemůžeš.')
                return store
        raise ServisZauceniChyba('Prodejna není určená pro zaučování servisu.')
    managed = managed_stores_for(user) if user is not None else list(stores.values())
    if len(managed) == 1:
        return managed[0]
    if 'globus' in stores and (user is None or can_manage_kapacitu(user, stores['globus'])):
        return stores['globus']
    if managed:
        return managed[0]
    raise ServisZauceniChyba('Vyber prodejnu.')


def seznam_kapacit(*, od: date | None = None, mesic: date | None = None,
                   prodejna_id=None, user=None) -> dict:
    managed = managed_stores_for(user) if user is not None else list(zauceni_stores().values())
    if not managed:
        return {'polozky': [], 'muze_spravovat': False, 'prodejny': []}
    store = resolve_store(prodejna_id, user=user) if (prodejna_id or len(managed) == 1) else None
    if store is None and prodejna_id:
        store = resolve_store(prodejna_id, user=user)
    if store is None:
        # Admin s více prodejnami bez filtru – Globus jako výchozí.
        store = resolve_store(None, user=user)
    qs = ServisZauceniKapacita.objects.filter(
        prodejna=store,
        aktivni=True,
    ).select_related('prodejna', 'vytvoril', 'zaucovatel').order_by('datum')
    if mesic is not None:
        qs = qs.filter(datum__year=mesic.year, datum__month=mesic.month)
    elif od is not None:
        qs = qs.filter(datum__gte=od)
    prodejny = [
        {
            'id': s.id,
            'nazev': s.nazev,
            'key': store_key_of(s) or '',
        }
        for s in managed
    ]
    default_zauc = _zaucovatel_payload_user(user)
    return {
        'polozky': [_serialize_kapacita(row) for row in qs],
        'prodejna_id': store.id,
        'prodejna_nazev': store.nazev,
        'prodejny': prodejny,
        'serie_zaucitelu': _serie_payload(user),
        'default_zaucovatel_id': default_zauc['zaucovatel_id'],
        **default_zauc,
    }


def zaloz_kapacitu(
    user,
    datum: date,
    kapacita: int = 1,
    *,
    prodejna_id=None,
    zaucovatel_id=None,
) -> ServisZauceniKapacita:
    store = resolve_store(prodejna_id, user=user)
    if not can_manage_kapacitu(user, store):
        raise ServisZauceniChyba('Kapacitu zakládá admin nebo vedoucí prodejny.')
    if kapacita < 1:
        raise ServisZauceniChyba('Kapacita musí být aspoň 1.')
    if datum < date.today():
        raise ServisZauceniChyba('Nelze založit kapacitu v minulosti.')
    if not store_open_on(store, datum):
        raise ServisZauceniChyba(f'{store.nazev} má ten den zavřeno.')
    zaucovatel = resolve_zaucovatel(user, zaucovatel_id)
    existing = ServisZauceniKapacita.objects.filter(prodejna=store, datum=datum).first()
    if existing:
        if existing.aktivni:
            raise ServisZauceniChyba('Na tento den už kapacita existuje.')
        existing.aktivni = True
        existing.kapacita = kapacita
        existing.vytvoril = user
        existing.zaucovatel = zaucovatel
        existing.save(update_fields=['aktivni', 'kapacita', 'vytvoril', 'zaucovatel', 'upraveno'])
        return existing
    return ServisZauceniKapacita.objects.create(
        datum=datum,
        prodejna=store,
        kapacita=kapacita,
        vytvoril=user,
        zaucovatel=zaucovatel,
        aktivni=True,
    )


def zaloz_kapacity(
    user,
    dates: list[date],
    kapacita: int = 1,
    *,
    prodejna_id=None,
    zaucovatel_id=None,
) -> dict:
    """Vícenásobné založení. Už aktivní dny přeskočí."""
    if not dates:
        raise ServisZauceniChyba('Vyber aspoň jeden den.')
    store = resolve_store(prodejna_id, user=user)
    created = []
    skipped = []
    chyby = []
    for day in sorted(set(dates)):
        try:
            existing = ServisZauceniKapacita.objects.filter(
                prodejna=store, datum=day, aktivni=True,
            ).first()
            if existing:
                skipped.append(day.isoformat())
                continue
            created.append(zaloz_kapacitu(
                user,
                day,
                kapacita=kapacita,
                prodejna_id=store.id,
                zaucovatel_id=zaucovatel_id,
            ))
        except ServisZauceniChyba as exc:
            chyby.append({'datum': day.isoformat(), 'error': str(exc)})
    return {
        'vytvoreno': len(created),
        'preskoceno': len(skipped),
        'ids': [row.id for row in created],
        'chyby': chyby,
        'prodejna_id': store.id,
    }


def zrus_kapacitu(user, kapacita_id: int) -> None:
    try:
        row = ServisZauceniKapacita.objects.select_related('prodejna').get(pk=kapacita_id)
    except ServisZauceniKapacita.DoesNotExist as exc:
        raise ServisZauceniChyba('Kapacita nenalezena.') from exc
    if not can_manage_kapacitu(user, row.prodejna):
        raise ServisZauceniChyba('Kapacitu ruší admin nebo vedoucí prodejny.')
    if not je_zauceni_store(row.prodejna):
        raise ServisZauceniChyba('Prodejna není určená pro zaučování.')
    if _obsazeno_qs(row).filter(stav=VyjezdNavrh.STAV_POTVRZENO).exists():
        raise ServisZauceniChyba('Den má potvrzenou směnu – nelze smazat, jen zrušit volné.')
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
    stores = list(zauceni_stores().values())
    if not stores:
        return {'polozky': [], 'muze_blokovat': True}
    today = date.today()
    qs = (
        ServisZauceniKapacita.objects.filter(
            prodejna__in=stores,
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
        .select_related('prodejna', 'zaucovatel', 'vytvoril')
        .order_by('datum', 'prodejna_id')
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
        otevrene = lze_prihlasit(row.datum, today)
        if not otevrene and not mine:
            continue
        if free <= 0 and not mine:
            continue
        item = {
            'id': row.id,
            'datum': row.datum.isoformat(),
            'prodejna_id': row.prodejna_id,
            'prodejna_nazev': row.prodejna.nazev,
            'kapacita': row.kapacita,
            'obsazeno': occupied,
            'volno': free,
            'lze_prihlasit': otevrene,
            'moje_navrh_id': mine.id if mine else None,
            'moje_stav': mine.stav if mine else None,
            'mesic': f'{row.datum.year:04d}-{row.datum.month:02d}',
            'mesic_nazev': mesic_nazev(row.datum.year, row.datum.month),
        }
        item.update(_zaucovatel_payload_user(_zaucovatel_for_slot(row)))
        polozky.append(item)
    return {
        'polozky': polozky,
        'muze_blokovat': True,
        'prihlaseni_nejpozdeji_dni': MIN_DNU_PRED_PRIHLASENIM,
    }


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
    if not je_zauceni_store(slot.prodejna):
        raise ServisZauceniChyba('Termín musí být na Globusu nebo Zlíně.')
    if slot.datum < date.today():
        raise ServisZauceniChyba('Termín už prošel.')
    if not lze_prihlasit(slot.datum):
        raise ServisZauceniChyba(
            f'Přihlášení lze nejpozději {MIN_DNU_PRED_PRIHLASENIM} dní před zaučením.'
        )
    if not store_open_on(slot.prodejna, slot.datum):
        raise ServisZauceniChyba(f'{slot.prodejna.nazev} má ten den zavřeno.')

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
    notifikuj_prihlaseni(navrh, slot)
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
