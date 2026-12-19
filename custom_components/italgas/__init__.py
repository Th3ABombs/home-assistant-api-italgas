"""Integrazione Italgas per Home Assistant."""
from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import ItalgasClient
from .const import CONF_PDR
from .coordinator import ItalgasConfigEntry, ItalgasCoordinator, pricing_from_options

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ItalgasConfigEntry) -> bool:
    # Il Recorder elabora le scritture dopo l'avvio. HA riprova al suo
    # completamento, senza bloccare l'avvio in attesa della conferma.
    if hass.state is not CoreState.running:
        raise ConfigEntryNotReady("In attesa dell'avvio di Home Assistant")

    # sessione dedicata: cookie jar separato da quello condiviso di HA
    session = async_create_clientsession(hass)
    pdr = entry.data[CONF_PDR]
    client = ItalgasClient(
        entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD], pdr, session=session
    )
    coordinator = ItalgasCoordinator(hass, client, pdr, pricing_from_options(entry.options))
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ItalgasConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
