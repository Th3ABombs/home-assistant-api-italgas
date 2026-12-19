"""Verifica delle importazioni con il Recorder reale, senza accesso al portale."""
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import CoreState
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.italgas import async_setup_entry
from custom_components.italgas.api import ItalgasClient, Reading
from custom_components.italgas.const import DOMAIN
from custom_components.italgas.coordinator import _check_overlap, reading_start
from custom_components.italgas.cost import Pricing

PDR = "00000000000001"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


@pytest.mark.parametrize("state", [CoreState.not_running, CoreState.starting])
async def test_setup_waits_until_started(hass, state):
    with patch.object(hass, "state", state), patch.object(ItalgasClient, "get_readings") as fetch:
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, MockConfigEntry(domain=DOMAIN))
        fetch.assert_not_called()


async def test_recorder_overlap_and_write_confirmation(recorder_mock, hass):
    end = dt_util.now().date().replace(day=1) - timedelta(days=1)
    previous = end.replace(day=1) - timedelta(days=1)
    first = previous.replace(day=1) - timedelta(days=1)
    initial = [Reading(first, 100), Reading(previous, 110)]
    complete = [*initial, Reading(end, 122)]
    stat_id = f"italgas:gas_{PDR}"
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=PDR,
        data={"username": "example", "password": "fake", "pdr": PDR},
    )
    entry.add_to_hass(hass)

    async def stored():
        await async_wait_recording_done(hass)

        def read():
            return statistics_during_period(
                hass, reading_start(first), None, {stat_id}, "hour", None, {"state", "sum"}
            ).get(stat_id, [])

        return await get_instance(hass).async_add_executor_job(read)

    with patch.object(ItalgasClient, "get_readings", autospec=True, return_value=initial) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = entry.runtime_data
        original = await stored()
        assert [(r["state"], r["sum"]) for r in original] == [(100, 0), (110, 10)]
        assert coordinator._cache == initial

        # La rettifica riguarda il primo mese, mentre l'ultimo indice coincide.
        fetch.return_value = [Reading(first, 101), initial[1], complete[2]]
        coordinator._last_fetch = None
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert first.isoformat() in str(coordinator.last_exception)
        assert coordinator._cache == initial
        assert await stored() == original

        # Il portale restituisce solo un vecchio indice.
        fetch.return_value = initial[:1]
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert coordinator._cache == initial

        # Una scrittura persa non deve far avanzare la cache.
        fetch.return_value = complete
        with patch("custom_components.italgas.coordinator.async_add_external_statistics") as write:
            await coordinator.async_refresh()
            write.assert_called_once()
        assert not coordinator.last_update_success
        assert coordinator._last_fetch is None
        assert coordinator._cache == initial
        assert await stored() == original

        # Ripresa ordinaria e ripetizione senza duplicati.
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator._cache == complete
        updated = await stored()
        assert [(r["state"], r["sum"]) for r in updated] == [(100, 0), (110, 10), (122, 22)]
        coordinator._last_fetch = None
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert await stored() == updated
        await hass.config_entries.async_unload(entry.entry_id)


async def test_cost_write_retry_uses_confirmed_readings(recorder_mock, hass):
    end = dt_util.now().date().replace(day=1) - timedelta(days=1)
    start = end.replace(day=1) - timedelta(days=1)
    rows = [Reading(start, 100), Reading(end, 125)]
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=PDR,
        data={"username": "example", "password": "fake", "pdr": PDR},
    )
    entry.add_to_hass(hass)
    with patch.object(ItalgasClient, "get_readings", autospec=True, return_value=rows) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = entry.runtime_data
        coordinator.pricing = Pricing(gas=0.4, network=0.2, fixed_monthly=5, start=start)
        with patch("custom_components.italgas.coordinator.async_add_external_statistics") as write:
            await coordinator.async_refresh()
            assert not coordinator.last_update_success
            write.assert_called_once()
            assert write.call_args.args[1]["statistic_id"] == coordinator.cost_statistic_id

        await coordinator.async_refresh()
        assert coordinator.last_update_success
        costs = await coordinator._snapshot(coordinator.cost_statistic_id, reading_start(start))
        assert len(costs) == 2
        assert costs[reading_start(end).timestamp()][1] == coordinator.costs()[0].cost

        # Un nuovo prezzo non deve alterare i costi già registrati.
        coordinator.pricing = Pricing(gas=0.9, network=0.2, fixed_monthly=5, start=start)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert await coordinator._snapshot(coordinator.cost_statistic_id, reading_start(start)) == costs
        fetch.assert_awaited_once()
        await hass.config_entries.async_unload(entry.entry_id)


def test_older_period_and_meter_replacement():
    day = date(2026, 3, 31)
    recorded = {reading_start(day).timestamp(): (1234, 500)}
    # Un nuovo contatore o un download senza sovrapposizioni restano ammessi.
    new = Reading(date(2026, 4, 30), 5)
    _check_overlap([new], recorded)
    _check_overlap([Reading(day, 1234), new], recorded)
    with pytest.raises(UpdateFailed):
        _check_overlap([Reading(day, 1234.001), new], recorded)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf")])
def test_invalid_reading(value):
    with pytest.raises(UpdateFailed):
        _check_overlap([Reading(date(2026, 2, 28), value)], {})
