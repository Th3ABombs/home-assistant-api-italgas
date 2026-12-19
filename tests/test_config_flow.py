"""Test offline del config flow (portale simulato)."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.italgas.api import DEFAULT_PORTAL, TOSCANA_ENERGIA, ItalgasAuthError, Supply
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


@pytest.mark.parametrize("portal", [None, DEFAULT_PORTAL, TOSCANA_ENERGIA])
async def test_user_flow(hass, portal):
    data = {"username": "u", "password": "p", "pdr": ""}
    if portal is not None:
        data["portal"] = portal
    with patch("custom_components.italgas.config_flow.ItalgasClient") as client:
        client.return_value.get_supply = AsyncMock(return_value=Supply(PDR, "x"))
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    expected = portal or DEFAULT_PORTAL
    assert result["data"] == {**data, "portal": expected, "pdr": PDR}
    assert client.call_args.kwargs["portal"] == expected


async def test_retry_uses_the_portal_the_user_selected(hass):
    with patch(GET_SUPPLY, AsyncMock(side_effect=ItalgasAuthError("no"))):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"portal": TOSCANA_ENERGIA, "username": "u", "password": "p"}
        )
    assert result["errors"] == {"base": "invalid_auth"}
    assert result["data_schema"]({"username": "u", "password": "new"})["portal"] == TOSCANA_ENERGIA


def _entry(hass, portal=None) -> MockConfigEntry:
    data = {"username": "u", "password": "old", "pdr": PDR}
    if portal is not None:
        data["portal"] = portal
    entry = MockConfigEntry(domain=DOMAIN, unique_id=PDR, data=data)
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("portal", [None, TOSCANA_ENERGIA])
async def test_reauth_updates_password(hass, portal):
    entry = _entry(hass, portal)
    original = dict(entry.data)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with patch("custom_components.italgas.config_flow.ItalgasClient") as client:
        client.return_value.get_supply = AsyncMock(return_value=Supply(PDR, "x"))
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert dict(entry.data) == {**original, "password": "new"}
    assert client.call_args.args == ("u", "new", PDR)
    assert client.call_args.kwargs["portal"] == (portal or DEFAULT_PORTAL)


@pytest.mark.parametrize("portal", [None, TOSCANA_ENERGIA])
async def test_reauth_wrong_password(hass, portal):
    entry = _entry(hass, portal)
    result = await entry.start_reauth_flow(hass)
    with patch(GET_SUPPLY, AsyncMock(side_effect=ItalgasAuthError("no"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "bad"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["password"] == "old"


@pytest.mark.parametrize(
    "existing_portal,new_portal", [(None, TOSCANA_ENERGIA), (TOSCANA_ENERGIA, DEFAULT_PORTAL)]
)
async def test_duplicate_pdr_across_portals(hass, existing_portal, new_portal):
    _entry(hass, existing_portal)
    with patch(GET_SUPPLY, AsyncMock(return_value=Supply(PDR, "x"))):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"portal": new_portal, "username": "u", "password": "p", "pdr": PDR}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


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
