#!/usr/bin/env node
/**
 * Historické stavy hotovosti ze Symplio widgetu Pokladna_Stav (datum).
 * Výstup: reports/inbox/stav-pokladen-history.json
 *
 * SYMPLIO_STAV_DATES=2026-08-31,2026-09-30,2026-10-31,2026-11-30
 */
const fs = require('fs');
const path = require('path');
const { Builder } = require('selenium-webdriver');
const chrome = require('selenium-webdriver/chrome');

function resolveSymplioDir() {
  const candidates = [
    process.env.SYMPLIO_SCRIPTS_DIR,
    path.join(__dirname, '../symplio-shared'),
    path.join(__dirname, '../symplio-poznamka-fix'),
    '/opt/scripts/symplio-shared',
  ].filter(Boolean);
  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'symplio-login.js'))) return dir;
  }
  throw new Error(`symplio-login.js nenalezen v: ${candidates.join(', ')}`);
}

const SYMPLIO_DIR = resolveSymplioDir();
const { loginSymplio, sleep } = require(path.join(SYMPLIO_DIR, 'symplio-login'));

const BASE = 'https://www.mobilmajak.cz';
const REPORTS_DIR = path.join(__dirname, 'reports');
const INBOX_DIR = path.join(REPORTS_DIR, 'inbox');
const POKLADNY_FILE = path.join(__dirname, 'pokladny.json');

function loadPokladny() {
  const data = JSON.parse(fs.readFileSync(POKLADNY_FILE, 'utf8'));
  const only = (process.env.SYMPLIO_POKLADNA_ONLY || '').split(',').map((s) => s.trim()).filter(Boolean);
  return (data.pokladny || []).filter((p) => p.enabled && (!only.length || only.includes(p.key)));
}

function defaultDates() {
  const today = new Date();
  const iso = (d) => {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  };
  const endOfMonth = (y, m0) => new Date(y, m0 + 1, 0);
  // poslední 3 uzavřené meze + dnešek: konec M-3, M-2, M-1 a dnes
  const y = today.getFullYear();
  const m = today.getMonth(); // 0-based
  const dates = [
    endOfMonth(y, m - 3), // začátek před 3 měsíci
    endOfMonth(y, m - 2),
    endOfMonth(y, m - 1),
    today,
  ].map(iso);
  return [...new Set(dates)];
}

function loadDates() {
  const raw = (process.env.SYMPLIO_STAV_DATES || '').trim();
  if (raw) return raw.split(',').map((s) => s.trim()).filter(Boolean);
  return defaultDates();
}

function isoToSymplioDatum(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  return `${d}.${m}.${y}`;
}

function pokladnaId(adminSlug) {
  const m = String(adminSlug || '').match(/pokladna-(\d+)/i);
  if (!m) throw new Error(`Neplatný admin_slug: ${adminSlug}`);
  return m[1];
}

function parseAmountKc(raw) {
  const text = String(raw || '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/\u00a0/g, ' ')
    .replace(/Kč/gi, '')
    .replace(/\s+/g, '')
    .replace(',', '.');
  if (!text) return null;
  const n = Number(text);
  return Number.isFinite(n) ? n : null;
}

function parseStavHtml(html) {
  const fields = {};
  const re = /<th>\s*([\s\S]*?)\s*<\/th>\s*<td[^>]*>\s*([\s\S]*?)\s*<\/td>/gi;
  let m;
  while ((m = re.exec(html))) {
    const key = m[1]
      .replace(/<[^>]+>/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    const val = parseAmountKc(m[2].replace(/<[^>]+>/g, ''));
    if (key && val != null) fields[key] = val;
  }
  const dated = Object.keys(fields).find((k) => /^Hotovost k\b/i.test(k));
  const hotovost = dated
    ? fields[dated]
    : (fields['Hotovost v pokladně'] ?? fields['Aktuální hotovost'] ?? null);
  return { hotovost, fields, dated_key: dated || null };
}

async function main() {
  const pokladny = loadPokladny();
  const dates = loadDates();
  if (!pokladny.length) throw new Error('Žádná enabled pokladna');
  fs.mkdirSync(INBOX_DIR, { recursive: true });

  console.log(`Historie stavů pokladen: ${dates.join(', ')} (${pokladny.length} pokladen)`);

  const options = new chrome.Options();
  const chromeArgs = [
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--window-size=1600,1200',
  ];
  if (process.env.SYMPLIO_POKLADNA_HEADLESS === '1') chromeArgs.push('--headless=new');
  options.addArguments(...chromeArgs);
  if (process.env.CHROME_BIN) options.setChromeBinaryPath(process.env.CHROME_BIN);

  const driver = await new Builder().forBrowser('chrome').setChromeOptions(options).build();
  const snapshots = [];
  try {
    await loginSymplio(driver, { store: pokladny[0].store_button || null });
    await sleep(1500);

    for (const iso of dates) {
      const datum = isoToSymplioDatum(iso);
      const rows = [];
      console.log(`\n=== ${iso} (${datum}) ===`);
      for (const p of pokladny) {
        const id = pokladnaId(p.admin_slug);
        const url = `${BASE}/admin/w/Pokladna_Stav/display/?pokladna=${id}&datum=${encodeURIComponent(datum)}`;
        await driver.get(url);
        await sleep(1200);
        const html = await driver.getPageSource();
        const parsed = parseStavHtml(html);
        if (parsed.hotovost == null) {
          console.error(`  FAIL ${p.label}: hotovost nenalezena`);
          continue;
        }
        console.log(`  ${p.label}: ${parsed.hotovost} Kč`);
        rows.push({
          label: p.label,
          key: p.key,
          prodejna_id: p.prodejna_id,
          hotovost: parsed.hotovost,
          dated_key: parsed.dated_key,
        });
      }
      snapshots.push({ datum: iso, rows });
    }
  } finally {
    await driver.quit();
  }

  const out = path.join(INBOX_DIR, 'stav-pokladen-history.json');
  const payload = {
    fetched_at: new Date().toISOString(),
    source: 'symplio:Pokladna_Stav',
    snapshots,
  };
  fs.writeFileSync(out, JSON.stringify(payload, null, 2), 'utf8');
  console.log(`\nUloženo ${out}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
