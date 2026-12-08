# Účetní automatizace – postup a checklist (shadow)

Cíl: projít s účetní **jen kontrolu**, bez rozbití Flexi.  
Zápis do Flexi se dělá až po odsouhlasení konkrétního řádku.

**Pravidla bezpečnosti**

- Default = shadow / dry-run (jen čtení).
- Mění se jen **existující** pohyb, který ještě **nemá** cílový protiúčet.
- Když protiúčet už sedí → **nic neměnit**.
- Nové doklady se v této fázi **nezakládají**.
- Platbu faktury vždy konzultovat s p. Bajtkem (systém neschvaluje platby).

---

## A. Co už systém umí (fáze 1)

| Oblast | Stav |
|--------|------|
| Návrh předkontace banka/pokladna | hotovo |
| Shadow test proti Flexi | hotovo |
| Zápis protiúčtu po ručním potvrzení | hotovo (zatím nepouštět hromadně) |
| Přijaté FA – návrh + založení po potvrzení | hotovo dříve |
| Výkupy / bazar návrh / uzávěrka DPH checklist | hotovo dříve |

**Ještě ne (další fáze):** vydané FA, Allegro VF, Zásilkovna zápočet/FA, hlášení obratu, mzdy UI, odeslání DPH.

---

## B. Shadow test – příkazy

Z kořene repa:

```bash
# 1) Seznam návrhů (lokálně, rychlé)
./scripts/backend-run.sh manage.py preview_banka_prekontace --limit 30

# 2) Shadow: čte Flexi, nic nezapisuje
./scripts/backend-run.sh manage.py preview_banka_prekontace --shadow --limit 40

# 3) Jeden konkrétní pohyb (před schůzkou s účetní)
./scripts/backend-run.sh manage.py preview_banka_prekontace --id ID_POLOZKY

# 4) Až po OK účetní – JEDEN zápis
./scripts/backend-run.sh manage.py preview_banka_prekontace --id ID_POLOZKY --apply
# při více shodách:
./scripts/backend-run.sh manage.py preview_banka_prekontace --id ID_POLOZKY --apply --flexi-id FLEXI_ID
```

UI: **Finance → Účetní → Předkontace** (náhled → teprve pak „Zapsat protiúčet“).

### Význam shadow stavů

| Stav | Význam | Akce s účetní |
|------|--------|----------------|
| `uz_hotovo` / HOTOVÓ | Ve Flexi už je správný protiúčet | Přeskočit |
| `lze_zapsat` / LZE | Jedna neúplná shoda | Ověřit → případně `--apply` |
| `vice_shod` / VÍCE | Více pohybů ve Flexi | Ručně vybrat `flexi_id` |
| `nenalezeno` / ??? | Ve Flexi pohyb nenašel | Doplnit/párovat ručně, ne apply naslepo |
| `flexi_chyba` | Chyba API | Opravit přístup, znovu shadow |

---

## C. Checklist sezení s účetní (step by step)

### 0. Příprava (5 min)

- [ ] Otevřít Flexi (jen prohlížení)
- [ ] Otevřít MobilMajak → Finance → Účetní → Předkontace
- [ ] Spustit shadow:  
  `./scripts/backend-run.sh manage.py preview_banka_prekontace --shadow --limit 40`
- [ ] Zapsat si počet: HOTOVÓ / LZE / VÍCE / ???

### 1. Denní banka – předkontace (fáze 1)

Projít **jen řádky LZE** (max 1–3 na první sezení).

Pro každý řádek:

- [ ] V Majáku: popis, částka, datum, návrh účtu
- [ ] Ve Flexi: najít stejný pohyb (VS / popis / datum)
- [ ] Ověřit, že protiúčet je prázdný nebo jiný než návrh
- [ ] Shoda s manuálem?

| Text v bance | Očekávaný účet | OK? |
|---------------|----------------|-----|
| Comgate / CZxxxxx | 315920 | [ ] |
| Global payments | 315800 | [ ] |
| Kashung | 365040 | [ ] |
| Výkupka | 504200 | [ ] |
| Codaruina (převod, ne splátka) | 261222 | [ ] |
| Vklad pokladnou / na účet | 261001 | [ ] |
| Odvod / převod pokladen | 261444 | [ ] |
| Storno | 311001 | [ ] |

**Rozhodnutí u 1. kandidáta LZE**

- [ ] Účetní potvrzuje účet: _______
- [ ] Flexi id: _______
- [ ] Zápis **neprovádět** na prvním sezení / **provést apply** (zakroužkovat)
- [ ] Po apply: ve Flexi znovu otevřít pohyb a zkontrolovat protiúčet
- [ ] Výsledek: OK / vrátit / poznámka: _______

### 2. Pokladna – předkontace (fáze 1)

- [ ] Výdej zboží tuzemsko → 504001, DPH 40-41, KH B.2-3
- [ ] Výdej zboží EU → 504001, DPH 03-04/43-44, KH A.2
- [ ] Spotřeba → 501 (+ DPH dle manuálu)
- [ ] Repre → 513, DPH 0
- [ ] Výkupka z pokladny → 504200
- [ ] Shadow stav u pokladních = LZE / HOTOVÓ / ??? (zapsat)

### 3. Přijaté faktury (už existující modul)

- [ ] Fronta Kontrola FA: OCR sedí?
- [ ] Výjimky: Valouchová = pokladna, Bakr/Comgate = archiv, Senimo = fyzický doklad
- [ ] Známý dodavatel → návrh MD/DPH/KH
- [ ] **Neznámý dodavatel** zůstává ve frontě (bez zápisu)
- [ ] Založení ve Flexi jen po ručním „Založit ve Flexi“

### 4. Výkupy a bazar (už existující návrh)

- [ ] Uzávěrka: počet řádků DPH 0 %
- [ ] Jen telefon → 604200
- [ ] Telefon + příslušenství → 604001 + pak 604200
- [ ] Bazar + doprava → doprava 0 %
- [ ] Nejasné účtenky ve frontě
- [ ] Tři interní doklady (nákup / zisk / DPH−) – jen kontrola čísel, zápis později

### 5. Co ještě neautomatizovat na tomto sezení

- [ ] Vydané FA (SK / tuzemsko / Allegro)
- [ ] Zásilkovna zápočet a FA provizí
- [ ] Hlášení obratu Přerov / Globus
- [ ] Podání DPH / ADIS / datovka
- [ ] Mzdy a odvody

### 6. Závěr sezení

- [ ] Kolik shadow LZE bylo: ___
- [ ] Kolik apply provedeno: ___ (cíl prvního sezení: 0 nebo 1)
- [ ] Chybné návrhy (opravit pravidlo): _______
- [ ] Další fáze k buildu: 2 vydané FA / 3 Zásilkovna / 4 obraty (zakroužkovat)
- [ ] Podpis / datum: _______

---

## D. Pořadí dalších fází (až po OK fáze 1)

1. Banka + pokladna předkontace ← **teď**
2. Vydané FA + Allegro (shadow → apply 1 doklad)
3. Zásilkovna zápočet + FA
4. Hlášení obratu Přerov/Globus (draft mailu)
5. DPH export checklist + kontrola bazaru vs FA
6. Mzdy UI na existující Flexi sync

Každá fáze: **shadow checklist → 1 reálný apply po souhlasu → teprve pak víc.**
