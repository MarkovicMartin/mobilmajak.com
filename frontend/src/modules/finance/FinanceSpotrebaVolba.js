import React from 'react';

export const SPOTREBA_VOLBY = [
    { id: 'kancel', label: 'Kancelářské potřeby' },
    { id: 'hygien', label: 'Hygienické potřeby' },
    { id: 'ostatni', label: 'Ostatní' },
];

export function jeSpotrebaText(text) {
    const folded = (text || '')
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase();
    return /hygien|cistic|kancelarsk|\bspotreb/.test(folded);
}

const FinanceSpotrebaVolba = ({
    value = '',
    onChange,
    onConfirm,
    disabled = false,
    potvrzeno = false,
    navrh = '',
}) => {
    const [draft, setDraft] = React.useState(value || navrh || '');

    React.useEffect(() => {
        setDraft(value || navrh || '');
    }, [value, navrh]);

    const vyber = onConfirm ? draft : (value || '');

    return (
        <label className="finance-spotreba">
            Co je to za spotřebu?
            <select
                value={vyber}
                disabled={disabled}
                onChange={(event) => {
                    if (onConfirm) {
                        setDraft(event.target.value);
                        return;
                    }
                    onChange(event.target.value);
                }}
            >
                <option value="">Vyberte kategorii</option>
                {SPOTREBA_VOLBY.map((volba) => (
                    <option key={volba.id} value={volba.id}>{volba.label}</option>
                ))}
            </select>
            {onConfirm && !potvrzeno && (
                <button
                    type="button"
                    disabled={disabled || !draft}
                    onClick={() => onConfirm(draft)}
                >
                    Potvrdit kategorii
                </button>
            )}
            <span className="finance-spotreba__hint">
                {potvrzeno
                    ? 'Kategorii potvrdila účetní.'
                    : navrh
                        ? 'Předvyplněno z poznámky. Účetní výběr ještě potvrdí.'
                        : 'Účetní výběr ještě potvrdí.'}
            </span>
        </label>
    );
};

export default FinanceSpotrebaVolba;
