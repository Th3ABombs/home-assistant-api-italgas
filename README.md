<img src="custom_components/italgas/brand/icon@2x.png" alt="" width="128" align="right">

# Italgas per Home Assistant

Integrazione custom che legge le letture del contatore gas dal portale
[clienti.italgas.it](https://clienti.italgas.it). Il portale non ha API pubbliche:
l'integrazione fa login e legge la pagina `ricercaLetture.action` (scraping).

## Sensori
- **Lettura contatore** (m³, solo valore attuale: lo storico è nella statistica descritta sotto)
- **Data ultima lettura**
- **Consumo ultimo periodo** (differenza tra le ultime due letture, con storico negli attributi)

Aggiornamento: le letture sono mensili (datate a fine mese), quindi il portale
viene contattato solo quando serve:
- se c'è già la lettura di fine mese precedente, nessun accesso fino al mese dopo;
- quando una lettura è attesa, al massimo un accesso al giorno finché non compare;
- le letture sono salvate su disco, quindi un riavvio di HA non causa accessi.

## Statistiche storiche (dashboard Energia)
Oltre ai sensori, l'integrazione importa le letture come statistica esterna
`italgas:gas_<PdR>` (nome "Gas <PdR>"), datata al giorno reale di ogni lettura:
- al primo avvio scarica tutto lo storico disponibile sul portale;
- agli aggiornamenti successivi aggiunge solo le letture nuove.

A ogni download, l'integrazione confronta gli indici del contatore con
quelli già registrati per le stesse date. Se il portale rettifica una lettura
o restituisce dati più vecchi dell'ultimo indice salvato, l'aggiornamento
si ferma. Verifica la data segnalata e confronta le letture del portale
con le statistiche in Home Assistant prima di correggere lo storico.

Dopo aver inviato nuovi consumi o costi al Recorder, l'integrazione rilegge
le statistiche e verifica date, valori e cumulativi. Se la conferma manca,
segnala un errore. All'aggiornamento successivo riparte dai dati presenti
nel Recorder. Le letture già confermate restano in cache anche se fallisce
il salvataggio dei soli costi.
Al riavvio l'integrazione attende che Home Assistant abbia completato
l'avvio per permettere al Recorder di elaborare le scritture.

Per usarla: Impostazioni → Dashboard → Energia → Consumo gas → aggiungi
**Gas <PdR>** (non il sensore "Lettura contatore", che registrerebbe i consumi
nel giorno in cui HA scarica la lettura e non nel mese corretto).

Se la lettura scende (contatore sostituito) il nuovo contatore viene considerato
ripartito da zero.

## Stima dei costi (facoltativa)
Da Impostazioni → Dispositivi e servizi → Italgas → **Configura** si inseriscono i
prezzi della bolletta:
- **Prezzo vendita gas** (€/Smc): "spesa per la vendita di gas naturale";
- **Rete e oneri di sistema** (€/Smc): prezzo medio della "spesa per la rete e gli oneri generali di sistema";
- **Quota fissa mensile** (€/mese): vendita + rete;
- **Prezzi validi dal**: data di inizio delle condizioni economiche;
- **Coefficiente C** e **zona accise** (Nord / Centro-Sud).

Per ogni mese il costo è
`(quota fissa + Smc × (gas + rete) + accisa) × (1 + IVA)`, con accisa a scaglioni
sul consumo progressivo dell'anno solare (0–120, 120–480, 480–1560, oltre 1560 Smc)
e IVA al 10% sui primi 480 Smc dell'anno e al 22% oltre.

Vengono creati il sensore **Costo ultimo periodo** (storico negli attributi) e la
statistica esterna `italgas:gas_cost_<PdR>` ("Costo gas <PdR>", in EUR): nella
dashboard Energia, sulla fonte gas scegli "Usa un'entità che tiene traccia dei costi
totali" e seleziona **Costo gas <PdR>**.

I costi partono dalla data "Prezzi validi dal". Quando cambiano i prezzi (es. a fine
offerta) aggiorna le opzioni: i mesi già importati restano con il prezzo precedente,
i nuovi usano quello aggiornato.

Icona originale (non il logo ufficiale Italgas: l'integrazione non è affiliata a Italgas),
generata con `scripts/make_brand.py`.

## Installazione
Copia `custom_components/italgas` in `<config>/custom_components/`, riavvia HA e
aggiungi l'integrazione "Italgas" da Impostazioni → Dispositivi e servizi.

## Sviluppo / test
```bash
python3 -m venv .venv && .venv/bin/pip install aiohttp beautifulsoup4
# compila credentials.json (escluso da git)
.venv/bin/python scripts/test_italgas.py --login   # solo login
.venv/bin/python scripts/test_italgas.py           # login + letture
```
Le pagine HTML scaricate vengono salvate in `debug/` per analizzare la struttura.

Test dentro Home Assistant. Parsing, statistiche e config flow girano offline su
fixture sintetiche; il test end-to-end usa `credentials.json` e il portale reale
(saltato se il file manca):
```bash
python3 -m venv .venv-test && .venv-test/bin/pip install pytest-homeassistant-custom-component beautifulsoup4
.venv-test/bin/python -m pytest -q
```
