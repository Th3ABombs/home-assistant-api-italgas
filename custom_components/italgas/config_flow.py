"""Config flow Italgas."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import (
    DEFAULT_PORTAL,
    PORTALS,
    PROVIDERS,
    ItalgasAuthError,
    ItalgasClient,
    ItalgasError,
    ItalgasPdrNotFound,
    Supply,
)
from .const import (
    CONF_COEFF_C,
    CONF_EXCISE_ZONE,
    CONF_FIXED_MONTHLY,
    CONF_PDR,
    CONF_PORTAL,
    CONF_PRICE_GAS,
    CONF_PRICE_NETWORK,
    CONF_PRICE_START,
    DOMAIN,
)
from .cost import EXCISE_BRACKETS

_LOGGER = logging.getLogger(__name__)


def _user_schema(portal: str) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_PORTAL, default=portal): SelectSelector(
                SelectSelectorConfig(
                    options=list(PORTALS),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key=CONF_PORTAL,
                )
            ),
            vol.Required(CONF_USERNAME): str,
            vol.Required(CONF_PASSWORD): str,
            vol.Optional(CONF_PDR, default=""): str,
        }
    )


REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


# campi da compilare tutti insieme per attivare la stima dei costi
PRICING_REQUIRED = (CONF_PRICE_GAS, CONF_PRICE_NETWORK, CONF_FIXED_MONTHLY, CONF_PRICE_START)


def _price(unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=0, step="any", mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _options_schema(current: dict[str, Any]) -> vol.Schema:
    def opt(key: str, default: Any = None) -> vol.Optional:
        value = current.get(key, default)
        return vol.Optional(key, description={"suggested_value": value} if value is not None else None)

    return vol.Schema(
        {
            opt(CONF_PRICE_GAS): _price("€/Smc"),
            opt(CONF_PRICE_NETWORK): _price("€/Smc"),
            opt(CONF_FIXED_MONTHLY): _price("€/mese"),
            opt(CONF_PRICE_START): DateSelector(),
            vol.Optional(CONF_COEFF_C, default=current.get(CONF_COEFF_C, 1.0)): _price(),
            vol.Optional(
                CONF_EXCISE_ZONE, default=current.get(CONF_EXCISE_ZONE, "nord")
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(EXCISE_BRACKETS),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key=CONF_EXCISE_ZONE,
                )
            ),
        }
    )


class ItalgasOptionsFlow(OptionsFlowWithReload):
    """Prezzi della bolletta per stimare i costi (l'integrazione si ricarica)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            filled = [k for k in PRICING_REQUIRED if user_input.get(k) not in (None, "")]
            if filled and len(filled) < len(PRICING_REQUIRED):
                errors["base"] = "incomplete_pricing"
            else:
                return self.async_create_entry(data=user_input)
        current = user_input if user_input is not None else dict(self.config_entry.options)
        return self.async_show_form(
            step_id="init", data_schema=_options_schema(current), errors=errors
        )


class ItalgasConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ItalgasOptionsFlow:
        return ItalgasOptionsFlow()

    async def _validate(
        self, portal: str, username: str, password: str, pdr: str | None, errors: dict[str, str]
    ) -> Supply | None:
        """Login + verifica PdR. Riempie `errors` e restituisce None se fallisce."""
        client = ItalgasClient(
            username, password, pdr, session=async_create_clientsession(self.hass), portal=portal
        )
        try:
            return await client.get_supply()
        except ItalgasPdrNotFound:
            errors[CONF_PDR] = "pdr_not_found"
        except ItalgasAuthError:
            errors["base"] = "invalid_auth"
        except ItalgasError as err:
            _LOGGER.warning("Italgas non raggiungibile: %s", err)
            errors["base"] = "cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Errore imprevisto durante la configurazione")
            errors["base"] = "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        portal = (user_input or {}).get(CONF_PORTAL, DEFAULT_PORTAL)
        if user_input is not None:
            supply = await self._validate(
                portal,
                user_input[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                user_input.get(CONF_PDR) or None,
                errors,
            )
            if supply is not None:
                pdr = supply.pdr
                await self.async_set_unique_id(pdr)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"{PROVIDERS[portal]} {pdr}", data={**user_input, CONF_PDR: pdr}
                )
        return self.async_show_form(
            step_id="user", data_schema=_user_schema(portal), errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Avviato da HA quando il coordinator segnala credenziali non valide."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        portal = entry.data.get(CONF_PORTAL, DEFAULT_PORTAL)
        errors: dict[str, str] = {}
        if user_input is not None:
            supply = await self._validate(
                portal,
                entry.data[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                entry.data[CONF_PDR],
                errors,
            )
            if supply is not None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={
                "username": entry.data[CONF_USERNAME],
                "portal": URL(PORTALS[portal]).host,
            },
        )
