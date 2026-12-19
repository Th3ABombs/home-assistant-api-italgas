"""DataUpdateCoordinator per Italgas + importazione statistiche storiche."""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .api import ItalgasAuthError, ItalgasClient, ItalgasError, Reading
from .const import (
    CONF_COEFF_C,
    CONF_EXCISE_ZONE,
    CONF_FIXED_MONTHLY,
    CONF_PRICE_GAS,
    CONF_PRICE_NETWORK,
    CONF_PRICE_START,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    HISTORY_YEARS,
    MIN_FETCH_INTERVAL,
)
from .cost import PeriodCost, Pricing, period_costs

STORAGE_VERSION = 1

_LOGGER = logging.getLogger(__name__)


type ItalgasConfigEntry = ConfigEntry[ItalgasCoordinator]


def statistic_id_for(pdr: str) -> str:
    return f"{DOMAIN}:gas_{pdr}"


def cost_statistic_id_for(pdr: str) -> str:
    return f"{DOMAIN}:gas_cost_{pdr}"


def pricing_from_options(options: Mapping[str, Any]) -> Pricing | None:
    """Prezzi dalle opzioni dell'integrazione; None se la stima costi è disattivata."""
    try:
        return Pricing(
            gas=float(options[CONF_PRICE_GAS]),
            network=float(options[CONF_PRICE_NETWORK]),
            fixed_monthly=float(options[CONF_FIXED_MONTHLY]),
            start=date.fromisoformat(options[CONF_PRICE_START]),
            coeff_c=float(options.get(CONF_COEFF_C, 1.0)),
            excise_zone=options.get(CONF_EXCISE_ZONE, "nord"),
        )
    except (KeyError, TypeError, ValueError):
        return None


def reading_start(d: date) -> datetime:
    """Istante (UTC) a cui associare una lettura: mezzanotte locale del giorno."""
    return dt_util.as_utc(
        datetime(d.year, d.month, d.day, tzinfo=dt_util.get_default_time_zone())
    )


def build_statistics(
    readings: list[Reading],
    last_start: datetime | None,
    last_state: float | None,
    last_sum: float | None,
) -> list[StatisticData]:
    """Statistiche da aggiungere dopo l'ultima già presente.

    - state = valore del contatore
    - sum   = consumo cumulativo dall'inizio dello storico importato
    Il cruscotto Energia usa le differenze di `sum`, quindi la prima lettura
    importata vale 0 e ogni lettura successiva aggiunge il consumo del periodo.
    """
    stats: list[StatisticData] = []
    prev_state, total = last_state, last_sum or 0.0
    for r in readings:
        start = reading_start(r.date)
        if last_start is not None and start <= last_start:
            continue
        if prev_state is not None:
            delta = r.value - prev_state
            if delta < 0:
                # contatore sostituito: il nuovo riparte da 0, quindi il suo
                # valore è il consumo dall'installazione
                _LOGGER.info(
                    "Lettura %s (%s m³) inferiore alla precedente (%s m³): "
                    "considero un nuovo contatore",
                    r.date, r.value, prev_state,
                )
                delta = r.value
            total += delta
        stats.append(StatisticData(start=start, state=r.value, sum=round(total, 3)))
        prev_state = r.value
    return stats


def build_cost_statistics(
    costs: list[PeriodCost],
    last_start: datetime | None,
    last_sum: float | None,
) -> list[StatisticData]:
    """Statistiche di costo (€) da aggiungere dopo l'ultima già presente.

    Come per i consumi, `sum` è cumulativo: al primo import la lettura che apre
    il primo periodo vale 0, poi ogni lettura aggiunge il costo del suo periodo.
    """
    stats: list[StatisticData] = []
    total = last_sum or 0.0
    if costs and last_start is None:
        stats.append(StatisticData(start=reading_start(costs[0].start), state=0.0, sum=0.0))
    for c in costs:
        start = reading_start(c.end)
        if last_start is not None and start <= last_start:
            continue
        total = round(total + c.cost, 2)
        stats.append(StatisticData(start=start, state=total, sum=total))
    return stats


