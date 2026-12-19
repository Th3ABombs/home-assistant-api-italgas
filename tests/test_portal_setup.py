"""Test offline di caricamento e importazione nel Recorder di Home Assistant."""
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.italgas.api import DEFAULT_PORTAL, TOSCANA_ENERGIA, ItalgasClient, Reading
from custom_components.italgas.const import DOMAIN
from custom_components.italgas.coordinator import reading_start

PDR = "00000000000001"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Avvia il Recorder prima di hass."""
    yield


@pytest.mark.parametrize("portal", [None, DEFAULT_PORTAL, TOSCANA_ENERGIA])
async def test_setup_import_and_refresh(recorder_mock, hass, portal):
    data = {"username": "example", "password": "fake", "pdr": PDR}
    if portal is not None:
        data["portal"] = portal
    entry = MockConfigEntry(domain=DOMAIN, unique_id=PDR, data=data)
    entry.add_to_hass(hass)
    today = dt_util.now().date()
    end = today.replace(day=1) - timedelta(days=1)
    mid = end.replace(day=1) - timedelta(days=1)
    prev = mid.replace(day=1) - timedelta(days=1)
    rows = [Reading(prev, 100, "Telelettura", "M1"), Reading(mid, 110, "Telelettura", "M1")]
    stat_id = f"italgas:gas_{PDR}"

    def statistics():
        return statistics_during_period(
            hass, reading_start(prev), None, {stat_id}, "hour", None, {"state", "sum"}
        ).get(stat_id, [])

    with patch.object(ItalgasClient, "get_readings", autospec=True, return_value=rows) as get:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)
        coordinator = entry.runtime_data
        assert coordinator.client.portal == (portal or DEFAULT_PORTAL)
        assert get.call_args.kwargs["end"] == (end if portal == TOSCANA_ENERGIA else today)
        assert coordinator.statistic_id == stat_id
        device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, PDR), entry.entry_id)
        assert device.manufacturer == ("Toscana Energia" if portal == TOSCANA_ENERGIA else "Italgas")
        stored = await get_instance(hass).async_add_executor_job(statistics)
        assert [(r["state"], r["sum"]) for r in stored] == [(100, 0), (110, 10)]

        # Forza il secondo download delle stesse letture, senza affidarsi alla cache.
        coordinator._last_fetch = None
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)
        assert coordinator.last_update_success
        assert get.await_count == 2
        assert await get_instance(hass).async_add_executor_job(statistics) == stored

        if portal == TOSCANA_ENERGIA:
            new = Reading(end, 122, "Telelettura", "M1")
            get.return_value = [rows[0], new]  # manca la lettura di raccordo
            coordinator._last_fetch = None
            await coordinator.async_refresh()
            await async_wait_recording_done(hass)
            assert not coordinator.last_update_success
            assert await get_instance(hass).async_add_executor_job(statistics) == stored

            get.return_value = [*rows, new]
            await coordinator.async_refresh()
            await async_wait_recording_done(hass)
            assert coordinator.last_update_success
            updated = await get_instance(hass).async_add_executor_job(statistics)
            assert [(r["state"], r["sum"]) for r in updated] == [(100, 0), (110, 10), (122, 22)]
        assert await hass.config_entries.async_unload(entry.entry_id)
