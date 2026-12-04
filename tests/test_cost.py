"""Test offline della stima dei costi."""
import calendar
from datetime import date

import pytest

from custom_components.italgas.api import Reading
from custom_components.italgas.coordinator import (
    build_cost_statistics,
    pricing_from_options,
    reading_start,
)
from custom_components.italgas.cost import Pricing, months_between, period_costs

# prezzi e consumi d'esempio (offerta a prezzo fisso dal 01/06/2026)
PRICING = Pricing(gas=0.40, network=0.27, fixed_monthly=14.0, start=date(2026, 6, 1))
# consumi mensili gen-ott 2026 (Smc), progressivo a fine ottobre 667 (> 480)
MONTHLY_2026 = [280, 160, 110, 30, 20, 12, 6, 9, 15, 25]


def _readings(monthly, year=2026, start_value=1000.0) -> list[Reading]:
    out = [Reading(date(year - 1, 12, 31), start_value)]
    v = start_value
    for m, c in enumerate(monthly, 1):
        v += c
        out.append(Reading(date(year, m, calendar.monthrange(year, m)[1]), v))
    return out


def test_bimonthly_bill():
    # bolletta set-ott: oltre i 480 Smc annui -> accisa 0,17 e IVA 22% su tutto
    costs = period_costs(_readings(MONTHLY_2026), PRICING)
    sep_oct = [c for c in costs if c.end.month in (9, 10)]
    assert [c.smc for c in sep_oct] == [15, 25]
    expected = (2 * 14.0 + 40 * (0.40 + 0.27 + 0.17)) * 1.22
    assert sum(c.cost for c in sep_oct) == pytest.approx(expected, abs=0.02)


def test_only_from_price_start():
    costs = period_costs(_readings(MONTHLY_2026), PRICING)
    assert [c.end.month for c in costs] == [6, 7, 8, 9, 10]
    assert costs[0].start == date(2026, 5, 31)


def test_excise_and_vat_brackets_from_january():
    p = Pricing(gas=0, network=0, fixed_monthly=0, start=date(2026, 1, 1))
    # 100 Smc: tutto nel 1° scaglione (0,044) con IVA 10%
    jan = period_costs(_readings([100]), p)[0]
    assert jan.cost == pytest.approx(100 * 0.044 * 1.10, abs=0.01)
    # 400 Smc: 120 a 0,044 + 280 a 0,175, tutto con IVA 10%
    jan = period_costs(_readings([400]), p)[0]
    assert jan.cost == pytest.approx((120 * 0.044 + 280 * 0.175) * 1.10, abs=0.01)
    # secondo mese a cavallo dei 480: 80 Smc al 10%, 120 al 22%
    feb = period_costs(_readings([400, 200]), p)[1]
    excise = 80 * 0.175 + 120 * 0.170
    vat = 0.10 * 80 / 200 + 0.22 * 120 / 200
    assert feb.cost == pytest.approx(excise * (1 + vat), abs=0.01)


def test_brackets_reset_each_year():
    p = Pricing(gas=0, network=0, fixed_monthly=10, start=date(2026, 1, 1))
    readings = [
        Reading(date(2025, 11, 30), 0),
        Reading(date(2025, 12, 31), 1000),  # 2025 ben oltre i 480 Smc
        Reading(date(2026, 1, 31), 1000),  # gennaio 2026 senza consumi
    ]
    jan = period_costs(readings, p)[0]
    assert jan.cost == pytest.approx(10 * 1.10)  # di nuovo IVA agevolata


def test_coefficient_and_meter_replacement():
    p = Pricing(gas=1, network=0, fixed_monthly=0, start=date(2026, 1, 1), coeff_c=1.02)
    readings = [
        Reading(date(2026, 4, 30), 3000),
        Reading(date(2026, 5, 31), 5),  # contatore nuovo: 5 m³ dall'installazione
    ]
    (c,) = period_costs(readings, p)
    assert c.smc == pytest.approx(5.1)


def test_months_between():
    assert months_between(date(2026, 8, 31), date(2026, 9, 30)) == 1
    assert months_between(date(2026, 1, 31), date(2026, 3, 31)) == 2
    assert months_between(date(2026, 1, 15), date(2026, 2, 14)) == pytest.approx(30 * 12 / 365)


def test_build_cost_statistics_first_and_incremental():
    costs = period_costs(_readings(MONTHLY_2026), PRICING)
    stats = build_cost_statistics(costs, None, None)
    # riga a zero sulla lettura che apre il primo periodo, poi una per mese
    assert stats[0]["start"] == reading_start(date(2026, 5, 31))
    assert stats[0]["sum"] == 0
    assert len(stats) == len(costs) + 1
    assert stats[-1]["sum"] == pytest.approx(sum(c.cost for c in costs), abs=0.01)

    last = stats[-2]
    more = build_cost_statistics(costs, last["start"], last["sum"])
    assert len(more) == 1
    assert more[0]["sum"] == stats[-1]["sum"]
    assert build_cost_statistics(costs, stats[-1]["start"], stats[-1]["sum"]) == []


def test_pricing_from_options():
    assert pricing_from_options({}) is None
    assert pricing_from_options({"price_gas": 0.4}) is None
    p = pricing_from_options(
        {
            "price_gas": 0.40,
            "price_network": 0.27,
            "fixed_monthly": 14.0,
            "price_start": "2026-06-01",
            "coeff_c": 1.0,
            "excise_zone": "nord",
        }
    )
    assert p == PRICING
