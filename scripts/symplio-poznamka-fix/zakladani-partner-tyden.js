#!/usr/bin/env node
/**
 * Týdenní zakládání skladem z Katalog / !Import / PARTNER PL (kategorie 201).
 *
 * Režimy:
 *   --list [--limit N]     výpis skladem + detail (stdout JSON)
 *   --zapis                zápis plánu ze stdin JSON {karty:[...]}
 *
 * Plán karty (zapis):
 *   {id, kod, pole:{field:value}, listy:[id], parametry:[{name,text|value}], ke_kontrole}
 */
const fs = require('fs');
const path = require('path');
const { Builder } = require('selenium-webdriver');
const chrome = require('selenium-webdriver/chrome');

function sharedDir() {
  const candidates = [
    process.env.SYMPLIO_SCRIPTS_DIR,
    path.join(__dirname, '../symplio-shared'),
    '/opt/scripts/symplio-shared',
  ].filter(Boolean);
  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'symplio-login.js'))) return dir;
  }
  throw new Error(`symplio-login.js nenalezen v: ${candidates.join(', ')}`);
}

const { loginSymplio, sleep } = require(path.join(sharedDir(), 'symplio-login'));

const IMPORT = '201';
const KE_KONTROLE = '15563';

function parseArgs(argv) {
  const out = { list: false, zapis: false, limit: 0 };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--list') out.list = true;
    else if (a === '--zapis') out.zapis = true;
    else if (a === '--limit') out.limit = Number(argv[++i] || 0) || 0;
  }
  if (!out.list && !out.zapis) out.list = true;
  return out;
}

function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.on('data', (c) => chunks.push(c));
    process.stdin.on('end', () => {
      try {
        const raw = Buffer.concat(chunks).toString('utf8').trim();
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    process.stdin.on('error', reject);
  });
}

const LIST_WORK = `
const callback = arguments[arguments.length - 1];
const limit = arguments[0] || 0;
const IMPORT = arguments[1];
function plain(s) { return (s || '').replace(/\\s+/g, ' ').trim(); }
function grab(html, field) {
  const i = html.indexOf('data-name="' + field + '"');
  if (i < 0) return null;
  const tag = html.slice(i, i + 1200);
  let value = (tag.match(/data-value="([^"]*)"/) || [])[1];
  if (value == null) value = '';
  if (!value) {
    const fromInput = tag.match(/\\svalue="([^"]*)"/);
    if (fromInput) value = fromInput[1];
  }
  if (!value) {
    const area = tag.match(/<textarea[^>]*>([\\s\\S]*?)<\\/textarea>/i);
    if (area) value = plain(area[1]);
  }
  const text = plain(tag.replace(/<[^>]+>/g, ' ')).slice(0, 120);
  return { value, text };
}
async function listSkladem() {
  const skladem = [];
  const seen = new Set();
  let page = 1;
  while (page <= 250) {
    const url = '/admin/kategorie-' + IMPORT + '/' + (page > 1 ? '?strana=' + page : '');
    const html = await fetch(url).then(r => r.text());
    if (html.includes('name="_username"')) return { chyba: 'odhlaseno' };
    const doc = new DOMParser().parseFromString(html, 'text/html');
    let nove = 0;
    for (const a of doc.querySelectorAll('a[href*="zbozi-"]')) {
      const m = (a.getAttribute('href') || '').match(/zbozi-(\\d+)/);
      if (!m || seen.has(m[1])) continue;
      seen.add(m[1]);
      nove++;
      const tr = a.closest('tr');
      const rowText = plain(tr ? tr.textContent : '');
      const ks = (rowText.match(/(\\d+)\\s*Skladem/i) || [])[1] || '0';
      const neni = /nen[ií]\\s*(dostupn|skladem)/i.test(rowText);
      if (neni || ks === '0' || Number(ks) <= 0) continue;
      skladem.push({ id: m[1], nazev: plain(a.textContent).slice(0, 200), ks });
      if (limit > 0 && skladem.length >= limit) return skladem;
    }
    const dalsi = [...doc.querySelectorAll('a')].some(a => (a.getAttribute('href') || '').includes('strana=' + (page + 1)));
    if (!nove || !dalsi) break;
    page++;
  }
  return skladem;
}
async function detail(id) {
  const page = await fetch('/admin/kategorie-' + IMPORT + '/zbozi-' + id).then(r => r.text());
  if (page.includes('name="_username"')) return { id, chyba: 'odhlaseno' };
  const gal = await fetch('/admin/w/Img_Galerie/display/?typ=zbozi&rel=' + id).then(r => r.text());
  const fotky = new Set([...gal.matchAll(/\\/(\\d+)\\.(?:jpg|jpeg|png|webp)/gi)].map(m => m[1])).size;
  const vyrobce = grab(page, 'CZbozi.vyrobce_id');
  const dod = grab(page, 'CZbozi.dodavatel_id');
  return {
    id,
    kod: (page.match(/\\bP\\d{4,}\\b/) || [])[0] || '',
    nazev: (grab(page, 'CZbozi.nazev') || {}).value || '',
    vyrobce: vyrobce ? vyrobce.value : '',
    vyrobceText: vyrobce ? vyrobce.text : '',
    dodavatel: dod ? dod.value : '',
    dodavatelText: dod ? dod.text : '',
    pokladna: (grab(page, 'CPolozka.prodejni') || {}).value || '',
    eshop: (grab(page, 'CPolozka.cena') || {}).value || '',
    vaha: (grab(page, 'CPolozka.vaha') || {}).value || '',
    fotky,
    sklad: '1 ks'
  };
}
(async () => {
  const started = Date.now();
  const skladem = await listSkladem();
  if (skladem.chyba) { callback(skladem); return; }
  const polozky = [];
  for (const row of skladem) {
    const d = await detail(row.id);
    if (d.chyba) { callback(d); return; }
    d.ks = row.ks;
    if (!d.nazev) d.nazev = row.nazev || '';
    polozky.push(d);
  }
  callback({ ms: Date.now() - started, skladem: polozky.length, polozky });
})().catch(err => callback({ chyba: String(err) }));
`;

