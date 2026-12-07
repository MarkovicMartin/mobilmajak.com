import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { shiftsAPI } from '../../services/api';
import { Select } from '../../components/ui';
import './VyjezdPanel.css';

const isSaturday = (iso) => {
    if (!iso) return false;
    const [year, month, day] = iso.split('-').map(Number);
    return new Date(year, month - 1, day).getDay() === 6;
};

const isSenimo = (store) => (store?.nazev || '').trim() === 'Senimo';
const isGlobus = (store) => {
    const name = (store?.nazev || '').trim().toLowerCase();
    return name === 'globus' || name.startsWith('globus ');
};

function VyjezdPanel({ month, stores, user }) {
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [info, setInfo] = useState('');
    const [kapacity, setKapacity] = useState([]);
    const [canManageKapacitu, setCanManageKapacitu] = useState(false);
    const [novyDen, setNovyDen] = useState('');

    const canManageKapacituLocal = useMemo(() => {
        if (user?.role === 'ADMIN') return true;
        if (user?.role !== 'VEDOUCI') return false;
        return stores.some(
            (store) => isGlobus(store) && Number(store.vedouci_user_id) === Number(user.id),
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

    const loadKapacity = useCallback(async () => {
        if (!canManageKapacituLocal) {
            setKapacity([]);
            setCanManageKapacitu(false);
            return;
        }
        try {
            const payload = await shiftsAPI.listServisZauceniKapacity(month);
            setKapacity(payload.polozky || []);
            setCanManageKapacitu(Boolean(payload.muze_spravovat));
        } catch {
            setKapacity([]);
            setCanManageKapacitu(false);
        }
    }, [month, canManageKapacituLocal]);

    useEffect(() => {
        load();
    }, [load]);

    useEffect(() => {
        loadKapacity();
    }, [loadKapacity]);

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
        if (!novyDen) return;
        setBusy(true);
        setError('');
        setInfo('');
        try {
            const payload = await shiftsAPI.createServisZauceniKapacita({ datum: novyDen, kapacita: 1 });
            setKapacity(payload.polozky || []);
            setNovyDen('');
            setInfo('Kapacita zaučování přidána.');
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
            await loadKapacity();
            setInfo('Kapacita zrušena.');
        } catch (err) {
            setError(err?.response?.data?.error || 'Kapacitu se nepodařilo zrušit.');
        } finally {
            setBusy(false);
        }
    };

    if (loading) {
        return <p className="vyjezd-panel__status">Načítám návrhy…</p>;
    }

    const skupiny = data?.skupiny || [];
    const bez = data?.bez_navrhu || [];
    const jeProsinec = String(month || '').endsWith('-12');
    const maNavrh = skupiny.some((skupina) => skupina.polozky.some((row) => row.stav === 'navrh'));

    return (
        <div className="vyjezd-panel">
            <p className="vyjezd-panel__lead">
                {jeProsinec ? 'Prosinec: jeden výjezd na prodejce. ' : 'Dva výjezdy na prodejce. '}
                Vsetín jezdí na Přerov a Zlín, Zlín na Vsetín a Přerov,
                Globus, Senimo, Šternberk a Přerov mezi sebou. Senimo v sobotu nejde vybrat.
                Ručně lze zvolit i jinou prodejnu.
                Kdo nedělá servis nebo se zaučuje, může místo klasického výjezdu zablokovat
                termín zaučování na servisu Globus.
            </p>
            {error && <div className="vyjezd-panel__error" role="alert">{error}</div>}
            {info && <p className="vyjezd-panel__info">{info}</p>}

            {canManageKapacitu && (
                <section className="vyjezd-card vyjezd-card--kapacita">
                    <header className="vyjezd-card__head">
                        <strong>Kapacita zaučování servis Globus</strong>
                        <span>Volné dny pro zaučení</span>
                    </header>
                    <div className="vyjezd-kapacita__add">
                        <input
                            type="date"
                            value={novyDen}
                            min={`${month}-01`}
                            max={`${month}-31`}
                            disabled={busy}
                            aria-label="Den kapacity zaučování"
                            onChange={(event) => setNovyDen(event.target.value)}
                        />
                        <button
                            type="button"
                            className="btn-secondary"
                            onClick={pridejKapacitu}
                            disabled={busy || !novyDen}
                        >
                            Přidat den
                        </button>
                    </div>
                    {kapacity.length === 0 ? (
                        <p className="vyjezd-panel__status">V tomto měsíci zatím není žádný volný den.</p>
                    ) : (
                        kapacity.map((row) => (
                            <div key={row.id} className="vyjezd-kapacita__row">
                                <span className="vyjezd-kapacita__datum">{row.datum}</span>
                                <span>
                                    {row.obsazeno}/{row.kapacita}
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
                </section>
            )}

            <div className="vyjezd-panel__actions">
                <button type="button" className="btn-secondary" onClick={navrhni} disabled={busy}>
                    Navrhnout chybějící
                </button>
                <button type="button" className="btn-submit" onClick={potvrdit} disabled={busy || !maNavrh}>
                    Založit směny
                </button>
            </div>
            {skupiny.length === 0 && (
                <p className="vyjezd-panel__status">V tomto měsíci zatím není žádný návrh.</p>
            )}
            {skupiny.map((skupina) => (
                <section key={skupina.user_id} className="vyjezd-card">
                    <header className="vyjezd-card__head">
                        <strong>{skupina.jmeno}</strong>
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
                                    <span className="vyjezd-row__servis">Servis Globus</span>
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
            {bez.length > 0 && (
                <p className="vyjezd-panel__missing">
                    {jeProsinec ? 'Bez návrhu' : 'Bez dvou návrhů'}: {bez.map((row) => row.jmeno).join(', ')}.
                </p>
            )}
        </div>
    );
}

export default VyjezdPanel;
