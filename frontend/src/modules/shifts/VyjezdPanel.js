import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { format } from 'date-fns';
import { shiftsAPI } from '../../services/api';
import { Select } from '../../components/ui';
import UnifiedCalendar from './UnifiedCalendar';
import './VyjezdPanel.css';

const isSaturday = (iso) => {
    if (!iso) return false;
    const [year, month, day] = iso.split('-').map(Number);
    return new Date(year, month - 1, day).getDay() === 6;
};

const isSenimo = (store) => (store?.nazev || '').trim() === 'Senimo';
const isZauceniStore = (store) => {
    const name = (store?.nazev || '').trim().toLowerCase();
    return name === 'globus' || name.startsWith('globus ')
        || name === 'zlín' || name === 'zlin'
        || name.startsWith('zlín') || name.startsWith('zlin');
};

const todayIso = () => format(new Date(), 'yyyy-MM-dd');

function VyjezdPanel({ month, stores, user }) {
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [info, setInfo] = useState('');
    const [kapacity, setKapacity] = useState([]);
    const [kapacitaProdejny, setKapacitaProdejny] = useState([]);
    const [kapacitaProdejnaId, setKapacitaProdejnaId] = useState('');
    const [serieZaucitelu, setSerieZaucitelu] = useState([]);
    const [zaucovatelId, setZaucovatelId] = useState('');
    const [canManageKapacitu, setCanManageKapacitu] = useState(false);
    const [selectedDates, setSelectedDates] = useState(() => new Set());
    const [servisVolne, setServisVolne] = useState([]);

    const isManager = user?.role === 'ADMIN' || user?.role === 'VEDOUCI';
    const muzeBlokovatServis = user?.servis_uroven === 'zadna' || user?.servis_uroven === 'zauceni';

    const defaultZaucovatelId = useMemo(
        () => (user?.id != null ? String(user.id) : ''),
        [user?.id],
    );

    const zaucovatelJmeno = useMemo(() => {
        const row = serieZaucitelu.find((item) => String(item.id) === String(zaucovatelId));
        if (row?.jmeno) return row.jmeno;
        if (String(zaucovatelId) === String(user?.id)) {
            return `${user?.prijmeni || ''} ${user?.jmeno || ''}`.trim();
        }
        return '';
    }, [serieZaucitelu, zaucovatelId, user]);

    const canManageKapacituLocal = useMemo(() => {
        if (user?.role === 'ADMIN') return true;
        if (user?.role !== 'VEDOUCI') return false;
        return stores.some(
            (store) => isZauceniStore(store) && Number(store.vedouci_user_id) === Number(user.id),
        );
    }, [user, stores]);

    const load = useCallback(async () => {
        setLoading(true);
        setError('');
        try {
            const payload = await shiftsAPI.listVyjezdy(month);
            setData(payload);
        } catch (err) {
            setData(null);
            setError(err?.response?.data?.error || 'Návrhy se nepodařilo načíst.');
        } finally {
            setLoading(false);
        }
    }, [month]);

    const loadServisVolne = useCallback(async () => {
        if (!muzeBlokovatServis) {
            setServisVolne([]);
            return;
        }
        try {
            const payload = await shiftsAPI.listServisZauceniVolne();
            setServisVolne(payload.polozky || []);
        } catch {
            setServisVolne([]);
        }
    }, [muzeBlokovatServis]);

    const loadKapacity = useCallback(async (prodejnaId) => {
        if (!canManageKapacituLocal) {
            setKapacity([]);
            setKapacitaProdejny([]);
            setCanManageKapacitu(false);
            return;
        }
        try {
            const payload = await shiftsAPI.listServisZauceniKapacity(month, prodejnaId || undefined);
            setKapacity(payload.polozky || []);
            setKapacitaProdejny(payload.prodejny || []);
            setCanManageKapacitu(Boolean(payload.muze_spravovat));
            setSerieZaucitelu(payload.serie_zaucitelu || []);
            const preferred = payload.default_zaucovatel_id ?? user?.id;
            setZaucovatelId((prev) => prev || (preferred != null ? String(preferred) : defaultZaucovatelId));
            if (payload.prodejna_id != null) {
                setKapacitaProdejnaId(String(payload.prodejna_id));
            }
        } catch {
            setKapacity([]);
            setKapacitaProdejny([]);
            setCanManageKapacitu(false);
        }
    }, [month, canManageKapacituLocal, user?.id, defaultZaucovatelId]);

    useEffect(() => {
        load();
    }, [load]);

    useEffect(() => {
        loadServisVolne();
    }, [loadServisVolne, month]);

    useEffect(() => {
        loadKapacity(kapacitaProdejnaId);
    }, [loadKapacity]);

    useEffect(() => {
        setSelectedDates(new Set());
    }, [month, kapacitaProdejnaId]);

    const existujiciDny = useMemo(
        () => new Set(kapacity.map((row) => row.datum)),
        [kapacity],
    );

    const noveDny = useMemo(
        () => [...selectedDates].filter((day) => !existujiciDny.has(day)).sort(),
        [selectedDates, existujiciDny],
    );

    const toggleDen = useCallback((dateStr) => {
        if (!dateStr || existujiciDny.has(dateStr)) return;
        setSelectedDates((prev) => {
            const next = new Set(prev);
            if (next.has(dateStr)) next.delete(dateStr);
            else next.add(dateStr);
            return next;
        });
    }, [existujiciDny]);

    const navrhni = async () => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.navrhniVyjezdy(month);
            setData(payload);
            if (payload.zruseno) {
                setInfo(`Zrušeno ${payload.zruseno} přebytečných návrhů. Zůstal jeden termín.`);
            } else if (payload.vytvoreno) {
                setInfo(`Přidáno ${payload.vytvoreno} návrhů.`);
            } else {
                setInfo('Nové návrhy nepřibyly. Komu už návrh vyšel, ten se nemění.');
            }
        } catch (err) {
            setError(err?.response?.data?.error || 'Návrh se nepodařilo založit.');
        } finally {
            setBusy(false);
        }
    };

    const potvrdit = async () => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.potvrditVyjezdy(month);
            setData(payload);
            const chyb = payload.chyby?.length || 0;
            setInfo(chyb
                ? `Založeno ${payload.vytvoreno} směn. ${chyb} se nepodařilo – viz řádek.`
                : `Založeno ${payload.vytvoreno} směn.`);
            if (chyb) {
                setError(payload.chyby.map((row) => `${row.jmeno}: ${row.error}`).join(' '));
            }
        } catch (err) {
            setError(err?.response?.data?.error || 'Směny se nepodařilo založit.');
        } finally {
            setBusy(false);
        }
    };

    const uloz = async (id, datum, prodejnaId) => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.ulozVyjezd(id, { datum, prodejna_id: prodejnaId });
            setData(payload);
        } catch (err) {
            setError(err?.response?.data?.error || 'Změnu se nepodařilo uložit.');
            await load();
        } finally {
            setBusy(false);
        }
    };

    const pridejKapacitu = async () => {
        if (!noveDny.length) return;
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.createServisZauceniKapacita({
                datumy: noveDny,
                kapacita: 1,
                prodejna_id: kapacitaProdejnaId ? Number(kapacitaProdejnaId) : undefined,
                zaucovatel_id: zaucovatelId ? Number(zaucovatelId) : undefined,
            });
            setKapacity(payload.polozky || []);
            setKapacitaProdejny(payload.prodejny || kapacitaProdejny);
            if (payload.serie_zaucitelu) setSerieZaucitelu(payload.serie_zaucitelu);
            if (payload.prodejna_id != null) setKapacitaProdejnaId(String(payload.prodejna_id));
            setSelectedDates(new Set());
            const created = payload.vytvoreno || 0;
            const skipped = payload.preskoceno || 0;
            const chyb = payload.chyby?.length || 0;
            if (chyb) {
                setError(payload.chyby.map((row) => `${row.datum}: ${row.error}`).join(' '));
            }
            setInfo(
                created
                    ? `Přidáno ${created} ${created === 1 ? 'den' : created < 5 ? 'dny' : 'dní'}`
                        + (skipped ? ` (přeskočeno ${skipped}).` : '.')
                    : skipped
                        ? 'Vybrané dny už v kapacitě jsou.'
                        : 'Nic nepřibylo.',
            );
        } catch (err) {
            setError(err?.response?.data?.error || 'Kapacitu se nepodařilo založit.');
        } finally {
            setBusy(false);
        }
    };

    const smazKapacitu = async (id) => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            await shiftsAPI.deleteServisZauceniKapacita(id);
            await loadKapacity(kapacitaProdejnaId);
            setInfo('Kapacita zrušena.');
        } catch (err) {
            setError(err?.response?.data?.error || 'Kapacitu se nepodařilo zrušit.');
        } finally {
            setBusy(false);
        }
    };

    const zmenKapacitaProdejnu = async (value) => {
        setKapacitaProdejnaId(value);
        setSelectedDates(new Set());
        await loadKapacity(value);
    };

    const zablokovatServis = async (kapacitaId) => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.zablokovatServisZauceni(kapacitaId);
            setServisVolne(payload.polozky || []);
            await load();
            setInfo('Termín zaučování je zablokovaný. Nahradí jeden klasický výjezd v měsíci.');
        } catch (err) {
            setError(err?.response?.data?.error || 'Termín se nepodařilo zablokovat.');
        } finally {
            setBusy(false);
        }
    };

    const zrusitServis = async (navrhId) => {
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.zrusitServisZauceni(navrhId);
            setServisVolne(payload.polozky || []);
            await load();
            setInfo('Blokace zaučování zrušena.');
        } catch (err) {
            setError(err?.response?.data?.error || 'Blokaci se nepodařilo zrušit.');
        } finally {
            setBusy(false);
        }
    };

    if (loading) {
        return <p className="vyjezd-panel__status">Načítám návrhy…</p>;
    }

    const skupiny = data?.skupiny || [];
    const bez = data?.bez_navrhu || [];
    const muzeSpravovat = Boolean(data?.muze_spravovat) || isManager;
    const jeProsinec = String(month || '').endsWith('-12');
    const maNavrh = skupiny.some((skupina) => skupina.polozky.some((row) => row.stav === 'navrh'));
    const volneServisMesic = servisVolne.filter((row) => String(row.mesic || '') === String(month || ''));

    return (
        <div className="vyjezd-panel">
            {error && <div className="vyjezd-panel__error" role="alert">{error}</div>}
            {info && <p className="vyjezd-panel__info">{info}</p>}

            {!muzeSpravovat && (
                <p className="vyjezd-panel__lead">
                    Tady upravíš své výjezdy. Vedoucí pak založí směny do rozpisu.
                </p>
            )}

            {muzeBlokovatServis && (
                <section className="vyjezd-card vyjezd-card--servis-book">
                    <header className="vyjezd-card__head">
                        <strong>Zaučování servis – volné termíny</strong>
                        <span>zablokováním nahradíš jeden klasický výjezd</span>
                    </header>
                    <p className="vyjezd-panel__status">
                        Přihlášení lze nejpozději 7 dní před zaučením.
                    </p>
                    {volneServisMesic.length === 0 ? (
                        <p className="vyjezd-panel__status">
                            V tomto měsíci zatím není žádný volný termín zaučování.
                        </p>
                    ) : (
                        volneServisMesic.map((row) => (
                            <div key={row.id} className="vyjezd-kapacita__row">
                                <span className="vyjezd-kapacita__datum">{row.datum}</span>
                                <span>
                                    {row.prodejna_nazev || 'prodejna'}
                                    {row.zaucovatel_jmeno ? ` · zaučuje ${row.zaucovatel_jmeno}` : ''}
                                    {row.moje_navrh_id
                                        ? row.moje_stav === 'potvrzeno'
                                            ? ' · tvoje směna'
                                            : ' · zablokováno'
                                        : ` · volno ${row.volno}/${row.kapacita}`}
                                </span>
                                {row.moje_navrh_id && row.moje_stav === 'navrh' ? (
                                    <button
                                        type="button"
                                        className="btn-secondary"
                                        disabled={busy}
                                        onClick={() => zrusitServis(row.moje_navrh_id)}
                                    >
                                        Zrušit
                                    </button>
                                ) : !row.moje_navrh_id && row.volno > 0 && row.lze_prihlasit !== false ? (
                                    <button
                                        type="button"
                                        className="btn-submit"
                                        disabled={busy}
                                        onClick={() => zablokovatServis(row.id)}
                                    >
                                        Zablokovat
                                    </button>
                                ) : null}
                            </div>
                        ))
                    )}
                </section>
            )}

            {canManageKapacitu && (
                <details className="vyjezd-card vyjezd-card--kapacita">
                    <summary className="vyjezd-kapacita__summary">
                        <strong>Kapacita zaučování servis</strong>
                        <span>
                            {zaucovatelJmeno ? `zaučuje ${zaucovatelJmeno} · ` : ''}
                            {kapacity.length
                                ? `${kapacity.length} ${kapacity.length === 1 ? 'den' : kapacity.length < 5 ? 'dny' : 'dní'}`
                                : 'založit volné dny'}
                        </span>
                    </summary>
                    <div className="vyjezd-kapacita__body">
                        {kapacitaProdejny.length > 1 && (
                            <div className="vyjezd-kapacita__store">
                                <Select
                                    options={kapacitaProdejny.map((s) => ({
                                        value: String(s.id),
                                        label: s.nazev,
                                    }))}
                                    value={kapacitaProdejnaId}
                                    disabled={busy}
                                    aria-label="Prodejna zaučování"
                                    onChange={(value) => zmenKapacitaProdejnu(value)}
                                />
                            </div>
                        )}
                        <div className="vyjezd-kapacita__store">
                            <Select
                                options={(serieZaucitelu.length
                                    ? serieZaucitelu
                                    : [{ id: user?.id, jmeno: zaucovatelJmeno || 'Já' }]
                                ).filter((s) => s?.id != null).map((s) => ({
                                    value: String(s.id),
                                    label: s.jmeno,
                                }))}
                                value={zaucovatelId || defaultZaucovatelId}
                                disabled={busy}
                                aria-label="Kdo zaučuje"
                                onChange={(value) => setZaucovatelId(value)}
                            />
                            <p className="vyjezd-kapacita__hint">
                                Při přidání se předvybere tvé jméno. Na Slack ti přijde přihlášení a ještě připomínka den před směnou. Lidé se hlásí nejpozději 7 dní předem.
                            </p>
                        </div>
                        <div className="vyjezd-kapacita__calendar">
                            <div className="vyjezd-kapacita__toolbar">
                                <span>Vybráno nových: {noveDny.length}</span>
                                <button
                                    type="button"
                                    className="btn-submit"
                                    onClick={pridejKapacitu}
                                    disabled={busy || noveDny.length === 0}
                                >
                                    {noveDny.length
                                        ? `Přidat dny (${noveDny.length})`
                                        : 'Přidat dny'}
                                </button>
                            </div>
                            <UnifiedCalendar
                                month={month}
                                variant="compact"
                                selectedDates={selectedDates}
                                enableDragSelect
                                isDateEnabled={(date) => {
                                    const dateStr = format(date, 'yyyy-MM-dd');
                                    if (dateStr < todayIso()) return false;
                                    return !existujiciDny.has(dateStr);
                                }}
                                getExtraCellClass={(dateStr) => (
                                    existujiciDny.has(dateStr) ? 'uc-kapacita-exists' : ''
                                )}
                                onDateClick={(dateStr) => toggleDen(dateStr)}
                                onDateDragSelect={(dateStr) => toggleDen(dateStr)}
                            />
                            <p className="vyjezd-kapacita__hint">
                                Modře = už založená kapacita. Klikni nebo táhni jako u směn.
                            </p>
                        </div>
                        {kapacity.length === 0 ? (
                            <p className="vyjezd-panel__status">V tomto měsíci zatím není žádný volný den.</p>
                        ) : (
                            kapacity.map((row) => (
                                <div key={row.id} className="vyjezd-kapacita__row">
                                    <span className="vyjezd-kapacita__datum">{row.datum}</span>
                                    <span>
                                        {row.obsazeno}/{row.kapacita}
                                        {row.zaucovatel_jmeno ? ` · zaučuje ${row.zaucovatel_jmeno}` : ''}
                                        {row.prihlasky?.length
                                            ? ` · ${row.prihlasky.map((p) => p.jmeno).join(', ')}`
                                            : ' · volno'}
                                    </span>
                                    <button
                                        type="button"
                                        className="btn-secondary"
                                        disabled={busy}
                                        onClick={() => smazKapacitu(row.id)}
                                    >
                                        Zrušit
                                    </button>
                                </div>
                            ))
                        )}
                    </div>
                </details>
            )}

            {muzeSpravovat && (
                <div className="vyjezd-panel__actions">
                    <button type="button" className="btn-secondary" onClick={navrhni} disabled={busy}>
                        Navrhnout chybějící
                    </button>
                    <button type="button" className="btn-submit" onClick={potvrdit} disabled={busy || !maNavrh}>
                        Založit směny
                    </button>
                </div>
            )}
            {skupiny.length === 0 && (
                <p className="vyjezd-panel__status">
                    {muzeSpravovat
                        ? 'V tomto měsíci zatím není žádný návrh.'
                        : 'Zatím nemáš návrh výjezdu. Klasický výjezd založí vedoucí; zaučování servisu zablokuješ výše, pokud je volný termín.'}
                </p>
            )}
            {skupiny.map((skupina) => (
                <section key={skupina.user_id} className="vyjezd-card">
                    <header className="vyjezd-card__head">
                        <strong>{muzeSpravovat ? skupina.jmeno : 'Moje výjezdy'}</strong>
                        <span>{skupina.domaci_prodejna}</span>
                    </header>
                    {skupina.polozky.map((row) => {
                        const locked = row.stav !== 'navrh';
                        const jeServis = row.typ === 'servis_zauceni';
                        const options = stores
                            .filter((store) => store.id !== skupina.domaci_prodejna_id)
                            .filter((store) => !(isSaturday(row.datum) && isSenimo(store)))
                            .map((store) => ({ value: String(store.id), label: store.nazev }));
                        return (
                            <div key={row.id} className="vyjezd-row">
                                <input
                                    type="date"
                                    value={row.datum}
                                    min={`${month}-01`}
                                    max={`${month}-31`}
                                    disabled={locked || busy || jeServis}
                                    aria-label={`Den výjezdu ${skupina.jmeno}`}
                                    onChange={(event) => {
                                        if (event.target.value) uloz(row.id, event.target.value, row.prodejna_id);
                                    }}
                                />
                                {jeServis ? (
                                    <span className="vyjezd-row__servis">
                                        Servis · {row.prodejna_nazev || 'zaučování'}
                                    </span>
                                ) : (
                                    <Select
                                        options={options}
                                        value={String(row.prodejna_id)}
                                        disabled={locked || busy}
                                        aria-label={`Prodejna výjezdu ${skupina.jmeno}`}
                                        onChange={(value) => uloz(row.id, row.datum, Number(value))}
                                    />
                                )}
                                {locked ? (
                                    <span className="vyjezd-row__tag vyjezd-row__tag--done">v rozpisu</span>
                                ) : row.obsazeno ? (
                                    <span className="vyjezd-row__tag vyjezd-row__tag--busy">na prodejně už někdo je</span>
                                ) : jeServis ? (
                                    <span className="vyjezd-row__tag">zaučování</span>
                                ) : (
                                    <span className="vyjezd-row__tag">volný den</span>
                                )}
                            </div>
                        );
                    })}
                </section>
            ))}
            {muzeSpravovat && bez.length > 0 && (
                <p className="vyjezd-panel__missing">
                    {jeProsinec ? 'Bez návrhu' : 'Bez dvou návrhů'}: {bez.map((row) => row.jmeno).join(', ')}.
                </p>
            )}
        </div>
    );
}

export default VyjezdPanel;