const ZAPIS_WORK = `
const callback = arguments[arguments.length - 1];
const karty = arguments[0] || [];
const IMPORT = arguments[1];
const KE = arguments[2];
function plain(s) { return (s || '').replace(/\\s+/g, ' ').trim(); }
function grab(html, field) {
  const i = html.indexOf('data-name="' + field + '"');
  if (i < 0) return null;
  const tag = html.slice(i, i + 700);
  const pk = (tag.match(/data-pk="(\\d+)"/) || tag.match(/data-id="(\\d+)"/) || [])[1] || '';
  const crc = (tag.match(/data-crc="(\\d+)"/) || [])[1] || '';
  return pk && crc ? { pk, crc } : null;
}
async function saveItem(zbozi, html, field, value) {
  const meta = grab(html, field);
  if (!meta) return { field, ok: false, chyba: 'pole nenalezeno' };
  const fd = new FormData();
  fd.append('name', field);
  fd.append('id', meta.pk);
  fd.append('crc', meta.crc);
  fd.append('value', value);
  const res = await fetch('/admin/w/Zbozi_Detail/saveItem/?zbozi=' + zbozi, {
    method: 'POST',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
    body: fd
  });
  const text = await res.text();
  let ok = false;
  try { ok = JSON.parse(text).stav === 'ok'; } catch (_) {}
  return { field, ok, text: text.slice(0, 100) };
}
async function kategorie(zbozi, akce, id) {
  const res = await fetch('/admin/w/Zbozi_Kategorie/action/?zbozi=' + zbozi + '&akce=' + akce, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest' },
    body: 'kategorie=' + id
  });
  const text = await res.text();
  let ok = false;
  try { ok = JSON.parse(text).stav === 'ok'; } catch (_) {}
  return { akce, id, ok, text: text.slice(0, 100) };
}
async function cesty(zbozi) {
  const widget = await fetch('/admin/w/Zbozi_Kategorie/display/?zbozi=' + zbozi).then(r => r.text());
  const doc = new DOMParser().parseFromString(widget, 'text/html');
  return [...doc.querySelectorAll('tr')].map(tr => {
    const radio = tr.querySelector('input[name=hlavni]');
    const tds = [...tr.querySelectorAll('td')];
    return radio ? { id: radio.value, main: radio.checked, path: plain(tds[1] ? tds[1].textContent : '') } : null;
  }).filter(Boolean);
}
async function resolveParamValue(paramId, text) {
  if (!text) return null;
  const r = await fetch('/admin/listobjects-hodnota?filter[parametr]=' + paramId);
  const raw = await r.text();
  let data;
  try { data = JSON.parse(raw); } catch (_) { data = null; }
  if (Array.isArray(data)) {
    const fold = (s) => (s || '').toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '');
    const want = fold(text);
    const hit = data.find(x => fold(x.text) === want) || data.find(x => fold(x.text).includes(want));
    return hit ? String(hit.id) : null;
  }
  return null;
}
async function saveParam(zbozi, name, value) {
  const body = new URLSearchParams();
  body.set('name', name);
  body.set('value', value);
  const res = await fetch('/admin/w/Parametr_Vyplnit/action/?typ=zbozi&rel=' + zbozi + '&akce=save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest' },
    body
  });
  const text = await res.text();
  return { name, value, ok: res.ok, text: text.slice(0, 120) };
}
(async () => {
  const started = Date.now();
  const vysledky = [];
  for (const karta of karty) {
    const t0 = Date.now();
    let page = await fetch('/admin/kategorie-' + IMPORT + '/zbozi-' + karta.id).then(r => r.text());
    if (page.includes('name="_username"')) {
      vysledky.push({ kod: karta.kod, id: karta.id, chyba: 'odhlaseno' });
      break;
    }
    const ulozeni = [];
    for (const [field, value] of Object.entries(karta.pole || {})) {
      if (value == null || value === '') continue;
      const row = await saveItem(karta.id, page, field, String(value));
      ulozeni.push(row);
      if (row.ok) page = await fetch('/admin/kategorie-' + IMPORT + '/zbozi-' + karta.id).then(r => r.text());
    }
    const parametry = [];
    for (const p of (karta.parametry || [])) {
      let value = p.value;
      if (!value && p.text) value = await resolveParamValue(p.name, p.text);
      if (!value) {
        parametry.push({ name: p.name, ok: false, chyba: 'hodnota nenalezena', text: p.text || '' });
        continue;
      }
      parametry.push(await saveParam(karta.id, p.name, value));
    }
    const kat = [];
    for (const list of (karta.listy || [])) kat.push(await kategorie(karta.id, 'add', list));
    const ke = String(karta.ke_kontrole || KE);
    const poleOk = ulozeni.every(r => r.ok);
    const paramOk = parametry.every(r => r.ok);
    const listyOk = (karta.listy || []).every(id => true);
    let presunuto = false;
    if (poleOk && paramOk && listyOk) {
      kat.push(await kategorie(karta.id, 'add', ke));
      kat.push(await kategorie(karta.id, 'main', ke));
      let po = await cesty(karta.id);
      for (const c of po) {
        if (c.path.startsWith('!Import')) kat.push(await kategorie(karta.id, 'delete', c.id));
      }
      po = await cesty(karta.id);
      presunuto = po.some(c => c.id === ke && c.main);
    }
    vysledky.push({
      kod: karta.kod,
      id: karta.id,
      ms: Date.now() - t0,
      presunuto,
      ulozeni,
      parametry,
      kat
    });
  }
  callback({ ms: Date.now() - started, vysledky });
})().catch(err => callback({ chyba: String(err) }));
`;