def needs_fetch(
    latest: date | None,
    last_fetch: datetime | None,
    now: datetime,
    today: date,
) -> bool:
    """True se conviene contattare il portale.

    Le letture sono mensili (datate a fine mese): se abbiamo già quella di fine
    del mese precedente non serve chiedere nulla fino al mese prossimo. Quando
    una lettura è attesa, al massimo un accesso ogni MIN_FETCH_INTERVAL.
    """
    if latest is None or last_fetch is None:
        return True
    end_prev_month = today.replace(day=1) - timedelta(days=1)
    if latest >= end_prev_month:
        return False
    return now - last_fetch >= MIN_FETCH_INTERVAL


def reading_to_dict(r: Reading) -> dict:
    return {"date": r.date.isoformat(), "value": r.value, "kind": r.kind, "meter": r.meter}


def reading_from_dict(d: dict) -> Reading:
    return Reading(
        date=date.fromisoformat(d["date"]),
        value=d["value"],
        kind=d.get("kind"),
        meter=d.get("meter"),
    )


type Snapshot = dict[float, tuple[float, float]]


def _same_value(a: float, b: float) -> bool:
    """Tollera solo gli errori di rappresentazione, anche per indici grandi."""
    return math.isclose(a, b, rel_tol=0, abs_tol=1e-8)


def _check_overlap(readings: list[Reading], recorded: Snapshot) -> None:
    """Confronta gli indici comuni, senza ricostruire i cumulativi passati."""
    if recorded and reading_start(readings[-1].date).timestamp() < max(recorded):
        raise UpdateFailed("Il portale è indietro rispetto all'ultima lettura registrata")
    for reading in readings:
        if not math.isfinite(reading.value) or reading.value < 0:
            raise UpdateFailed(f"Indice del contatore non valido per il {reading.date}")
        existing = recorded.get(reading_start(reading.date).timestamp())
        if existing is not None and not _same_value(reading.value, existing[0]):
            raise UpdateFailed(
                f"Lettura del {reading.date} diversa dallo storico. "
                "Verificare il portale e le statistiche prima di proseguire."
            )


