import React, { useState, useEffect, useCallback, useRef } from 'react';
import { formatPoints, formatNumber } from '../../utils/formatBody';
import { dispatchAdminAdjustmentSaved } from './adminAdjustmentSync';
import './VacationPanel.css';

const MONTH_NAMES = [
    'Leden', 'Únor', 'Březen', 'Duben', 'Květen', 'Červen',
    'Červenec', 'Srpen', 'Září', 'Říjen', 'Listopad', 'Prosinec',
];

const CACHE_PREFIX = 'vacation-overview-v10';
const CURRENT_YEAR_STALE_MS = 5 * 60 * 1000;
const memoryCache = new Map();

function cacheKey(rok) {
    return `${CACHE_PREFIX}:${rok}`;
}

function readCache(rok) {
    const mem = memoryCache.get(rok);
    if (mem) return mem;
    try {
        const raw = sessionStorage.getItem(cacheKey(rok));
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        memoryCache.set(rok, parsed);
        return parsed;
    } catch {
        return null;
    }
}

function writeCache(rok, payload) {
    const entry = { ...payload, fetchedAt: Date.now() };
    memoryCache.set(rok, entry);
    try {
        sessionStorage.setItem(cacheKey(rok), JSON.stringify(entry));
    } catch {
        // sessionStorage plné – modulová cache stačí
    }
}

function applyOverviewPayload(data, setEligible, setMessage, setUsers, setExpandedId) {
    setEligible(data.eligible !== false);
    setMessage(data.message || '');
    const list = data.users || [];
    setUsers(list);
    if (list.length === 1) {
        setExpandedId(list[0].user_id);
    }
}

function needsBackgroundRefresh(rok, cached, now = new Date()) {
    if (!cached) return true;
    const currentYear = now.getFullYear();
    // Uzavřené roky se nemění – stačí cache ze session.
    if (rok < currentYear) return false;
    if (rok > currentYear) return true;
    // Běžící rok: na pozadí max. jednou za 5 min (hlavička + měsíční tabulka z API).
    return Date.now() - (cached.fetchedAt || 0) > CURRENT_YEAR_STALE_MS;
}

function clearVacationCache(rok) {
    memoryCache.delete(rok);
    try {
        sessionStorage.removeItem(cacheKey(rok));
    } catch {
        // sessionStorage plné
    }
}

const AUDIT_FIELD_LABELS = {
    fond_extra_h: 'Navýšení fondu',
    korekce_cerpano_h: 'Korekce čerpání',
    odpracovano_h: 'Odpracováno',
    fixni_body: 'Fixní body',
};

function formatAuditValue(pole, value) {
    if (value == null || value === '') return '—';
    if (pole === 'fixni_body') return formatPoints(value);
    return `${formatNumber(value)} h`;
}

function formatAuditEntryTitle(entry) {
    if (entry.typ === 'dovolena') return 'Korekce dovolené';
    const akce = { create: 'Nový měsíc', update: 'Úprava měsíce', delete: 'Smazání měsíce' };
    const mesicLabel = entry.mesic ? MONTH_NAMES[entry.mesic - 1] : '';
    return `Průměr – ${akce[entry.akce] || entry.akce} ${mesicLabel} ${entry.rok || ''}`.trim();
}

