import React, { useCallback, useEffect, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { PageHeader, Tabs } from '../../components/ui';
import { useAuth } from '../../context/AuthContext';
import { financeAPI, storeAPI } from '../../services/api';
import './FinanceModule.css';
import FinanceDobropisyPanel from './FinanceDobropisyPanel';
import FinanceFakturyPanel from './FinanceFakturyPanel';
import FinancePrehledPanel from './FinancePrehledPanel';
import FinanceUzaverkaPanel from './FinanceUzaverkaPanel';
import FinancePrekontacePanel from './FinancePrekontacePanel';
import FinanceDokladUpload from './FinanceDokladUpload';
import FinanceZdrojFilter from './FinanceZdrojFilter';
import FinancePravidloDialog from './FinancePravidloDialog';
import { kategorieProZarazeni, movementLabel, parseStoreChoices, storeLabel, zdrojMeta } from './financeUtils';

const formatCurrency = (value) => {
    const n = Number(value) || 0;
    return new Intl.NumberFormat('cs-CZ', {
        style: 'currency',
        currency: 'CZK',
        minimumFractionDigits: 0,
        maximumFractionDigits: 0,
    }).format(Math.round(n));
};

const MANUAL_PREVIEW = 10;

const DPH_BADGE_LABELS = {
    ceka_na_fakturu: 'čeká na fakturu',
    sparovano: 'spárováno',
    bez_dph: 'bez DPH',
};

const FINANCE_TABS = [
    { id: 'faktury', label: 'Faktury', to: '/finance', end: true },
    { id: 'platby', label: 'Platby', to: '/finance/platby' },
    { id: 'ucetni', label: 'Účetní', to: '/finance/ucetni' },
];

const PLATBY_TABS = [
    { id: 'k-zarazeni', label: 'K zařazení', to: '/finance/platby', end: true },
    { id: 'prehled', label: 'Přehled', to: '/finance/platby/prehled' },
    { id: 'manual', label: 'Ruční náklad', to: '/finance/platby/manual' },
    { id: 'pravidla', label: 'Pravidla', to: '/finance/platby/pravidla' },
    { id: 'kategorie', label: 'Kategorie', to: '/finance/platby/kategorie' },
];

const UCETNI_TABS = [
    { id: 'uzaverka', label: 'Uzávěrka', to: '/finance/ucetni', end: true },
    { id: 'prekontace', label: 'Předkontace', to: '/finance/ucetni/prekontace' },
    { id: 'dobropisy', label: 'Dobropisy', to: '/finance/ucetni/dobropisy' },
];

/** Staré cesty → nové (úklid záložek). */
const LEGACY_REDIRECTS = {
    '/finance/faktury': '/finance',
    '/finance/kontrola': '/finance?filtr=kontrola',
    '/finance/prehled': '/finance/platby/prehled',
    '/finance/manual': '/finance/platby/manual',
    '/finance/pravidla': '/finance/platby/pravidla',
    '/finance/kategorie': '/finance/platby/kategorie',
    '/finance/dobropisy': '/finance/ucetni/dobropisy',
    '/finance/uzaverka': '/finance/ucetni',
};

const tabFromPath = (pathname) => {
    if (pathname.startsWith('/finance/platby')) return 'platby';
    if (pathname.startsWith('/finance/ucetni')) return 'ucetni';
    return 'faktury';
};

const platbySubFromPath = (pathname) => {
    if (pathname.startsWith('/finance/platby/prehled')) return 'prehled';
    if (pathname.startsWith('/finance/platby/manual')) return 'manual';
    if (pathname.startsWith('/finance/platby/pravidla')) return 'pravidla';
    if (pathname.startsWith('/finance/platby/kategorie')) return 'kategorie';
    return 'k-zarazeni';
};

const ucetniSubFromPath = (pathname) => {
    if (pathname.startsWith('/finance/ucetni/dobropisy')) return 'dobropisy';
    if (pathname.startsWith('/finance/ucetni/prekontace')) return 'prekontace';
    return 'uzaverka';
};

const emptyPravidloForm = () => ({
    protiucet: '',
    zprava_obsahuje: '',
    text_shoda: 'obsahuje',
    vs: '',
    kategorie_id: '',
    prodejna_id: '',
    ignorovat: false,
});

const FinanceModule = () => {
    const { isAdmin } = useAuth();
    const admin = isAdmin();
    const location = useLocation();
    const navigate = useNavigate();
    const legacyTo = LEGACY_REDIRECTS[location.pathname];
    const tab = tabFromPath(location.pathname);
    const platbySub = platbySubFromPath(location.pathname);
    const ucetniSub = ucetniSubFromPath(location.pathname);
    const fakturyFiltr = new URLSearchParams(location.search).get('filtr') || 'doplnit';
    const [status, setStatus] = useState(null);
    const [kategorie, setKategorie] = useState([]);
    const [stores, setStores] = useState([]);
    const [nezarazene, setNezarazene] = useState([]);
    const [pravidla, setPravidla] = useState([]);
    const [jenBezFaktury, setJenBezFaktury] = useState(false);
    const [filterZdroj, setFilterZdroj] = useState('');
    const [loading, setLoading] = useState(admin);
    const [error, setError] = useState('');
    const [message, setMessage] = useState('');
    const [applying, setApplying] = useState(false);

    const [manualForm, setManualForm] = useState({
        datum: new Date().toISOString().slice(0, 10),
        castka: '',
        kategorie_id: '',
        prodejna_id: '',
        popis: '',
        poznamka_admin: '',
    });
    const [manualList, setManualList] = useState([]);
    const [manualShowAll, setManualShowAll] = useState(false);

    const [pravidloForm, setPravidloForm] = useState(emptyPravidloForm);
    const [pravidloEditId, setPravidloEditId] = useState(null);
    const [pravidloPreview, setPravidloPreview] = useState(null);
    const [previewLoading, setPreviewLoading] = useState(false);
    const [pravidloDialog, setPravidloDialog] = useState(null);
    const [katEditId, setKatEditId] = useState(null);

    const [katForm, setKatForm] = useState({
        nazev: '',
        parent_id: '',
        typ_dph: 'z_faktury',
        poradi: '0',
    });

    const loadAll = useCallback(async () => {
        setLoading(true);
        setError('');
        try {
            const [st, kat, nz, storeChoices, rules] = await Promise.all([
                financeAPI.getStatus(),
                financeAPI.getKategorie(),
                financeAPI.getNezarazene(jenBezFaktury ? { bez_faktury: '1' } : {}),
                storeAPI.getStoreChoices(),
                financeAPI.getPravidla(),
            ]);
            setStatus(st);
            setKategorie(Array.isArray(kat) ? kat : []);
            setNezarazene(Array.isArray(nz) ? nz : []);
            setPravidla(Array.isArray(rules) ? rules : []);
            setStores(parseStoreChoices(storeChoices));
        } catch (e) {
            setError(e.response?.data?.error || e.message || 'Chyba načítání');
        } finally {
            setLoading(false);
        }
    }, [jenBezFaktury]);

    const loadManual = useCallback(async () => {
        const rows = await financeAPI.getManualNaklady();
        setManualList(Array.isArray(rows) ? rows : []);
    }, []);

    useEffect(() => {
        if (!admin) return;
        loadAll();
    }, [admin, loadAll]);

    useEffect(() => {
        if (!admin || tab !== 'platby' || platbySub !== 'manual') return;
        loadManual().catch((e) => {
            setError(e.response?.data?.error || e.message || 'Chyba načítání ručních nákladů');
        });
    }, [admin, tab, platbySub, loadManual]);

    const handleManualSubmit = async (e) => {
        e.preventDefault();
        setMessage('');
        try {
            const res = await financeAPI.createManualNaklad({
                ...manualForm,
                castka: manualForm.castka.replace(',', '.'),
                kategorie_id: manualForm.kategorie_id || null,
                prodejna_id: manualForm.prodejna_id || null,
            });
            setMessage('Ruční náklad uložen.');
            if (res?.pravidlo_navrh) {
                setPravidloDialog({
                    mode: 'zaradit',
                    polozka: res,
                    navrh: res.pravidlo_navrh,
                });
            }
            setManualForm((f) => ({ ...f, castka: '', popis: '', poznamka_admin: '' }));
            loadManual();
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Uložení selhalo');
        }
    };

    const handleDeleteManual = async (polozka) => {
        const label = polozka.popis || formatCurrency(polozka.castka);
        if (!window.confirm(`Smazat ruční náklad „${label}“?`)) return;
        setMessage('');
        try {
            await financeAPI.deleteManualNaklad(polozka.id);
            setMessage('Ruční náklad smazán.');
            loadManual();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Smazání selhalo');
        }
    };

    const handleCategorize = async (polozka) => {
        const kategorieId = document.getElementById(`kat-${polozka.id}`)?.value;
        if (!kategorieId) {
            setMessage('Vyberte kategorii.');
            return;
        }
        const prodejnaId = document.getElementById(`store-${polozka.id}`)?.value;
        const resolvedProdejna = prodejnaId
            ? Number(prodejnaId)
            : (polozka.prodejna_id ? Number(polozka.prodejna_id) : null);
        try {
            const res = await financeAPI.updateNaklad(polozka.id, {
                kategorie_id: Number(kategorieId),
                prodejna_id: resolvedProdejna,
                zaradit: true,
                poznamka_admin: document.getElementById(`note-${polozka.id}`)?.value || '',
            });
            setMessage(`Položka #${polozka.id} zařazena.`);
            setPravidloDialog({
                mode: 'zaradit',
                polozka: { ...polozka, kategorie_id: Number(kategorieId) },
                navrh: res?.pravidlo_navrh,
            });
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Zařazení selhalo');
        }
    };

    const handleIgnore = (polozka) => {
        const kategorieId = document.getElementById(`kat-${polozka.id}`)?.value;
        setPravidloDialog({
            mode: 'ignorovat',
            polozka,
            keepKatDefault: Boolean(kategorieId || polozka.kategorie_id),
            kategorieId: kategorieId || polozka.kategorie_id || null,
        });
    };

    const handleKategorieSubmit = async (e) => {
        e.preventDefault();
        setMessage('');
        try {
            const payload = {
                nazev: katForm.nazev.trim(),
                parent_id: katForm.parent_id || null,
                typ_dph: katForm.typ_dph,
                poradi: Number(katForm.poradi) || 0,
            };
            if (katEditId) {
                await financeAPI.updateKategorie(katEditId, payload);
                setMessage('Kategorie upravena.');
            } else {
                await financeAPI.createKategorie(payload);
                setMessage('Kategorie vytvořena.');
            }
            setKatForm({ nazev: '', parent_id: '', typ_dph: 'z_faktury', poradi: '0' });
            setKatEditId(null);
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || (katEditId ? 'Úprava kategorie selhala' : 'Vytvoření kategorie selhalo'));
        }
    };

    const handleEditKategorie = (k) => {
        setKatEditId(k.id);
        setKatForm({
            nazev: k.nazev || '',
            parent_id: k.parent_id ? String(k.parent_id) : '',
            typ_dph: k.typ_dph || 'z_faktury',
            poradi: String(k.poradi ?? 0),
        });
        navigate('/finance/platby/kategorie');
        window.requestAnimationFrame(() => {
            document.getElementById('finance-kategorie-form')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
            document.getElementById('finance-kategorie-nazev')?.focus();
        });
    };

    const handleDeleteKategorie = async (k) => {
        if (!window.confirm(`Smazat kategorii „${k.nazev}“? Platby a pravidla se odvážou.`)) return;
        setMessage('');
        try {
            const res = await financeAPI.deleteKategorie(k.id);
            setMessage(`Kategorie smazána (plateb ${res?.polozky ?? 0}, pravidel ${res?.pravidla ?? 0}).`);
            if (katEditId === k.id) {
                setKatEditId(null);
                setKatForm({ nazev: '', parent_id: '', typ_dph: 'z_faktury', poradi: '0' });
            }
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Smazání kategorie selhalo');
        }
    };

    const pravidloPayload = () => ({
        ...pravidloForm,
        kategorie_id: pravidloForm.kategorie_id || null,
        prodejna_id: pravidloForm.prodejna_id || null,
    });

    const resetPravidloForm = () => {
        setPravidloEditId(null);
        setPravidloForm(emptyPravidloForm());
    };

    const handlePravidloSubmit = async (e) => {
        e.preventDefault();
        setMessage('');
        try {
            if (pravidloEditId) {
                await financeAPI.updatePravidlo(pravidloEditId, pravidloPayload());
                setMessage('Pravidlo upraveno.');
            } else {
                await financeAPI.createPravidlo(pravidloPayload());
                setMessage('Pravidlo uloženo.');
            }
            resetPravidloForm();
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || (pravidloEditId ? 'Úprava pravidla selhala' : 'Uložení pravidla selhalo'));
        }
    };

    const handleEditPravidlo = (rule) => {
        setPravidloEditId(rule.id);
        setPravidloForm({
            protiucet: rule.protiucet || '',
            zprava_obsahuje: rule.zprava_obsahuje || '',
            text_shoda: rule.text_shoda || 'obsahuje',
            vs: rule.vs || '',
            kategorie_id: rule.kategorie_id ? String(rule.kategorie_id) : '',
            prodejna_id: rule.prodejna_id ? String(rule.prodejna_id) : '',
            ignorovat: !!rule.ignorovat,
        });
        navigate('/finance/platby/pravidla');
        document.getElementById('finance-pravidlo-form')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    const handleDeletePravidlo = async (id) => {
        if (!window.confirm('Smazat toto pravidlo?')) return;
        try {
            await financeAPI.deletePravidlo(id);
            if (pravidloEditId === id) resetPravidloForm();
            setMessage('Pravidlo smazáno.');
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Smazání selhalo');
        }
    };

    const applyMsg = (updated) => (
        updated
            ? `Zařazeno ${updated} ${updated === 1 ? 'platba' : updated < 5 ? 'platby' : 'plateb'}.`
            : 'Žádná nezařazená platba tomuto pravidlu neodpovídá.'
    );

    const formatPreviewDate = (iso) => {
        if (!iso) return '–';
        const [y, m, d] = iso.split('-');
        return `${d}.${m}.${y}`;
    };

    const fetchPravidloPreview = async (payload) => {
        setPreviewLoading(true);
        setError('');
        try {
            const res = await financeAPI.previewPravidlo({ scope: 'nezarazene', limit: 50, ...payload });
            setPravidloPreview(res);
            return res;
        } catch (err) {
            setError(err.response?.data?.error || 'Náhled pravidla selhal');
            return null;
        } finally {
            setPreviewLoading(false);
        }
    };

    const handlePreviewForm = async () => {
        await fetchPravidloPreview({
            ...pravidloForm,
            kategorie_id: pravidloForm.kategorie_id || null,
            prodejna_id: pravidloForm.prodejna_id || null,
        });
    };

    const handlePreviewRule = async (rule) => {
        await fetchPravidloPreview({ pravidlo_id: rule.id });
    };

    const handleUpdatePravidloField = async (rule, field, value) => {
        try {
            await financeAPI.updatePravidlo(rule.id, { [field]: value });
            setMessage('Pravidlo upraveno.');
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Úprava pravidla selhala');
        }
    };

    const handleApplyPravidlo = async (id) => {
        setMessage('');
        setApplying(true);
        try {
            const preview = await fetchPravidloPreview({ pravidlo_id: id });
            if (!preview) return;
            setPravidloPreview({ ...preview, applyRuleId: id });
        } finally {
            setApplying(false);
        }
    };

    const handleConfirmApply = async () => {
        const id = pravidloPreview?.applyRuleId;
        if (!id) return;
        setApplying(true);
        try {
            const res = await financeAPI.applyPravidlo(id);
            setMessage(applyMsg(res?.updated || 0));
            setPravidloPreview(null);
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Aplikace pravidla selhala');
        } finally {
            setApplying(false);
        }
    };

    const handleApplyVsechnaPravidla = async () => {
        if (!window.confirm('Aplikovat všechna pravidla na už importované nezařazené platby?')) return;
        setMessage('');
        setApplying(true);
        try {
            const res = await financeAPI.applyVsechnaPravidla();
            const n = res?.updated || 0;
            setMessage(n
                ? `Zařazeno ${n} ${n === 1 ? 'platba' : n < 5 ? 'platby' : 'plateb'} (všechna pravidla).`
                : 'Žádná nezařazená platba pravidlům neodpovídá.');
            loadAll();
        } catch (err) {
            setMessage(err.response?.data?.error || 'Aplikace pravidel selhala');
        } finally {
            setApplying(false);
        }
    };

    const counts = status?.counts || {};
    const lastImport = status?.fio?.last_import;

    const kategorieVyber = kategorieProZarazeni(kategorie);
    const zobrazeno = filterZdroj
        ? nezarazene.filter((p) => p.zdroj === filterZdroj)
        : nezarazene;

    if (legacyTo) {
        return <Navigate to={legacyTo} replace />;
    }

    if (!admin && tab !== 'faktury') {
        return <Navigate to="/finance" replace />;
    }

    return (
        <div className="finance-module">
            <PageHeader
                title="Finance"
                subtitle={admin
                    ? 'Faktury, platby a účetní nástroje'
                    : 'Faktury k výdejům na vaší prodejně'}
            />

            {admin && (
                <Tabs
                    className="finance-module-tabs"
                    ariaLabel="Finance záložky"
                    tabs={FINANCE_TABS}
                />
            )}

            {admin && tab === 'platby' && (
            <div className="finance-status-panel" role="status">
                <div className="finance-status-panel__row">
                    <span><strong>Chybí zařazení:</strong> {counts.nezarazene ?? '–'}</span>
                    <span><strong>Auto zařazeno:</strong> {counts.auto_zarazeno ?? '–'}</span>
                    <span><strong>Ručně:</strong> {counts.rucne_zarazeno ?? '–'}</span>
                    <span><strong>Ignorovat:</strong> {counts.ignorovano ?? '–'}</span>
                </div>
                <div className="finance-status-panel__row">
                    <span><strong>Čeká na fakturu:</strong> {counts.ceka_na_fakturu ?? '–'}</span>
                    <span><strong>Bez faktury (DPH):</strong> {counts.bez_faktury ?? '–'}</span>
                    <span><strong>Ke kontrole FA:</strong> {counts.doklady_ke_kontrole ?? '–'}</span>
                    <span>
                        <strong>Poslední Fio import:</strong>{' '}
                        {lastImport?.vytvoreno
                            ? new Date(lastImport.vytvoreno).toLocaleString('cs-CZ')
                            : 'zatím žádný'}
                    </span>
                </div>
            </div>
            )}

            {admin && tab === 'platby' && (
                <Tabs
                    className="finance-module-tabs finance-module-tabs--sub"
                    ariaLabel="Platby"
                    tabs={PLATBY_TABS}
                />
            )}

            {admin && tab === 'ucetni' && (
                <Tabs
                    className="finance-module-tabs finance-module-tabs--sub"
                    ariaLabel="Účetní"
                    tabs={UCETNI_TABS}
                />
            )}

            {admin && tab === 'platby' && loading && <p className="finance-loading">Načítám…</p>}
            {error && <p className="finance-error">{error}</p>}
            {message && <p className="finance-message">{message}</p>}

            <FinancePravidloDialog
                open={Boolean(pravidloDialog)}
                mode={pravidloDialog?.mode || 'zaradit'}
                polozka={pravidloDialog?.polozka}
                navrhPayload={pravidloDialog?.navrh}
                kategorie={kategorieVyber}
                stores={stores}
                keepKatDefault={pravidloDialog?.keepKatDefault !== false}
                onSkip={() => {
                    setPravidloDialog(null);
                    loadAll();
                }}
                onConfirmIgnore={async ({ keepKat }) => {
                    const p = pravidloDialog?.polozka;
                    const kid = pravidloDialog?.kategorieId;
                    const payload = {
                        ignorovat: true,
                        zachovat_kategorii: keepKat,
                    };
                    if (keepKat && kid) payload.kategorie_id = Number(kid);
                    const res = await financeAPI.updateNaklad(p.id, payload);
                    setMessage(`Položka #${p.id} ignorována.`);
                    loadAll();
                    return res;
                }}
            />

            {tab === 'faktury' && (
                <FinanceFakturyPanel
                    isAdmin={admin}
                    initialFilter={fakturyFiltr}
                    intro={admin
                        ? 'Výpis faktur, doplnění k výdejům, kontrola OCR a založení ve Flexi. Orphan FA lze nahrát i před platbou.'
                        : 'U výdeje s nákupem zboží stačí přiložit PDF nebo foto. Nahranou fakturu můžete opravit, dokud ji neschválí admin.'}
                />
            )}

            {!loading && tab === 'platby' && platbySub === 'k-zarazeni' && (
                <section className="finance-panel">
                    <p className="finance-panel__intro">
                        Fronta odchozích plateb (Fio / pokladna). U výdejů z kasy je značka pokladny
                        (přední/zadní, Lucka…) a prodejna z importu. Zařazení = kategorie + prodejna
                        (u Reklamy stačí obecná kategorie a prodejna zvlášť).
                    </p>
                    <label className="finance-checkbox-label finance-filter-row">
                        <input
                            type="checkbox"
                            checked={jenBezFaktury}
                            onChange={(e) => setJenBezFaktury(e.target.checked)}
                        />
                        Jen bez faktury (včetně už zařazených)
                    </label>
                    <FinanceZdrojFilter
                        value={filterZdroj}
                        onChange={setFilterZdroj}
                        items={nezarazene}
                    />
                    {zobrazeno.length === 0 ? (
                        <p className="finance-empty">Žádné položky pro zvolený filtr.</p>
                    ) : (
                        <div className="finance-table-wrap">
                            <table className="finance-table">
                                <thead>
                                    <tr>
                                        <th>Datum</th>
                                        <th>Účet</th>
                                        <th>Částka</th>
                                        <th>DPH</th>
                                        <th>Protiúčet</th>
                                        <th>Popis</th>
                                        <th>Kategorie</th>
                                        <th>Prodejna</th>
                                        <th>FA</th>
                                        <th>Akce</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {zobrazeno.map((p) => {
                                        const src = zdrojMeta(p.zdroj, p.pokladna_label);
                                        return (
                                        <tr key={p.id} className={src.rowClass}>
                                            <td>{p.datum}</td>
                                            <td>
                                                <span className={`finance-badge ${src.badgeClass}`} title={src.label}>
                                                    {src.short}
                                                </span>
                                                {src.pokladna ? (
                                                    <span className="finance-badge finance-badge--pokladna" title={src.label}>
                                                        {src.pokladna}
                                                    </span>
                                                ) : null}
                                            </td>
                                            <td className="finance-cell-castka">{formatCurrency(p.castka)}</td>
                                            <td>
                                                {p.dph_stav === 'ceka_na_fakturu' ? (
                                                    <span className="finance-badge finance-badge--warn">
                                                        {DPH_BADGE_LABELS.ceka_na_fakturu}
                                                    </span>
                                                ) : (
                                                    <span className="finance-badge">
                                                        {DPH_BADGE_LABELS[p.dph_stav] || p.dph_stav}
                                                    </span>
                                                )}
                                            </td>
                                            <td>{p.protiucet || '–'}</td>
                                            <td className="finance-cell-zprava">{movementLabel(p)}</td>
                                            <td>
                                                <select
                                                    id={`kat-${p.id}`}
                                                    defaultValue={p.kategorie_id || ''}
                                                >
                                                    <option value="">— vyberte —</option>
                                                    {kategorieVyber.map((k) => (
                                                        <option key={k.id} value={k.id}>{k.nazev}</option>
                                                    ))}
                                                </select>
                                            </td>
                                            <td>
                                                <select
                                                    id={`store-${p.id}`}
                                                    defaultValue={p.prodejna_id ? String(p.prodejna_id) : ''}
                                                >
                                                    <option value="">— firma —</option>
                                                    {stores.map((s) => (
                                                        <option key={s.id} value={s.id}>
                                                            {s.nazev || s.nazev_kratkiy || s.label}
                                                        </option>
                                                    ))}
                                                </select>
                                                {p.prodejna_id && (
                                                    <span className="finance-store-hint" title="Z importu pokladny">
                                                        {p.prodejna_nazev || storeLabel(stores, p.prodejna_id)}
                                                    </span>
                                                )}
                                            </td>
                                            <td>
                                                <FinanceDokladUpload
                                                    polozka={p}
                                                    compact
                                                    onUploaded={loadAll}
                                                />
                                            </td>
                                            <td>
                                                <div className="finance-row-actions">
                                                    <input
                                                        id={`note-${p.id}`}
                                                        type="text"
                                                        placeholder="Poznámka"
                                                        className="finance-note-input"
                                                    />
                                                    <button type="button" onClick={() => handleCategorize(p)}>
                                                        Zařadit
                                                    </button>
                                                    <button type="button" className="finance-btn-secondary" onClick={() => handleIgnore(p)}>
                                                        Ignorovat
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}
                </section>
            )}

            {tab === 'platby' && platbySub === 'prehled' && (
                <FinancePrehledPanel
                    kategorie={kategorieVyber}
                    stores={stores}
                    onMessage={setMessage}
                />
            )}

            {!loading && tab === 'ucetni' && ucetniSub === 'dobropisy' && <FinanceDobropisyPanel />}
            {!loading && tab === 'ucetni' && ucetniSub === 'prekontace' && <FinancePrekontacePanel />}
            {!loading && tab === 'ucetni' && ucetniSub === 'uzaverka' && <FinanceUzaverkaPanel />}

            {!loading && tab === 'platby' && platbySub === 'manual' && (
                <section className="finance-panel">
                    <form className="finance-form" onSubmit={handleManualSubmit}>
                        <label>
                            Datum
                            <input
                                type="date"
                                value={manualForm.datum}
                                onChange={(e) => setManualForm((f) => ({ ...f, datum: e.target.value }))}
                                required
                            />
                        </label>
                        <label>
                            Částka (Kč, uloží se jako výdaj)
                            <input
                                type="text"
                                value={manualForm.castka}
                                onChange={(e) => setManualForm((f) => ({ ...f, castka: e.target.value }))}
                                placeholder="8000"
                                required
                            />
                        </label>
                        <label>
                            Kategorie
                            <select
                                value={manualForm.kategorie_id}
                                onChange={(e) => setManualForm((f) => ({ ...f, kategorie_id: e.target.value }))}
                            >
                                <option value="">— bez kategorie —</option>
                                {kategorieVyber.map((k) => (
                                    <option key={k.id} value={k.id}>{k.nazev}</option>
                                ))}
                            </select>
                        </label>
                        <label>
                            Prodejna
                            <select
                                value={manualForm.prodejna_id}
                                onChange={(e) => setManualForm((f) => ({ ...f, prodejna_id: e.target.value }))}
                            >
                                <option value="">— firma / bez prodejny —</option>
                                {stores.map((s) => (
                                    <option key={s.id} value={s.id}>{s.nazev || s.label}</option>
                                ))}
                            </select>
                        </label>
                        <label>
                            Popis
                            <input
                                type="text"
                                value={manualForm.popis}
                                onChange={(e) => setManualForm((f) => ({ ...f, popis: e.target.value }))}
                            />
                        </label>
                        <button type="submit" className="finance-btn-primary">Uložit náklad</button>
                    </form>
                    <h3 className="finance-manual-list__title">Ruční náklady</h3>
                    {manualList.length === 0 ? (
                        <p className="finance-panel__intro">Zatím žádný ruční náklad.</p>
                    ) : (
                        <>
                            <div className="finance-table-wrap finance-table-wrap--top">
                                <table className="finance-table finance-table--compact">
                                    <thead>
                                        <tr>
                                            <th>Datum</th>
                                            <th>Částka</th>
                                            <th>Kategorie</th>
                                            <th>Prodejna</th>
                                            <th>Popis</th>
                                            <th></th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {(manualShowAll ? manualList : manualList.slice(0, MANUAL_PREVIEW)).map((p) => (
                                            <tr key={p.id}>
                                                <td>{new Date(`${p.datum}T00:00:00`).toLocaleDateString('cs-CZ')}</td>
                                                <td>{formatCurrency(p.castka)}</td>
                                                <td>{p.kategorie_nazev || '–'}</td>
                                                <td>{p.prodejna_nazev || storeLabel(stores, p.prodejna_id) || '–'}</td>
                                                <td>{p.popis || '–'}</td>
                                                <td>
                                                    <button type="button" onClick={() => handleDeleteManual(p)}>
                                                        Smazat
                                                    </button>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                            {manualList.length > MANUAL_PREVIEW && !manualShowAll && (
                                <button
                                    type="button"
                                    className="finance-btn-secondary"
                                    onClick={() => setManualShowAll(true)}
                                >
                                    Zobrazit starší ({manualList.length - MANUAL_PREVIEW})
                                </button>
                            )}
                        </>
                    )}
                </section>
            )}

            {!loading && tab === 'platby' && platbySub === 'kategorie' && (
                <section className="finance-panel">
                    <p className="finance-panel__intro">
                        {katEditId
                            ? `Úprava: ${kategorie.find((k) => k.id === katEditId)?.nazev || 'kategorie'}`
                            : 'Nová kategorie nákladů – po uložení se objeví ve všech výběrech.'}
                    </p>
                    <form id="finance-kategorie-form" className="finance-form" onSubmit={handleKategorieSubmit}>
                        <label>
                            Název
                            <input
                                id="finance-kategorie-nazev"
                                type="text"
                                value={katForm.nazev}
                                onChange={(e) => setKatForm((f) => ({ ...f, nazev: e.target.value }))}
                                required
                            />
                        </label>
                        <label>
                            Nadřazená
                            <select
                                value={katForm.parent_id}
                                onChange={(e) => setKatForm((f) => ({ ...f, parent_id: e.target.value }))}
                            >
                                <option value="">— kořenová —</option>
                                {kategorie.filter((k) => !k.parent_id).map((k) => (
                                    <option key={k.id} value={k.id}>{k.nazev}</option>
                                ))}
                            </select>
                        </label>
                        <label>
                            Typ DPH
                            <select
                                value={katForm.typ_dph}
                                onChange={(e) => setKatForm((f) => ({ ...f, typ_dph: e.target.value }))}
                            >
                                <option value="z_faktury">DPH z faktury</option>
                                <option value="bez">Bez DPH</option>
                            </select>
                        </label>
                        <label>
                            Pořadí
                            <input
                                type="number"
                                value={katForm.poradi}
                                onChange={(e) => setKatForm((f) => ({ ...f, poradi: e.target.value }))}
                            />
                        </label>
                        <button type="submit" className="finance-btn-primary">
                            {katEditId ? 'Uložit kategorii' : 'Vytvořit kategorii'}
                        </button>
                        {katEditId && (
                            <button
                                type="button"
                                className="finance-btn-secondary"
                                onClick={() => {
                                    setKatEditId(null);
                                    setKatForm({ nazev: '', parent_id: '', typ_dph: 'z_faktury', poradi: '0' });
                                }}
                            >
                                Zrušit úpravu
                            </button>
                        )}
                    </form>
                    <div className="finance-table-wrap finance-table-wrap--top">
                        <table className="finance-table">
                            <thead>
                                <tr>
                                    <th>Název</th>
                                    <th>Parent</th>
                                    <th>DPH</th>
                                    <th>Pořadí</th>
                                    <th></th>
                                </tr>
                            </thead>
                            <tbody>
                                {kategorie.map((k) => (
                                    <tr key={k.id} className={katEditId === k.id ? 'finance-row--editing' : undefined}>
                                        <td>{k.nazev}</td>
                                        <td>
                                            {k.parent_id
                                                ? (kategorie.find((x) => x.id === k.parent_id)?.nazev || k.parent_id)
                                                : '–'}
                                        </td>
                                        <td>{k.typ_dph === 'bez' ? 'bez DPH' : 'z faktury'}</td>
                                        <td>{k.poradi}</td>
                                        <td>
                                            <div className="finance-row-actions">
                                                <button type="button" className="finance-btn-secondary" onClick={() => handleEditKategorie(k)}>
                                                    Upravit
                                                </button>
                                                <button type="button" onClick={() => handleDeleteKategorie(k)}>
                                                    Smazat
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </section>
            )}

            {!loading && tab === 'platby' && platbySub === 'pravidla' && (
                <section className="finance-panel">
                    <p className="finance-panel__intro">
                        Automatické zařazení Fio plateb podle protistrany, VS nebo textu zprávy.
                        Nové pravidlo platí u dalších importů. Už importované nezařazené platby
                        zařadíte tlačítkem Aplikovat.
                    </p>
                    <form id="finance-pravidlo-form" className="finance-form finance-form--wide" onSubmit={handlePravidloSubmit}>
                        <label>
                            Protiúčet (obsahuje)
                            <input
                                type="text"
                                value={pravidloForm.protiucet}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, protiucet: e.target.value }))}
                            />
                        </label>
                        <label>
                            Text zprávy / popisu
                            <input
                                type="text"
                                value={pravidloForm.zprava_obsahuje}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, zprava_obsahuje: e.target.value }))}
                            />
                        </label>
                        <label>
                            Shoda textu
                            <select
                                value={pravidloForm.text_shoda}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, text_shoda: e.target.value }))}
                            >
                                <option value="obsahuje">Obsahuje (kdekoli ve zprávě nebo popisu)</option>
                                <option value="presne">Přesně (zpráva i popis musí být shodné – převody mezi účty)</option>
                            </select>
                        </label>
                        <label>
                            VS
                            <input
                                type="text"
                                value={pravidloForm.vs}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, vs: e.target.value }))}
                            />
                        </label>
                        <label>
                            Kategorie
                            <select
                                value={pravidloForm.kategorie_id}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, kategorie_id: e.target.value }))}
                            >
                                <option value="">— ignorovat / bez —</option>
                                {kategorieVyber.map((k) => (
                                    <option key={k.id} value={k.id}>{k.nazev}</option>
                                ))}
                            </select>
                        </label>
                        <label>
                            Prodejna
                            <select
                                value={pravidloForm.prodejna_id}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, prodejna_id: e.target.value }))}
                            >
                                <option value="">— bez —</option>
                                {stores.map((s) => (
                                    <option key={s.id} value={s.id}>{s.nazev || s.label}</option>
                                ))}
                            </select>
                        </label>
                        <label className="finance-checkbox-label">
                            <input
                                type="checkbox"
                                checked={pravidloForm.ignorovat}
                                onChange={(e) => setPravidloForm((f) => ({ ...f, ignorovat: e.target.checked }))}
                            />
                            Ignorovat (interní převod)
                        </label>
                        <button type="submit" className="finance-btn-primary">
                            {pravidloEditId ? 'Uložit pravidlo' : 'Přidat pravidlo'}
                        </button>
                        {pravidloEditId && (
                            <button type="button" className="finance-btn-secondary" onClick={resetPravidloForm}>
                                Zrušit úpravu
                            </button>
                        )}
                        <button
                            type="button"
                            className="finance-btn-secondary"
                            disabled={previewLoading}
                            onClick={handlePreviewForm}
                        >
                            {previewLoading ? 'Načítám…' : 'Náhled shod'}
                        </button>
                    </form>
                    <div className="finance-rule-toolbar">
                        <button
                            type="button"
                            className="finance-btn-secondary"
                            disabled={applying || pravidla.length === 0}
                            onClick={handleApplyVsechnaPravidla}
                        >
                            {applying ? 'Aplikuji…' : 'Aplikovat všechna pravidla na nezařazené'}
                        </button>
                    </div>

                    {pravidloPreview && (
                        <div className="finance-rule-preview">
                            <div className="finance-rule-preview__head">
                                <h3>Náhled pravidla</h3>
                                <button type="button" onClick={() => setPravidloPreview(null)}>Zavřít</button>
                            </div>
                            <p className="finance-rule-preview__stats">
                                Nezařazených shod: <strong>{pravidloPreview.total ?? 0}</strong>
                                {' · '}
                                Celkem odchozích shod: <strong>{pravidloPreview.total_vse_odchozi ?? 0}</strong>
                                {(pravidloPreview.total ?? 0) > (pravidloPreview.polozky?.length ?? 0) && (
                                    <> (zobrazeno {pravidloPreview.polozky?.length ?? 0})</>
                                )}
                            </p>
                            {(pravidloPreview.polozky?.length ?? 0) === 0 ? (
                                <p className="finance-empty">Žádná platba pravidlu neodpovídá.</p>
                            ) : (
                                <div className="finance-table-wrap">
                                    <table className="finance-table finance-table--compact">
                                        <thead>
                                            <tr>
                                                <th>Datum</th>
                                                <th>Částka</th>
                                                <th>Popis</th>
                                                <th>Zpráva</th>
                                                <th>Stav</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {pravidloPreview.polozky.map((p) => (
                                                <tr key={p.id}>
                                                    <td>{formatPreviewDate(p.datum)}</td>
                                                    <td>{formatCurrency(p.castka)}</td>
                                                    <td>{p.popis || '–'}</td>
                                                    <td>{p.zprava || '–'}</td>
                                                    <td>{p.stav}{p.kategorie_nazev ? ` · ${p.kategorie_nazev}` : ''}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            )}
                            {pravidloPreview.applyRuleId && (
                                <div className="finance-rule-preview__actions">
                                    <button
                                        type="button"
                                        className="finance-btn-primary"
                                        disabled={applying || !(pravidloPreview.total > 0)}
                                        onClick={handleConfirmApply}
                                    >
                                        {applying ? 'Aplikuji…' : `Potvrdit aplikaci (${pravidloPreview.total})`}
                                    </button>
                                    <button type="button" className="finance-btn-secondary" onClick={() => setPravidloPreview(null)}>
                                        Zrušit
                                    </button>
                                </div>
                            )}
                        </div>
                    )}

                    {pravidla.length === 0 ? (
                        <p className="finance-empty">Žádná pravidla.</p>
                    ) : (
                        <div className="finance-table-wrap finance-table-wrap--top">
                            <table className="finance-table">
                                <thead>
                                    <tr>
                                        <th>Protiúčet</th>
                                        <th>Text</th>
                                        <th>Shoda</th>
                                        <th>VS</th>
                                        <th>Kategorie</th>
                                        <th>Ignorovat</th>
                                        <th></th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {pravidla.map((r) => (
                                        <tr key={r.id}>
                                            <td>{r.protiucet || '–'}</td>
                                            <td>{r.zprava_obsahuje || '–'}</td>
                                            <td>
                                                <select
                                                    className="finance-inline-select"
                                                    value={r.text_shoda || 'obsahuje'}
                                                    onChange={(e) => handleUpdatePravidloField(r, 'text_shoda', e.target.value)}
                                                >
                                                    <option value="obsahuje">obsahuje</option>
                                                    <option value="presne">přesně</option>
                                                </select>
                                            </td>
                                            <td>{r.vs || '–'}</td>
                                            <td>{r.kategorie_nazev || '–'}</td>
                                            <td>{r.ignorovat ? 'ano' : 'ne'}</td>
                                            <td>
                                                <div className="finance-rule-actions">
                                                    <button
                                                        type="button"
                                                        className="finance-btn-secondary"
                                                        onClick={() => handleEditPravidlo(r)}
                                                    >
                                                        Upravit
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="finance-btn-secondary"
                                                        disabled={previewLoading}
                                                        onClick={() => handlePreviewRule(r)}
                                                    >
                                                        Náhled
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="finance-btn-secondary"
                                                        disabled={applying || previewLoading}
                                                        onClick={() => handleApplyPravidlo(r.id)}
                                                    >
                                                        Aplikovat
                                                    </button>
                                                    <button type="button" onClick={() => handleDeletePravidlo(r.id)}>
                                                        Smazat
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </section>
            )}
        </div>
    );
};

export default FinanceModule;