class ItalgasCoordinator(DataUpdateCoordinator[list[Reading]]):
    def __init__(
        self,
        hass: HomeAssistant,
        client: ItalgasClient,
        pdr: str,
        pricing: Pricing | None = None,
    ) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=DEFAULT_SCAN_INTERVAL
        )
        self.client = client
        self.pdr = pdr
        self.pricing = pricing
        self.statistic_id = statistic_id_for(pdr)
        self.cost_statistic_id = cost_statistic_id_for(pdr)
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{pdr}")
        self._cache: list[Reading] | None = None
        self._last_fetch: datetime | None = None

    async def _load_cache(self) -> None:
        if self._cache is not None:
            return
        data = await self._store.async_load() or {}
        self._cache = [reading_from_dict(r) for r in data.get("readings", [])]
        if ts := data.get("last_fetch"):
            self._last_fetch = dt_util.parse_datetime(ts)

    async def _save_cache(self, readings: list[Reading]) -> None:
        fetched = dt_util.utcnow()
        await self._store.async_save(
            {
                "last_fetch": fetched.isoformat(),
                "readings": [reading_to_dict(r) for r in readings],
            }
        )
        self._cache, self._last_fetch = readings, fetched

    async def _snapshot(self, sid: str, start: datetime) -> Snapshot:
        """Legge solo la serie interessata, nell'unità dell'import."""
        units = {"volume": UnitOfVolume.CUBIC_METERS} if sid == self.statistic_id else None
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, start, None, {sid}, "hour", units,
            {"state", "sum"},
        )
        result: Snapshot = {}
        for row in rows.get(sid, []):
            state, total = row.get("state"), row.get("sum")
            if (
                state is None or total is None
                or not math.isfinite(state) or not math.isfinite(total)
            ):
                raise UpdateFailed("Statistiche incomplete nel Recorder")
            result[row["start"]] = (state, total)
        return result

    async def _append_verified(
        self, metadata: StatisticMetaData, stats: list[StatisticData], before: Snapshot
    ) -> None:
        """La messa in coda non conferma che il Recorder abbia salvato i punti."""
        expected = before.copy()
        for point in stats:
            expected[point["start"].timestamp()] = (point["state"], point["sum"])
        async_add_external_statistics(self.hass, metadata, stats)
        try:
            async with asyncio.timeout(30):
                await get_instance(self.hass).async_block_till_done()
        except TimeoutError as err:
            raise UpdateFailed("Tempo esaurito in attesa del Recorder") from err
        start = dt_util.utc_from_timestamp(min(expected))
        # La coda può risultare vuota mentre il Recorder sta ancora scrivendo.
        # Ripetere solo la lettura, mai l'invio delle statistiche.
        for delay in (0, 0.05, 0.2, 0.5):
            if delay:
                await asyncio.sleep(delay)
            after = await self._snapshot(metadata["statistic_id"], start)
            if after.keys() == expected.keys() and all(
                _same_value(after[t][0], state) and _same_value(after[t][1], total)
                for t, (state, total) in expected.items()
            ):
                return
        raise UpdateFailed("Il Recorder non ha confermato le statistiche attese")

    def costs(self) -> list[PeriodCost]:
        """Costo stimato di ogni periodo (vuoto se i prezzi non sono configurati)."""
        if self.pricing is None or not self.data:
            return []
        return period_costs(self.data, self.pricing)

    async def _async_update_data(self) -> list[Reading]:
        readings = await self._update_readings()
        if self.pricing is not None:
            await self._import_cost_statistics(period_costs(readings, self.pricing))
        return readings

    async def _update_readings(self) -> list[Reading]:
        await self._load_cache()
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, self.statistic_id, False, {"state", "sum"}
        )
        last_row = (last.get(self.statistic_id) or [None])[0]

        # "oggi" nel fuso orario di HA (non quello del sistema operativo)
        today = dt_util.now().date()
        latest = self._cache[-1].date if self._cache else None
        if last_row is not None and not needs_fetch(
            latest, self._last_fetch, dt_util.utcnow(), today
        ):
            _LOGGER.debug(
                "Italgas: nessuna richiesta al portale (ultima lettura %s, ultimo accesso %s)",
                latest, self._last_fetch,
            )
            return self._cache

        # primo avvio: tutto lo storico disponibile; poi solo gli ultimi 12 mesi
        start = None
        if last_row is None:
            start = today - timedelta(days=365 * HISTORY_YEARS)

        _LOGGER.info("Italgas: richiesta letture al portale")
        try:
            readings = await self.client.get_readings(start=start, end=today)
        except ItalgasAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ItalgasError as err:
            raise UpdateFailed(f"Errore Italgas: {err}") from err
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Errore imprevisto Italgas: {err}") from err
        if not readings:
            raise UpdateFailed("Nessuna lettura trovata")

        await self._import_statistics(readings, last_row)
        await self._save_cache(readings)
        return readings

    async def _import_statistics(self, readings: list[Reading], last_row) -> None:
        last_start = (
            dt_util.utc_from_timestamp(last_row["start"]) if last_row else None
        )
        start = reading_start(readings[0].date)
        if last_start:
            start = min(start, last_start)
        before = await self._snapshot(self.statistic_id, start)
        # Il download può essere lungo. Non scrivere su una base cambiata nel frattempo.
        latest = max(before, default=None)
        if latest != (last_row["start"] if last_row else None) or (
            last_row and before[latest] != (last_row.get("state"), last_row.get("sum"))
        ):
            raise UpdateFailed("Statistiche modificate durante il download")
        _check_overlap(readings, before)
        stats = build_statistics(
            readings,
            last_start,
            last_row.get("state") if last_row else None,
            last_row.get("sum") if last_row else None,
        )
        if not stats:
            return
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"Gas {self.pdr}",
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_class=VolumeConverter.UNIT_CLASS,
            unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        )
        _LOGGER.info(
            "Italgas: importo %d letture in %s (%s → %s)",
            len(stats), self.statistic_id, stats[0]["start"].date(), stats[-1]["start"].date(),
        )
        await self._append_verified(metadata, stats, before)

    async def _import_cost_statistics(self, costs: list[PeriodCost]) -> None:
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, self.cost_statistic_id, True, {"sum"}
        )
        last_row = (last.get(self.cost_statistic_id) or [None])[0]
        stats = build_cost_statistics(
            costs,
            dt_util.utc_from_timestamp(last_row["start"]) if last_row else None,
            last_row.get("sum") if last_row else None,
        )
        if not stats:
            return
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"Costo gas {self.pdr}",
            source=DOMAIN,
            statistic_id=self.cost_statistic_id,
            unit_class=None,
            unit_of_measurement="EUR",  # come i sensori di costo della dashboard Energia
        )
        _LOGGER.info(
            "Italgas: importo %d costi in %s (%s → %s)",
            len(stats), self.cost_statistic_id, stats[0]["start"].date(), stats[-1]["start"].date(),
        )
        await self._append_verified(metadata, stats, {})
