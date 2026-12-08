# Flexi výplata – know-how (HPP + DPP)

Stav ověřený na Šimon Gabriel, listopad 2026.  
**Automatický zápis zatím nespouštět** – výplaty se dělají manuálně; agent po výzvě jen **zkontroluje**, zda ruční zápis odpovídá očekávanému mapování níže.

Kód: `backend/shifts/flexi_payroll_sync.py`  
Příkaz (až bude OK spouštět): `./scripts/backend-run.sh manage.py sync_flexi_vyplata --mesic YYYY-MM --user <ref> [--apply]`

## Zdroj čísel (app)

Z `build_payroll_preview` / `hpp_dpp` pro daný měsíc a uživatele:

| App pole | Význam |
|----------|--------|
| `fondu_h` | Zákonný fond měsíce (např. 160) |
| `odpracovano_h` | HPP: fyzické hodiny (svátek **ne** 2×). Brigádník: svátek stále 2× do sazby/h |
| Flexi odprac / mzda h | = `odpracovano_h` (stejné fyzické h) |
| `svatek_h` / příplatek | Reálné h na svátku; **100 % odměny** (řádek PŘIPLATEK ZA SVÁTEK), ne navýšení hodin ani ZVLÁŠTNÍ |
| UI „K výplatě“ | `soucet_cista` HPP+DPP ≈ Flexi **dobírka** |
| `smeny_h` | Součet aktivních HPP směn (reálný čas) |
| `dpp_hodiny` / `dpp_hruba` / `dpp_sazba_h` | DPP blok (syntetický) |
| `hpp_hruba` | Cílová HPP hrubá |
| `prescas_*`, `vikend_*`, `svatek_priplatek_hruba` | Příplatky z PP průměru |
| `prumer_dovolena_h` / `priplatek_sazba_h` | Základ příplatků |

Konstanty:

- **ZÁKLAD Kč** = `22400` (min. / referenční tarif na řádku ZÁKLAD)
- **Tarif pro poměrnou mzdu** = `22400` (stejný jako ZÁKLAD ve Flexi)
- Poměrná mzda: `round(22400 / fondu_h × odpracovano_h)` → celé Kč

### Příplatky z průměru (ne pevných 134,40)

Zákon: % z **průměrného hodinového výdělku** (přesčas 25 %, so/ne 10 %, svátek 100 %).  
ABRA i app počítají průměr z předchozího **kalendářního čtvrtletí** (ZP § 354):  
říjen–prosinec → červenec–září atd. (`predchozi_kalendarni_ctvrtleti`, `prumer_dovolena_h`).  
Floor = `22400/fond`. Bez průměru → fallback 134,40 Kč/h.  
Čisté srovnání s Flexi PPP po prvním celém čistém Q (často od dubna 2027, pokud Q4 2026 ještě ladíme).

DPP Kč: zaokrouhlení na celé Kč (1 Kč rozdíl je OK).

## Mapování do Flexi (HPP `1-STANDARD`)

| Flexi složka / pole | Hodiny | `zaklMzd` | `castMzd` |
|---------------------|--------|-----------|-----------|
| **FOND PRACOVNÍ DOBY** | `fondu_h` (160) | — | — |
| **Odpracovaná** (`ODPRACOVÁNO VÝPOČET`, …) | `odpracovano_h` | — | — |
| **FOND V MĚSÍCI** | `smeny_h` | — | — |
| **MĚSÍČNÍ MZDA ZÁKLAD** | 0 | **22400** | 0 |
| **MĚSÍČNÍ MZDA** | `odpracovano_h` | **22400** (tarif) | `22400/fond×h` (+ `castkaHod=140`) |
| **PŘÍPLATEK ZA PŘESČAS** | `prescas_h` | základ % (ABRA) | Kč z průměru × 25 % |
| **PŘÍPLATEK ZA S+N** | `vikend_h` | základ % (ABRA) | Kč z průměru × 10 % |
| **PŘIPLATEK ZA SVÁTEK** | `svatek_h` | — | `svatek_priplatek_hruba` (100 %) |
| **ZVLÁŠTNÍ PŘÍPLATEK** | 0 | — | `zvlastni` **bez** svátku |

