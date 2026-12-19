<img src="custom_components/italgas/brand/icon@2x.png" alt="" width="128" align="right">

# Italgas per Home Assistant

Integrazione custom che scarica le letture del contatore gas da
[MyItalgas](https://clienti.italgas.it/clienti/) o
[MyToscanaEnergia](https://clienti.toscanaenergia.eu/clienti/).
L'integrazione accede al portale selezionato e usa la ricerca delle letture
e l'esportazione CSV del sito.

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
- al primo avvio cerca fino a dieci anni di storico, fermandosi al primo intervallo vuoto;
- agli aggiornamenti successivi aggiunge solo le letture nuove.

Per usarla: Impostazioni → Dashboard → Energia → Consumo gas → aggiungi
**Gas <PdR>** (non il sensore "Lettura contatore", che registrerebbe i consumi
nel giorno in cui HA scarica la lettura e non nel mese corretto).

Su MyItalgas un calo della lettura viene interpretato come una sostituzione
del contatore, con ripartenza da zero.

### MyToscanaEnergia

Per questo portale l'integrazione usa solo le righe CSV di tipo **Telelettura**
che chiudono un mese già concluso. Scarta stime, autoletture e rilevazioni
intermedie. Due righe identiche valgono una sola lettura.

Il primo import usa la serie più recente di mesi consecutivi con la stessa
matricola. La prima lettura serve come riferimento. Se ad esempio manca aprile,
la lettura di maggio diventa il nuovo punto di partenza e il primo consumo
calcolabile è quello di giugno. In questo modo il grafico evita di sommare
aprile e maggio in un solo mese.

Gli aggiornamenti verificano la corrispondenza con l'ultimo indice importato.
Una discontinuità tra questo indice e i nuovi dati, un calo, un cambio di
matricola o valori discordanti per la stessa data bloccano l'aggiornamento.
Lo storico già registrato rimane disponibile.
Se si ripristina Home Assistant da un backup, occorre ripristinare insieme
al Recorder anche i dati dell'integrazione in `.storage`. Contengono la
matricola necessaria a verificare la continuità con lo storico.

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

Scegli il **Portale** per cui hai le credenziali. Se hai più forniture,
indica il PdR da importare. Lasciandolo vuoto viene usata la prima fornitura.
Chi ha già configurato Italgas continua a usare MyItalgas automaticamente.
Gli identificativi dei sensori e delle statistiche restano legati al PdR.
Per evitare doppi conteggi, usa una sola fonte per lo stesso PdR in Energia.

## Sviluppo / test
```bash
python3 -m venv .venv && .venv/bin/pip install aiohttp beautifulsoup4
# compila credentials.json (escluso da git)
.venv/bin/python scripts/test_italgas.py --login   # solo login
.venv/bin/python scripts/test_italgas.py           # login + letture
```
Per provare MyToscanaEnergia, aggiungi `"portal": "toscana_energia"` in
`credentials.json` insieme a `username`, `password` e all'eventuale `pdr`.
Lo script e il test sul portale reale usano MyItalgas se manca `portal`.
Lo script salva le pagine HTML e i CSV in `debug/`. Questi file e
`credentials.json` contengono dati riservati e vanno tenuti in locale.

Test dentro Home Assistant. Parsing, statistiche e config flow girano offline su
fixture sintetiche; il test end-to-end usa `credentials.json` e il portale reale
(saltato se il file manca):
```bash
python3 -m venv .venv-test && .venv-test/bin/pip install pytest-homeassistant-custom-component beautifulsoup4
.venv-test/bin/python -m pytest -q
```
