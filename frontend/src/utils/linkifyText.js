/** Rozdělí text na části text/url kvůli klikacím odkazům v UI. */
export function splitTextWithUrls(text) {
    const raw = String(text ?? '');
    if (!raw) return [];
    return raw.split(/(https?:\/\/[^\s<>"']+)/g).filter((part) => part !== '').map((part) => ({
        type: /^https?:\/\//i.test(part) ? 'url' : 'text',
        value: part,
    }));
}