Odvody = ze grubtu **castMzd** měsíční mzdy + příplatků (+ DPP). ZÁKLAD se do hrubé nepočítá podruhé.

**Chyba (Gabriel apply):** do `MĚSÍČNÍ MZDA.zaklMzd` se zapsala poměrná částka — správně tam zůstává 22400, poměrná patří jen do `castMzd`.

`zvlastni` = `max(0, hpp_hruba − mesicni_mzda_kc − prescas − vikend − svatek)`.  
Málo hodin → nízká poměrná mzda → zvláštní dorovná na `hpp_hruba`.  
**Nesmí** se do ZVLÁŠTNÍ znovu přičítat svátek (zdvojení s PŘIPLATEK ZA SVÁTEK).

**Součet HPP ve Flexi (pro kontrolu):**  
`MĚSÍČNÍ MZDA` + přesčas + víkend + svátek + zvláštní ≟ `hpp_hruba`  
Řádek **ZÁKLAD 22400 se do součtu nepočítá podruhé** (je referenční tarif).

**UI / API:** tlačítko **→ ABRA** → modal s výběrem osob → `POST /api/shifts/payroll/flexi-sync/`.  
Default `hours_only=true`; `FLEXI_PAYROLL_AUTO_SYNC = False`. Plný sync: CLI `--full`.  
Výběr typu dat (docházka / hodiny / …): roadmap **FX1**.

## Mapování DPP (`2-DPP`)

| Flexi | Hodiny | Kč |
|-------|--------|-----|
| FOND PRACOVNÍ DOBY / FOND V MĚSÍCI | `dpp_hodiny` | — |
| HODINOVÁ MZDA | `dpp_hodiny` | `dpp_hruba` (+ `castkaHod` = sazba) |
| `smena.planovane` | 5×5 h syntetické bloky ve volných dnech (ne překryv HPP) | — |

Pozn.: HPP odpracovaná + DPP hodiny se sčítají víc než reálné směny — DPP je záměrně syntetické.

## Směny HPP

`smena.planovane` = encode aktivních směn z app (`i:startMin:endMin;…`, minuty od 1. dne měsíce).

## Časté chyby (nesměšovat)

1. **Fond ≠ odpracováno** – fond je zákonný (`fondu_h`), odpracovaná je celé `odpracovano_h`.
2. **ZÁKLAD.zaklMzd ≠ MZDA.castMzd** – ZÁKLAD i MZDA mají `zaklMzd=22400`; poměrná částka jen `MZDA.castMzd`.
3. **Shadow / kontrola mzdy** – číst `castMzd`, ne `zaklMzd` (jinak falešné „mzda 22400“).
4. **Příplatky** – samostatné řádky; ABRA průměr (čtvrtletí) vs app `prumer_dovolena_h`. Po zápisu hodin spustit **Vypočti mzdy**.
5. **Zvláštní příplatek** – dopočíst, ať HPP hrubá = cíl z app (jinak čistá nesedí).
6. **API práva `restapimajakcom`** – občas `akcePristupOdepren` na mzdy; FA přitom funguje. Retry; ne Super uživatel.
7. **`osoba` ≠ `osoba-hlavicka`** – evidence `mzda` bere `osoba` id; `mzdova-slozka` / `smena` / `pracovni-pomer` berou **osoba-hlavicka**. U Vinklera: osoba=129, hlav=128 (Kováčik má obojí 7). Sync musí volat `resolve_flexi_osoba_ids`. Zápis do špatného id edituje jiného člověka (Altman).

## Shadow / hours-only ladění (preferované)

Cíl: **neiterovat příplatky**. Do ABRY jdou jen vstupy; průměr + příplatky + odvody dopočítá ABRA.

