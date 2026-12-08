import React, { useCallback, useState } from 'react';
import { financeAPI } from '../../services/api';
import './FinanceKontrolaPanel.css';

const predchoziMesic = () => {
    const dnes = new Date();
    const den = new Date(dnes.getFullYear(), dnes.getMonth() - 1, 1);
    return { rok: den.getFullYear(), mesic: den.getMonth() + 1 };
};

const FinancePrekontacePanel = () => {
    const vychozi = predchoziMesic();
    const [rok, setRok] = useState(vychozi.rok);
    const [mesic, setMesic] = useState(vychozi.mesic);
    const [items, setItems] = useState([]);
    const [souhrn, setSouhrn] = useState(null);
    const [nahled, setNahled] = useState(null);
    const [flexiId, setFlexiId] = useState('');
    const [error, setError] = useState('');
    const [message, setMessage] = useState('');
    const [loading, setLoading] = useState(false);

    const load = useCallback(async (shadow = false) => {
        setLoading(true);
        setError('');
        setMessage('');
        setNahled(null);
        try {
            const data = await financeAPI.getUcetniPrekontace({
                rok,
                mesic,
                limit: 40,
                ...(shadow ? { shadow: 1 } : {}),
            });
            setItems(Array.isArray(data.items) ? data.items : []);
            setSouhrn(shadow ? (data.souhrn || null) : null);
            if (shadow) {
                const s = data.souhrn || {};
                setMessage(
                    `Shadow (nic nezapsáno): hotovo ${s.uz_hotovo || 0}, lze ${s.lze_zapsat || 0}, `
                    + `více ${s.vice_shod || 0}, nenalezeno ${s.nenalezeno || 0}`,
                );
            }
        } catch (e) {
            setError(e.response?.data?.error || e.message || 'Načtení selhalo');
        } finally {
            setLoading(false);
        }
    }, [rok, mesic]);

    const openNahled = async (id) => {
        setLoading(true);
        setError('');
        setMessage('');
        setFlexiId('');
        try {
            const data = await financeAPI.getUcetniPrekontaceNahled(id);
            setNahled(data);
            const matched = data?.flexi?.matched;
            if (matched?.id) setFlexiId(String(matched.id));
        } catch (e) {
            setError(e.response?.data?.error || e.message || 'Náhled selhal');
        } finally {
            setLoading(false);
        }
    };

    const apply = async () => {
        if (!nahled?.polozka_id) return;
        if (!window.confirm(
            'Zapsat protiúčet do Flexi na vybraný existující pohyb? Nový doklad se nezakládá.',
        )) return;
        setLoading(true);
        setError('');
        setMessage('');
        try {
            const data = await financeAPI.applyUcetniPrekontace(nahled.polozka_id, {
                confirm: true,
                flexi_id: flexiId,
            });
            setMessage(data.duvod || `Zapsáno Flexi ${data.flexi_id}`);
            setNahled(data);
            await load(true);
        } catch (e) {
            setError(e.response?.data?.error || e.message || 'Zápis selhal');
        } finally {
            setLoading(false);
        }
    };

    return (
        <section className="finance-panel finance-uzaverka">
            <p className="finance-panel__intro">
                Předkontace banky a pokladny z manuálu. Nejdřív náhled (čtení Flexi),
                zápis jen na existující neúplný pohyb po potvrzení. Hotové účty se nemění.
            </p>
            <div className="finance-uzaverka-form">
                <label>
                    Rok
                    <input type="number" value={rok} onChange={(e) => setRok(e.target.value)} />
                </label>
                <label>
                    Měsíc
                    <input type="number" min="1" max="12" value={mesic} onChange={(e) => setMesic(e.target.value)} />
                </label>
                <button type="button" onClick={() => load(false)} disabled={loading}>Načíst návrhy</button>
                <button type="button" className="finance-btn-primary" onClick={() => load(true)} disabled={loading}>
                    Shadow test (jen čtení)
                </button>
            </div>
            {error && <p className="finance-error">{error}</p>}
            {message && <p className="finance-message">{message}</p>}
            {souhrn && (
                <p className="muted">
                    Checklist: hotovo {souhrn.uz_hotovo || 0}, lze zapsat {souhrn.lze_zapsat || 0},
                    více shod {souhrn.vice_shod || 0}, nenalezeno {souhrn.nenalezeno || 0}
                </p>
            )}
            {loading && <p>Načítám…</p>}
            {!loading && items.length === 0 && <p className="finance-empty">Žádný návrh u neúplných pohybů.</p>}
            <ul className="finance-uzaverka-list">
                {items.map((row) => (
                    <li key={row.polozka_id}>
                        {row.shadow?.stav ? `[${row.shadow.stav}] ` : ''}
                        #{row.polozka_id} {row.datum} {row.zdroj} {row.castka}
                        {' → '}
                        <strong>{row.navrh?.proti_ucet}</strong>
                        {' '}
                        ({row.navrh?.kod}) {row.popis}
                        {row.shadow?.lze_apply ? ' ← LZE APPLY' : ''}
                        {' '}
                        <button type="button" className="secondary" onClick={() => openNahled(row.polozka_id)}>
                            Náhled
                        </button>
                    </li>
                ))}
            </ul>
            {nahled && (
                <div className="finance-kontrola-card">
                    <h3>Náhled #{nahled.polozka_id}</h3>
                    <p>{nahled.navrh?.duvod}</p>
                    <p>
                        Návrh: {nahled.navrh?.popis} → {nahled.navrh?.proti_ucet}
                        {nahled.navrh?.clen_dph ? `, DPH ${nahled.navrh.clen_dph}` : ''}
                    </p>
                    <p>{nahled.flexi?.duvod || nahled.flexi?.error || ''}</p>
                    {(nahled.flexi?.candidates || []).length > 0 && (
                        <ul className="finance-uzaverka-list">
                            {nahled.flexi.candidates.map((c) => (
                                <li key={c.id}>
                                    Flexi {c.id} / {c.kod} protiUcet={c.protiUcet || '–'} {c.popis}
                                    {' '}
                                    <button type="button" className="secondary" onClick={() => setFlexiId(String(c.id))}>
                                        Vybrat
                                    </button>
                                </li>
                            ))}
                        </ul>
                    )}
                    <div className="finance-uzaverka-form">
                        <label>
                            Flexi id
                            <input value={flexiId} onChange={(e) => setFlexiId(e.target.value)} />
                        </label>
                        <button
                            type="button"
                            className="finance-btn-primary"
                            disabled={loading || nahled.flexi?.uz_hotovo}
                            onClick={apply}
                        >
                            Zapsat protiúčet
                        </button>
                    </div>
                </div>
            )}
        </section>
    );
};

export default FinancePrekontacePanel;
