"""Costanti dell'integrazione Italgas."""
from datetime import timedelta

DOMAIN = "italgas"
CONF_PDR = "pdr"
CONF_PORTAL = "portal"
# Ogni quanto il coordinator si "sveglia". Il portale viene contattato solo se
# manca la lettura del mese precedente e comunque al massimo ogni MIN_FETCH_INTERVAL.
DEFAULT_SCAN_INTERVAL = timedelta(hours=6)
MIN_FETCH_INTERVAL = timedelta(hours=24)
# al primo avvio scarica fino a N anni di storico (si ferma prima se il portale
# non ha dati più vecchi)
HISTORY_YEARS = 10

# Opzioni per la stima dei costi (vuote = costi disattivati)
CONF_PRICE_GAS = "price_gas"  # €/Smc spesa per la vendita
CONF_PRICE_NETWORK = "price_network"  # €/Smc spesa per la rete e oneri di sistema
CONF_FIXED_MONTHLY = "fixed_monthly"  # €/mese quota fissa totale
CONF_PRICE_START = "price_start"  # data da cui valgono i prezzi
CONF_COEFF_C = "coeff_c"  # coefficiente di conversione m³ -> Smc
CONF_EXCISE_ZONE = "excise_zone"  # "nord" | "centro_sud"
