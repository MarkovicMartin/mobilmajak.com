import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { financeAPI } from '../../services/api';
import './FinanceExtractOprava.css';

const POLE_OPTIONS = [
    { value: 'dph_castka', label: 'DPH' },
    { value: 'castka_bez_dph', label: 'Základ bez DPH' },
    { value: 'castka_celkem', label: 'Celkem' },
    { value: 'cislo_faktury', label: 'Číslo faktury' },
    { value: 'vs', label: 'VS' },
    { value: 'datum_vystaveni', label: 'Datum vystavení' },
];

const FinanceExtractOprava = ({ doklad, onClose, onSaved }) => {
    const [page, setPage] = useState(1);
    const [pages, setPages] = useState(1);
    const [pole, setPole] = useState('dph_castka');
    const [imgUrl, setImgUrl] = useState('');
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState('');
    const [message, setMessage] = useState('');
    const [sablony, setSablony] = useState([]);
    const [box, setBox] = useState(null);
    const [draft, setDraft] = useState(null);
    const [hodnota, setHodnota] = useState('');
    const imgRef = useRef(null);
    const stageRef = useRef(null);
    const dragRef = useRef(null);

    const loadMeta = useCallback(async () => {
        try {
            const meta = await financeAPI.getDokladNahledMeta(doklad.id);
            setPages(Math.max(1, Number(meta?.pages) || 1));
        } catch {
            setPages(1);
        }
    }, [doklad.id]);

    const loadSablony = useCallback(async () => {
        try {
            const rows = await financeAPI.getDokladExtractSablony(doklad.id);
            setSablony(Array.isArray(rows) ? rows : []);
        } catch {
            setSablony([]);
        }
    }, [doklad.id]);

    useEffect(() => {
        loadMeta();
        loadSablony();
    }, [loadMeta, loadSablony]);

    useEffect(() => {
        let cancelled = false;
        let objectUrl = '';
        setLoading(true);
        setError('');
        setBox(null);
        setDraft(null);
        dragRef.current = null;
        (async () => {
            try {
                objectUrl = await financeAPI.getDokladNahledUrl(doklad.id, page);
                if (!cancelled) setImgUrl(objectUrl);
            } catch (e) {
                if (!cancelled) {
                    setError(e.response?.data?.error || e.message || 'Náhled se nepodařilo načíst');
                    setImgUrl('');
                }
            } finally {
                if (!cancelled) setLoading(false);
            }
        })();
        return () => {
            cancelled = true;
            if (objectUrl) URL.revokeObjectURL(objectUrl);
        };
    }, [doklad.id, page]);

    useEffect(() => {
        const prev = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        return () => {
            document.body.style.overflow = prev;
        };
    }, []);

    const relPoint = (event) => {
        const stage = stageRef.current;
        if (!stage) return null;
        const rect = stage.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return null;
        const x = (event.clientX - rect.left) / rect.width;
        const y = (event.clientY - rect.top) / rect.height;
        return {
            x: Math.min(1, Math.max(0, x)),
            y: Math.min(1, Math.max(0, y)),
        };
    };

    const onPointerDown = (event) => {
        if (event.button !== 0) return;
        const p = relPoint(event);
        if (!p) return;
        event.preventDefault();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        const next = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
        dragRef.current = next;
        setDraft(next);
        setBox(null);
        setMessage('');
        setError('');
    };

    const onPointerMove = (event) => {
        const drag = dragRef.current;
        if (!drag) return;
        const p = relPoint(event);
        if (!p) return;
        const next = { ...drag, x1: p.x, y1: p.y };
        dragRef.current = next;
        setDraft(next);
    };

    const onPointerUp = (event) => {
        const drag = dragRef.current;
        if (!drag) return;
        try {
            event.currentTarget.releasePointerCapture?.(event.pointerId);
        } catch {
            /* ignore */
        }
        dragRef.current = null;
        const x = Math.min(drag.x0, drag.x1);
        const y = Math.min(drag.y0, drag.y1);
        const w = Math.abs(drag.x1 - drag.x0);
        const h = Math.abs(drag.y1 - drag.y0);
        setDraft(null);
        if (w < 0.008 || h < 0.008) {
            setError('Označte větší oblast.');
            return;
        }
        setBox({ x, y, w, h });
        setError('');
    };

    const activeBox = box || (draft ? {
        x: Math.min(draft.x0, draft.x1),
        y: Math.min(draft.y0, draft.y1),
        w: Math.abs(draft.x1 - draft.x0),
        h: Math.abs(draft.y1 - draft.y0),
    } : null);

    const save = async () => {
        if (!box) {
            setError('Nejdřív označte oblast na faktuře.');
            return;
        }
        setSaving(true);
        setError('');
        setMessage('');
        try {
            const result = await financeAPI.saveDokladExtractOprava(doklad.id, {
                pole,
                strana: page,
                hodnota: hodnota.trim() || undefined,
                ...box,
            });
            setMessage(`Uloženo: ${result.hodnota}`);
            setHodnota('');
            await loadSablony();
            onSaved?.(result);
        } catch (e) {
            setError(e.response?.data?.error || e.message || 'Uložení selhalo');
        } finally {
            setSaving(false);
        }
    };

    const modal = (
        <div className="finance-extract-overlay" role="dialog" aria-modal="true">
            <div className="finance-extract-modal">
                <header className="finance-extract-modal__head">
                    <div>
                        <strong>Oprava vyčítání</strong>
                        <p>
                            {doklad.dodavatel_nazev || 'Dodavatel'} · FA {doklad.cislo_faktury || '–'}
                        </p>
                    </div>
                    <button type="button" className="secondary" onClick={onClose}>Zavřít</button>
                </header>

                <div className="finance-extract-toolbar">
                    <label>
                        Pole
                        <select value={pole} onChange={(e) => setPole(e.target.value)}>
                            {POLE_OPTIONS.map((opt) => (
                                <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                        </select>
                    </label>
                    <label>
                        Hodnota (volitelně)
                        <input
                            type="text"
                            value={hodnota}
                            placeholder="nechte prázdné = OCR z oblasti"
                            onChange={(e) => setHodnota(e.target.value)}
                        />
                    </label>
                    <div className="finance-extract-pages">
                        <button type="button" disabled={page <= 1 || loading} onClick={() => setPage((p) => p - 1)}>←</button>
                        <span>Strana {page} / {pages}</span>
                        <button type="button" disabled={page >= pages || loading} onClick={() => setPage((p) => p + 1)}>→</button>
                    </div>
                    <button type="button" className="finance-btn-primary" disabled={saving || !box} onClick={save}>
                        {saving ? 'Ukládám…' : 'Uložit oblast a hodnotu'}
                    </button>
                </div>

                <p className="finance-extract-hint">
                    Myší táhněte obdélník přes místo na faktuře. Uloží se šablona pro tohoto dodavatele.
                </p>
                {error && <p className="finance-error">{error}</p>}
                {message && <p className="finance-message">{message}</p>}

                <div className="finance-extract-canvas">
                    {loading && <p className="finance-extract-loading">Načítám náhled…</p>}
                    {!loading && imgUrl && (
                        <div
                            className="finance-extract-stage"
                            ref={stageRef}
                            onPointerDown={onPointerDown}
                            onPointerMove={onPointerMove}
                            onPointerUp={onPointerUp}
                            onPointerCancel={onPointerUp}
                        >
                            <img
                                ref={imgRef}
                                src={imgUrl}
                                alt={`FA strana ${page}`}
                                draggable={false}
                            />
                            {activeBox && (
                                <div
                                    className="finance-extract-box"
                                    style={{
                                        left: `${activeBox.x * 100}%`,
                                        top: `${activeBox.y * 100}%`,
                                        width: `${activeBox.w * 100}%`,
                                        height: `${activeBox.h * 100}%`,
                                    }}
                                />
                            )}
                            {sablony.filter((s) => s.strana === page).map((s) => (
                                <div
                                    key={s.id}
                                    className={`finance-extract-box finance-extract-box--saved${s.pole === pole ? ' is-active' : ''}`}
                                    style={{
                                        left: `${s.x * 100}%`,
                                        top: `${s.y * 100}%`,
                                        width: `${s.w * 100}%`,
                                        height: `${s.h * 100}%`,
                                    }}
                                    title={`${s.pole_label}: ${s.hodnota_priklad}`}
                                />
                            ))}
                        </div>
                    )}
                </div>

                {sablony.length > 0 && (
                    <ul className="finance-extract-sablony">
                        {sablony.map((s) => (
                            <li key={s.id}>
                                <button
                                    type="button"
                                    className="secondary"
                                    onClick={() => {
                                        setPole(s.pole);
                                        setPage(s.strana);
                                        setBox({ x: s.x, y: s.y, w: s.w, h: s.h });
                                    }}
                                >
                                    {s.pole_label} · s.{s.strana} · {s.hodnota_priklad || '–'}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </div>
        </div>
    );

    return createPortal(modal, document.body);
};

export default FinanceExtractOprava;