function VacationAdminSection({ row, rok, onSaved, onUserUpdated }) {
    const [fondExtra, setFondExtra] = useState(row.fond_extra_h ?? '');
    const [korekce, setKorekce] = useState(row.korekce_cerpano_h ?? '');
    const [poznamka, setPoznamka] = useState('');
    const [saving, setSaving] = useState(false);
    const [adminError, setAdminError] = useState('');
    const [overrides, setOverrides] = useState([]);
    const [auditEntries, setAuditEntries] = useState([]);
    const [auditLoading, setAuditLoading] = useState(false);
    const [newOverride, setNewOverride] = useState({
        mesic: '',
        odpracovano_h: '',
        fixni_body: '',
        poznamka: '',
    });

    const loadOverrides = useCallback(async () => {
        try {
            const res = await fetch(
                `/api/shifts/prumer-overrides/?user_id=${row.user_id}&rok=${rok}`,
                { credentials: 'include' },
            );
            if (res.ok) {
                const data = await res.json();
                setOverrides(data.overrides || []);
            }
        } catch {
            setOverrides([]);
        }
    }, [row.user_id, rok]);

    const loadAudit = useCallback(async () => {
        setAuditLoading(true);
        try {
            const res = await fetch(
                `/api/shifts/admin-adjustment-audit/?user_id=${row.user_id}`,
                { credentials: 'include' },
            );
            if (res.ok) {
                const data = await res.json();
                setAuditEntries(data.entries || []);
            }
        } catch {
            setAuditEntries([]);
        } finally {
            setAuditLoading(false);
        }
    }, [row.user_id]);

    useEffect(() => {
        setFondExtra(row.fond_extra_h ?? '');
        setKorekce(row.korekce_cerpano_h ?? '');
    }, [row.fond_extra_h, row.korekce_cerpano_h, row.user_id]);

    useEffect(() => {
        loadOverrides();
        loadAudit();
    }, [loadOverrides, loadAudit]);

    const applySaveResult = async (data, { mesic } = {}) => {
        if (data.overview) {
            onUserUpdated?.(data.overview);
        }
        dispatchAdminAdjustmentSaved({ rok, mesic });
        await loadAudit();
        onSaved();
    };

    const saveCorrections = async () => {
        setSaving(true);
        setAdminError('');
        try {
            const res = await fetch(`/api/shifts/vacation-corrections/${row.user_id}/`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    dovolena_fond_extra_h: fondExtra === '' ? null : fondExtra,
                    dovolena_korekce_cerpano_h: korekce === '' ? null : korekce,
                    poznamka,
                }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || 'Uložení korekce selhalo');
            setPoznamka('');
            await applySaveResult(data);
        } catch (e) {
            setAdminError(e.message);
        } finally {
            setSaving(false);
        }
    };

    const saveOverride = async () => {
        const mesicNum = Number(newOverride.mesic);
        setSaving(true);
        setAdminError('');
        try {
            const res = await fetch('/api/shifts/prumer-overrides/', {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    user_id: row.user_id,
                    rok,
                    mesic: mesicNum,
                    odpracovano_h: newOverride.odpracovano_h,
                    fixni_body: newOverride.fixni_body || null,
                    poznamka: newOverride.poznamka,
                }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || 'Uložení hodin selhalo');
            setNewOverride({ mesic: '', odpracovano_h: '', fixni_body: '', poznamka: '' });
            await loadOverrides();
            await applySaveResult(data, { mesic: mesicNum });
        } catch (e) {
            setAdminError(e.message);
        } finally {
            setSaving(false);
        }
    };

    const deleteOverride = async (id) => {
        const target = overrides.find((o) => o.id === id);
        setSaving(true);
        setAdminError('');
        try {
            const res = await fetch(`/api/shifts/prumer-overrides/${id}/`, {
                method: 'DELETE',
                credentials: 'include',
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                throw new Error(data.error || 'Smazání selhalo');
            }
            await loadOverrides();
            await applySaveResult(data, { mesic: target?.mesic });
        } catch (e) {
            setAdminError(e.message);
        } finally {
            setSaving(false);
        }
    };

    return (
        <div className="vacation-admin-section">
            <h4>Admin – korekce dovolené</h4>
            <div className="vacation-admin-grid">
                <label>
                    Navýšení fondu (h)
                    <input
                        type="number"
                        step="0.5"
                        value={fondExtra}
                        onChange={(e) => setFondExtra(e.target.value)}
                    />
                </label>
                <label>
                    Korekce čerpání (h)
                    <input
                        type="number"
                        step="0.5"
                        value={korekce}
                        onChange={(e) => setKorekce(e.target.value)}
                    />
                </label>
                <label className="vacation-admin-note">
                    Důvod změny
                    <input
                        type="text"
                        value={poznamka}
                        onChange={(e) => setPoznamka(e.target.value)}
                        placeholder="Pro audit log"
                    />
                </label>
                <button type="button" className="vacation-admin-save" onClick={saveCorrections} disabled={saving}>
                    Uložit korekci
                </button>
            </div>

            <h4>Admin – ruční hodiny pro průměr mzdy</h4>
            <div className="vacation-admin-grid">
                <label>
                    Měsíc
                    <select
                        value={newOverride.mesic}
                        onChange={(e) => setNewOverride((p) => ({ ...p, mesic: e.target.value }))}
                    >
                        <option value="">—</option>
                        {MONTH_NAMES.map((name, i) => (
                            <option key={name} value={i + 1}>{name}</option>
                        ))}
                    </select>
                </label>
                <label>
                    Odpracováno (h)
                    <input
                        type="number"
                        step="0.5"
                        value={newOverride.odpracovano_h}
                        onChange={(e) => setNewOverride((p) => ({ ...p, odpracovano_h: e.target.value }))}
                    />
                </label>
                <label>
                    Fixní body (volitelné)
                    <input
                        type="number"
                        step="1"
                        value={newOverride.fixni_body}
                        onChange={(e) => setNewOverride((p) => ({ ...p, fixni_body: e.target.value }))}
                    />
                </label>
                <button type="button" className="vacation-admin-save" onClick={saveOverride} disabled={saving}>
                    Přidat / přepsat měsíc
                </button>
            </div>

            {overrides.length > 0 && (
                <ul className="vacation-override-list">
                    {overrides.map((o) => (
                        <li key={o.id}>
                            {MONTH_NAMES[o.mesic - 1]} {o.rok}: {formatNumber(o.odpracovano_h)} h
                            {o.fixni_body != null ? `, fix ${formatPoints(o.fixni_body)}` : ''}
                            <button type="button" onClick={() => deleteOverride(o.id)} disabled={saving}>
                                Smazat
                            </button>
                        </li>
                    ))}
                </ul>
            )}

            {adminError && <p className="vacation-admin-error">{adminError}</p>}

            <h4>Historie změn</h4>
            {auditLoading && auditEntries.length === 0 && (
                <p className="vacation-audit-loading">Načítám historii…</p>
            )}
            {!auditLoading && auditEntries.length === 0 && (
                <p className="vacation-audit-empty">Zatím žádné záznamy.</p>
            )}
            {auditEntries.length > 0 && (
                <ul className="vacation-audit-list">
                    {auditEntries.map((entry) => (
                        <li key={`${entry.typ}-${entry.id}`} className="vacation-audit-item">
                            <div className="vacation-audit-head">
                                <strong>{formatAuditEntryTitle(entry)}</strong>
                                <span className="vacation-audit-meta">
                                    {entry.vytvoreno
                                        ? new Date(entry.vytvoreno).toLocaleString('cs-CZ')
                                        : ''}
                                    {entry.zmenil_jmeno ? ` · ${entry.zmenil_jmeno}` : ''}
                                </span>
                            </div>
                            <ul className="vacation-audit-changes">
                                {(entry.zmeny || []).map((zmena) => {
                                    if (zmena.pred == null && zmena.po == null) return null;
                                    if (zmena.pred === zmena.po) return null;
                                    return (
                                        <li key={zmena.pole}>
                                            {AUDIT_FIELD_LABELS[zmena.pole] || zmena.pole}:
                                            {' '}
                                            {formatAuditValue(zmena.pole, zmena.pred)}
                                            {' → '}
                                            {formatAuditValue(zmena.pole, zmena.po)}
                                        </li>
                                    );
                                })}
                            </ul>
                            {entry.poznamka ? (
                                <p className="vacation-audit-note">{entry.poznamka}</p>
                            ) : null}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

function VacationPanel({ user }) {
    const [rok, setRok] = useState(() => new Date().getFullYear());
    const [users, setUsers] = useState([]);
    const [eligible, setEligible] = useState(true);
    const [message, setMessage] = useState('');
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [expandedId, setExpandedId] = useState(null);
    const fetchSeq = useRef(0);

    const loadOverview = useCallback(async ({ force = false } = {}) => {
        const seq = ++fetchSeq.current;
        const cached = force ? null : readCache(rok);
        const hasCachedUsers = Boolean(cached?.data?.users?.length);

        if (cached?.data) {
            applyOverviewPayload(cached.data, setEligible, setMessage, setUsers, setExpandedId);
            setLoading(false);
        } else {
            setLoading(true);
        }
        setError('');

        if (!force && !needsBackgroundRefresh(rok, cached)) {
            return;
        }

        try {
            const res = await fetch(`/api/shifts/vacation-overview/?rok=${rok}`, {
                credentials: 'include',
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.error || 'Chyba při načítání dovolené');
            }
            const data = await res.json();
            if (seq !== fetchSeq.current) return;

            const merged = { ...data, users: data.users || [] };

            writeCache(rok, { data: merged });
            applyOverviewPayload(merged, setEligible, setMessage, setUsers, setExpandedId);
        } catch (e) {
            if (seq !== fetchSeq.current) return;
            if (!hasCachedUsers) {
                setError(e.message);
                setUsers([]);
            }
        } finally {
            if (seq === fetchSeq.current) {
                setLoading(false);
            }
        }
    }, [rok]);

    useEffect(() => {
        loadOverview();
    }, [loadOverview]);

    const handleYearChange = (delta) => {
        setRok((y) => y + delta);
    };

    const patchUserOverview = useCallback((overview) => {
        if (!overview?.user_id) return;
        setUsers((prev) => prev.map((u) => (
            u.user_id === overview.user_id ? { ...u, ...overview } : u
        )));
        const cached = readCache(rok);
        if (cached?.data?.users) {
            const nextUsers = cached.data.users.map((u) => (
                u.user_id === overview.user_id ? { ...u, ...overview } : u
            ));
            writeCache(rok, { data: { ...cached.data, users: nextUsers } });
        }
    }, [rok]);

    const reloadOverview = useCallback(() => {
        clearVacationCache(rok);
        return loadOverview({ force: true });
    }, [rok, loadOverview]);

    const isAdmin = user?.role === 'ADMIN';

    const renderUserCard = (row) => {
        const isOpen = expandedId === row.user_id;
        const mesice = row.mesice || [];
        const celkemCerpano = mesice.reduce((s, m) => s + (Number(m.cerpano_h) || 0), 0);

        return (
            <div key={row.user_id} className="vacation-user-card">
                <button
                    type="button"
                    className={`vacation-user-header${isOpen ? ' open' : ''}`}
                    onClick={() => setExpandedId(isOpen ? null : row.user_id)}
                    aria-expanded={isOpen}
                >
                    <span className="vacation-user-name">{row.jmeno}</span>
                    <span className="vacation-user-summary">
                        zbývá <strong>{formatNumber(row.zbyva_h)} h</strong>
                        {' '}/ fond {formatNumber(row.fond_h)} h
                    </span>
                    <span className="vacation-expand-icon">{isOpen ? '▼' : '▶'}</span>
                </button>

                {isOpen && (
                    <div className="vacation-user-body">
                        <div className="vacation-stats-grid">
                            <div className="vacation-stat">
                                <div className="vacation-stat-value">{formatNumber(row.fond_h)} h</div>
                                <div className="vacation-stat-label">Roční fond</div>
                            </div>
                            <div className="vacation-stat">
                                <div className="vacation-stat-value">{formatNumber(row.cerpano_h)} h</div>
                                <div className="vacation-stat-label">Čerpáno celkem</div>
                            </div>
                            <div className="vacation-stat">
                                <div className="vacation-stat-value">{formatNumber(row.zbyva_h)} h</div>
                                <div className="vacation-stat-label">Zbývá</div>
                            </div>
                            <div className="vacation-stat highlight">
                                <div className="vacation-stat-value">
                                    {formatPoints(row.dovolena_sazba_h)}/h
                                </div>
                                <div className="vacation-stat-label">
                                    Sazba dovolené (výplata / h)
                                </div>
                            </div>
                        </div>

                        {(row.fond_extra_h > 0 || row.korekce_cerpano_h > 0 || row.cerpano_smeny_h > 0 || row.odeceno_deficit_h > 0 || row.prevod_h > 0) && (
                            <div className="vacation-meta">
                                {row.fond_extra_h > 0 && (
                                    <span>Navýšení fondu: <strong>{formatNumber(row.fond_extra_h)} h</strong></span>
                                )}
                                {row.cerpano_smeny_h > 0 && (
                                    <span>Směny dovolené: <strong>{formatNumber(row.cerpano_smeny_h)} h</strong></span>
                                )}
                                {row.odeceno_deficit_h > 0 && (
                                    <span>Deficit fondu: <strong>{formatNumber(row.odeceno_deficit_h)} h</strong></span>
                                )}
                                {row.korekce_cerpano_h ? (
                                    <span>Korekce (sync): <strong>{formatNumber(row.korekce_cerpano_h)} h</strong></span>
                                ) : null}
                                {row.prevod_h > 0 && (
                                    <span>Převod z minulého roku: <strong>{formatNumber(row.prevod_h)} h</strong></span>
                                )}
                            </div>
                        )}

                        <p className="vacation-rate-hint">
                            Průměr mzdy (jako ve výplatě, včetně přesčasu, bez dopravného a dýška) za minulé kalendářní čtvrtletí (k {row.prumer_mesice || `${rok}`}):
                            {' '}<strong>{formatPoints(row.prumer_fixni_h)} bodů/h</strong>
                            {' '}→ výplata dovolené {formatPoints(row.dovolena_sazba_h)} bodů/h
                        </p>

                        {row.prumer_detail?.mesice?.length > 0 && (
                            <div className="vacation-table-wrap">
                                <table className="vacation-table vacation-table--prumer">
                                    <thead>
                                        <tr>
                                            <th>Měsíc (průměr)</th>
                                            <th>Odpracováno</th>
                                            <th>Základ</th>
                                            <th>Přesčas</th>
                                            <th>Provize</th>
                                            <th>Položky</th>
                                            <th>Odměna</th>
                                            <th>Srážky</th>
                                            <th>Sazba</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {row.prumer_detail.mesice.map((pm) => (
                                            <tr key={`${pm.rok}-${pm.mesic}`}>
                                                <td>{MONTH_NAMES[pm.mesic - 1]} {pm.rok}</td>
                                                <td>{formatNumber(pm.odpracovano_h)} h</td>
                                                <td>{formatPoints(pm.zaklad_body ?? pm.fixni_body)}</td>
                                                <td>{formatPoints(pm.prescas_body || 0)}</td>
                                                <td>{formatPoints(pm.provize_body || 0)}</td>
                                                <td>{formatPoints(pm.pol_dok_odmena_body || 0)}</td>
                                                <td>{formatPoints(pm.odmena_mesic_body || 0)}</td>
                                                <td>
                                                    {pm.penalizace_srazka_body > 0 && (
                                                        <span title="Srážky z provize">
                                                            −{formatPoints(pm.penalizace_srazka_body)}
                                                        </span>
                                                    )}
                                                    {!pm.penalizace_srazka_body && '—'}
                                                </td>
                                                <td>{formatPoints(pm.sazba_h)}/h</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                    <tfoot>
                                        <tr>
                                            <td>Celkem / průměr</td>
                                            <td>{formatNumber(row.prumer_detail.celkem_h)} h</td>
                                            <td>{formatPoints(row.prumer_detail.celkem_fixni)}</td>
                                            <td>{formatPoints(row.prumer_detail.celkem_prescas || 0)}</td>
                                            <td>{formatPoints(row.prumer_detail.celkem_provize || 0)}</td>
                                            <td>{formatPoints(row.prumer_detail.celkem_pol_dok || 0)}</td>
                                            <td>{formatPoints(row.prumer_detail.celkem_odmena || 0)}</td>
                                            <td>
                                                {row.prumer_detail.celkem_penalizace > 0 ? (
                                                    <span>−{formatPoints(row.prumer_detail.celkem_penalizace)}</span>
                                                ) : '—'}
                                            </td>
                                            <td><strong>{formatPoints(row.prumer_detail.prumer_fixni_h)}/h</strong></td>
                                        </tr>
                                    </tfoot>
                                </table>
                            </div>
                        )}

                        <div className="vacation-table-wrap">
                            <table className="vacation-table">
                                <thead>
                                    <tr>
                                        <th>Měsíc</th>
                                        <th>Směny dovolené</th>
                                        <th>Deficit fondu</th>
                                        <th>Čerpáno celkem</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {mesice.map((m) => (
                                        <tr key={m.mesic} className={m.cerpano_h > 0 ? 'has-usage' : ''}>
                                            <td>{MONTH_NAMES[m.mesic - 1]}</td>
                                            <td>{formatNumber(m.dovolena_smeny_h)} h</td>
                                            <td>
                                                {m.deficit_h > 0 && formatNumber(m.deficit_h)}
                                                {m.deficit_predikce_h > 0 && (
                                                    <span className="vacation-pending" title="Po skončení měsíce">
                                                        {formatNumber(m.deficit_predikce_h)} h*
                                                    </span>
                                                )}
                                                {!m.deficit_h && !m.deficit_predikce_h && '—'}
                                            </td>
                                            <td><strong>{formatNumber(m.cerpano_h)} h</strong></td>
                                        </tr>
                                    ))}
                                </tbody>
                                <tfoot>
                                    <tr>
                                        <td colSpan={3}>Součet čerpání v roce</td>
                                        <td><strong>{formatNumber(celkemCerpano)} h</strong></td>
                                    </tr>
                                </tfoot>
                            </table>
                        </div>
                        {mesice.some((m) => m.deficit_predikce_h > 0) && (
                            <p className="vacation-footnote">
                                * Předpokládaný deficit – po skončení měsíce se čerpá max(deficit, směny dovolené)
                            </p>
                        )}
                        <p className="vacation-footnote">
                            Čerpání = větší z deficitu měsíčního fondu a označených směn dovolené
                            (označená dovolená i bez deficitu / nad fond hodin).
                        </p>

                        {isAdmin && (
                            <VacationAdminSection
                                row={row}
                                rok={rok}
                                onSaved={reloadOverview}
                                onUserUpdated={patchUserOverview}
                            />
                        )}
                    </div>
                )}
            </div>
        );
    };

    if (loading && users.length === 0) {
        return <div className="vacation-panel loading">Načítání dovolené…</div>;
    }

    return (
        <div className="vacation-panel">
            <div className="vacation-header">
                <div className="year-navigation">
                    <button type="button" onClick={() => handleYearChange(-1)} title="Předchozí rok">
                        ◀
                    </button>
                    <h3>{rok}</h3>
                    <button type="button" onClick={() => handleYearChange(1)} title="Následující rok">
                        ▶
                    </button>
                </div>
            </div>

            {error && <div className="error-message">{error}</div>}

            {!eligible && (
                <p className="vacation-ineligible">{message || 'Fond dovolené se nevztahuje na tuto roli.'}</p>
            )}

            {eligible && users.length === 0 && !loading && (
                <p className="vacation-empty">Žádní zaměstnanci s nárokem na dovolenou.</p>
            )}

            <div className="vacation-users">
                {users.map(renderUserCard)}
            </div>
        </div>
    );
}

export default VacationPanel;