```bash
# Všichni HPP za měsíc — jen čtení
./scripts/backend-run.sh manage.py shadow_flexi_vyplata --mesic 2026-11

# Jeden člověk
./scripts/backend-run.sh manage.py shadow_flexi_vyplata --mesic 2026-11 --user gabriel
```

1. **APP vstupní vrstva** (fond, odpracováno, ZÁKLAD 22400, měsíční mzda 22400/fond×h, DPP, směny).
2. Ve Flexi vyplnit / nechat jen tyto vstupy; **nepřepisovat** přesčas/víkend/svátek.
3. ABRA spočítá PP průměr a příplatky.
4. `shadow_flexi_vyplata` ukáže DIFF Flexi−app (vstupy + reference příplatků).
5. Z delty HPP hrubé/čisté odvodit **zvláštní**, ne další kolo % příplatků.
6. `--apply` / plný sync až po OK shadow.

## Manuální workflow (starší)

1. Účetní vyplní výplatu ve Flexi ručně.
2. Agent: `shadow_flexi_vyplata` nebo dry-run `sync_flexi_vyplata` — **porovná**, nezapisuje.
3. Zápis jen s výslovným `--apply`.

## Příklad (Gabriel 2026-11) – ověřený stav

| Položka | Hodnota |
|---------|---------|
| Fond | 160 h |
| Odpracovaná HPP | 225,5 h fyzických (+ 12 h svátek → 100 % příplatek; DPP ~25 h synteticky) |
| ZÁKLAD | 160 h / 22 400 Kč |
| MĚSÍČNÍ MZDA | 225,5 h / poměrná (= 22400/160×225,5); starší apply měl 237,5 h (=2× svátek) |
| Přesčas / víkend / svátek | z PP průměru (dříve fix 134,40) |
| Zvláštní | dopočet do `hpp_hruba` |
| HPP hrubá | 52 748 Kč |
| DPP | 25 h / 11 999 Kč |

## Svátek ve Flexi

App i Flexi: HPP `odpracovano_h` = **fyzické hodiny**; svátek fond nenavyšuje.  
Když `svatek_h=0` (nebyl v práci), vynulovat i `SVÁTEK` + `PŘIPLATEK ZA SVÁTEK`.  
Když pracoval: 100 % odměny do `PŘIPLATEK ZA SVÁTEK` / ZVLÁŠTNÍ — **fond hodin se nenavyšuje**.  
Brigádník v app: svátek stále 2× do hodinové mzdy (nemá HPP příplatek 100 %).

Povinné hodinové řádky (jinak ABRA nechá staré `HODINY MĚSÍC` a nafoukne hrubou):  
`ODPRACOVÁNO VÝPOČET`, `ODPRAC.HODINY MĚSÍC`, `ODPRAC.HOD MĚS SP`, `HODINY MĚSÍC` (+ DPP stejně).  
Po zápisu vždy **Vypočti mzdy**.

## Shadow 2026-11 – po opravě kolonky `castMzd` vs `zaklMzd`

| Osoba | Vstupy (fond/odprac/mzda.cast/DPP) | Poznámka |
|-------|-------------------------------------|----------|
| Kolarčík | OK (180h → cast 25200, zakl 22400) | Příplatky jen ABRA průměr (−95/−114) |
| Smolík | hodiny −2.5 → mzda −350 (=140×2.5) | Vzorec sedí, liší se vstup hodin |
| Vinkler | app 165h/23100 (=screenshot); Flexi 186.5h | Jiná docházka ve Flexi, ne vzorec |
| Gabriel | hodiny OK; **zaklMzd=35625** (špatný apply) | Opravit: zakl=22400, cast=33250 |

App ASSERT u většiny: DPP směny ≠ `dpp_hodiny` a/nebo vstupní hrubá ≠ hpp+dpp — shadow **neblokuje** Flexi GET.
