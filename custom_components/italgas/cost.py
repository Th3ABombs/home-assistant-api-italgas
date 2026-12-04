"""Stima del costo del gas a partire dalle letture (bolletta domestica italiana).

Non importa nulla di Home Assistant, come `api.py`.

Per ogni periodo tra due letture consecutive:
    imponibile = quota fissa × mesi
               + Smc × (prezzo gas + prezzo rete e oneri)
               + accisa (a scaglioni sul consumo progressivo dell'anno solare)
    costo      = imponibile + IVA (10% sui primi 480 Smc dell'anno, poi 22%)
dove Smc = m³ letti × coefficiente C.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from .api import Reading

# Accisa gas uso civile (€/Smc) per scaglione di consumo annuo: (fino a Smc, aliquota)
EXCISE_BRACKETS: dict[str, tuple[tuple[float, float], ...]] = {
    "nord": ((120, 0.044), (480, 0.175), (1560, 0.170), (float("inf"), 0.186)),
    "centro_sud": ((120, 0.038), (480, 0.135), (1560, 0.120), (float("inf"), 0.150)),
}
VAT_REDUCED_SMC = 480  # Smc/anno con IVA agevolata
VAT_REDUCED = 0.10
VAT_FULL = 0.22


@dataclass(frozen=True)
class Pricing:
    gas: float  # €/Smc, spesa per la vendita (materia prima)
    network: float  # €/Smc, spesa per la rete e gli oneri di sistema
    fixed_monthly: float  # €/mese, quota fissa totale (vendita + rete)
    start: date  # primo giorno in cui valgono questi prezzi
    coeff_c: float = 1.0
    excise_zone: str = "nord"


@dataclass(frozen=True)
class PeriodCost:
    start: date  # data della lettura iniziale (il periodo copre i giorni successivi)
    end: date  # data della lettura finale
    smc: float
    cost: float  # € IVA inclusa


def _is_month_end(d: date) -> bool:
    return d.day == calendar.monthrange(d.year, d.month)[1]


def months_between(a: date, b: date) -> float:
    """Mesi tra due letture: esatti se entrambe a fine mese, altrimenti pro rata."""
    if _is_month_end(a) and _is_month_end(b):
        return float((b.year - a.year) * 12 + b.month - a.month)
    return (b - a).days * 12 / 365


def _split(smc: float, used: float, limits: list[tuple[float, float]]) -> float:
    """Somma di smc × aliquota, ripartendo i consumi tra gli scaglioni."""
    total, lower = 0.0, 0.0
    for upper, rate in limits:
        lo, hi = max(used, lower), min(used + smc, upper)
        if hi > lo:
            total += (hi - lo) * rate
        lower = upper
    return total


def period_costs(readings: list[Reading], pricing: Pricing) -> list[PeriodCost]:
    """Costo di ogni periodo tra letture consecutive a partire da pricing.start.

    I consumi precedenti a pricing.start contano comunque per gli scaglioni
    annuali di accisa e IVA, ma non generano costi.
    """
    excise = list(EXCISE_BRACKETS[pricing.excise_zone])
    vat = [(VAT_REDUCED_SMC, 1.0), (float("inf"), 0.0)]  # quota di Smc al 10%
    out: list[PeriodCost] = []
    year_used: dict[int, float] = {}
    for prev, cur in zip(readings, readings[1:]):
        delta = cur.value - prev.value
        if delta < 0:  # contatore sostituito: il nuovo riparte da zero
            delta = cur.value
        smc = delta * pricing.coeff_c
        # il periodo copre i giorni da prev.date+1 a cur.date: anno solare del
        # suo ultimo giorno "pieno" (una lettura al 01/01 chiude dicembre)
        year = (cur.date - timedelta(days=1)).year
        used = year_used.get(year, 0.0)
        year_used[year] = used + smc
        if prev.date + timedelta(days=1) < pricing.start:
            continue

        net = (
            pricing.fixed_monthly * months_between(prev.date, cur.date)
            + smc * (pricing.gas + pricing.network)
            + _split(smc, used, excise)
        )
        if smc > 0:
            reduced = _split(smc, used, vat) / smc
        else:
            reduced = 1.0 if used < VAT_REDUCED_SMC else 0.0
        vat_rate = VAT_REDUCED * reduced + VAT_FULL * (1 - reduced)
        out.append(PeriodCost(prev.date, cur.date, round(smc, 3), round(net * (1 + vat_rate), 2)))
    return out
