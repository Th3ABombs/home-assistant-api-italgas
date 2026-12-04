"""Test offline del config flow (portale simulato)."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.italgas.api import ItalgasAuthError, Supply
from custom_components.italgas.const import DOMAIN

PDR = "00000000000001"
GET_SUPPLY = "custom_components.italgas.config_flow.ItalgasClient.get_supply"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Il manifest dipende da recorder, che deve partire prima di hass."""
    yield


@pytest.fixture(autouse=True)
def no_setup():
    with patch("custom_components.italgas.async_setup_entry", return_value=True):
        yield


async def test_user_flow(hass):
    with patch(GET_SUPPLY, AsyncMock(return_value=Supply(PDR, "x"))):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "u", "password": "p", "pdr": ""}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"username": "u", "password": "p", "pdr": PDR}


def _entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=PDR,
        data={"username": "u", "password": "old", "pdr": PDR},
    )
    entry.add_to_hass(hass)
    return entry


async def test_reauth_updates_password(hass):
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    with patch(GET_SUPPLY, AsyncMock(return_value=Supply(PDR, "x"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    assert entry.data["username"] == "u"


async def test_reauth_wrong_password(hass):
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(GET_SUPPLY, AsyncMock(side_effect=ItalgasAuthError("no"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "bad"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["password"] == "old"


PRICES = {
    "price_gas": 0.40,
    "price_network": 0.27,
    "fixed_monthly": 14.0,
    "price_start": "2026-06-01",
    "coeff_c": 1.0,
    "excise_zone": "nord",
}


async def test_options_set_prices(hass):
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], PRICES)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == PRICES


async def test_options_incomplete_prices(hass):
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"price_gas": 0.4, "coeff_c": 1.0, "excise_zone": "nord"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "incomplete_pricing"}


async def test_options_empty_disables_costs(hass):
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"coeff_c": 1.0, "excise_zone": "nord"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