async function buildDriver() {
  const options = new chrome.Options();
  options.addArguments(
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--window-size=1920,1080',
    '--disable-blink-features=AutomationControlled',
  );
  if (process.env.HEADLESS === '1') options.addArguments('--headless=new');
  if (process.env.CHROME_BIN) options.setChromeBinaryPath(process.env.CHROME_BIN);
  return new Builder().forBrowser('chrome').setChromeOptions(options).build();
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const driver = await buildDriver();
  try {
    await driver.manage().setTimeouts({ script: 600000, pageLoad: 120000 });
    console.error('Přihlašuji se (Globus)');
    await loginSymplio(driver, { store: 'globus' });
    await sleep(800);
    if (args.zapis) {
      const payload = await readStdin();
      const karty = payload.karty || [];
      console.error(`Zapisuji ${karty.length} karet`);
      const result = await driver.executeAsyncScript(ZAPIS_WORK, karty, IMPORT, KE_KONTROLE);
      process.stdout.write(`${JSON.stringify(result)}\n`);
      if (result.chyba) process.exitCode = 1;
      return;
    }
    console.error(`List skladem${args.limit ? ` limit ${args.limit}` : ''}`);
    const result = await driver.executeAsyncScript(LIST_WORK, args.limit, IMPORT);
    process.stdout.write(`${JSON.stringify(result)}\n`);
    if (result.chyba) process.exitCode = 1;
  } finally {
    await driver.quit();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
