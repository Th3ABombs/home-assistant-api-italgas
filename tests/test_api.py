"""Test offline del parsing delle pagine del portale.

Le fixture sono sintetiche: riproducono la struttura delle pagine reali
(novembre 2026) con dati inventati, senza PdR, indirizzi o token veri.
"""
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from bs4 import BeautifulSoup

from custom_components.italgas.api import (
    ItalgasClient,
    Reading,
    Supply,
    _parse_date,
    _parse_number,
    period_consumption,
)

PDR_A = "00000000000001"
PDR_B = "00000000000002"


def _supply_row(pdr: str, meter: str, rid: str) -> str:
    # la card della fornitura è dentro un <tr>; PdR e matricola compaiono due
    # volte (layout desktop e mobile), il bottone porta all'id cifrato
    return f"""
    <tr class="odd"><td>
      <div class="card">
        <div class="d-none d-md-block">
          <h4 class="h4 medium-title pb-1">PdR
              {pdr}</h4>
          <div class="card-subtitle viewDesc">Casa</div>
          <span class="field-description">Matricola contatore</span>
          <span class="field-value">{meter}</span>
        </div>
        <div class="d-block d-md-none">
          <h4 class="h4 medium-title">PdR {pdr}</h4>
          <span class="field-description">Matricola contatore</span>
          <span class="field-value">{meter}</span>
        </div>
        <div class="card-body">
          <button type="button" data-navigate-to="elencoLetture.action?id={rid}">Letture</button>
          <button type="button" class="d-md-none" data-navigate-to="elencoLetture.action?id={rid}">Letture</button>
        </div>
      </div>
    </td></tr>"""


SUPPLIES_HTML = f"""<html><body><table id="forniture"><tbody>
{_supply_row(PDR_A, "MTRAAA0001", "enc%3DA")}
{_supply_row(PDR_B, "MTRBBB0002", "enc%3DB")}
</tbody></table><a href="logout.action">Esci</a></body></html>"""


READINGS_HTML = """<html><body>
<table class="table displaytagtable" id="itemList">
 <caption class="visually-hidden">Le intestazioni di tabella con bottoni sono ordinabili</caption>
 <thead><tr>
  <th scope="col"><a href="?d-1-s=0">Matricola contatore</a></th>
  <th scope="col"><a href="?d-1-s=1">Data Lettura</a></th>
  <th scope="col"><a href="?d-1-s=2">Lettura</a></th>
  <th scope="col"><div class="text-white"><span></span> Tipologia lettura
    <i class="fas fa-info-circle"></i></div>
    <div class="visually-hidden">La Tipologia di Lettura differisce...</div></th>
 </tr></thead>
 <tbody>
  <tr class="odd"><td>MTRAAA0001</td><td>31/10/2026</td><td>1234</td><td>Telelettura</td></tr>
  <tr class="even"><td>MTRAAA0001</td><td>30/09/2026</td><td>1214</td><td>Telelettura</td></tr>
  <tr class="odd"><td>MTRAAA0001</td><td>31/08/2026</td><td>non disp.</td><td>Stimata</td></tr>
 </tbody>
</table>
<div class="exportlinks"> Esporta:
 <a href="?dataDa=01%2F01%2F2026&amp;6578706f7274=1&amp;d-1-e=1&amp;token=X">csv</a>|
 <a href="?dataDa=01%2F01%2F2026&amp;6578706f7274=1&amp;d-1-e=2&amp;token=X">excel</a>
</div></body></html>"""

# il CSV reale inizia con il BOM e usa ';' come separatore
READINGS_CSV = (
    "﻿Matricola contatore;Data Lettura;Lettura;Tipologia lettura\n"
    "MTRAAA0001;31/10/2026;1234.0;Telelettura\n"
    "MTRAAA0001;30/09/2026;1214.0;Telelettura\n"
    "MTRAAA0001;;;\n"
    "MTRAAA0001;31/08/2026;1200.5;\n"
)


def test_parse_number():
    assert _parse_number("1234") == 1234.0
    assert _parse_number("1234.0") == 1234.0
    assert _parse_number("1.234,56") == 1234.56
    assert _parse_number("1.234.567") == 1234567.0
    assert _parse_number("12,5 m³") == 12.5
    assert _parse_number("") is None
    assert _parse_number("n.d.") is None


def test_parse_date():
    assert _parse_date("31/10/2026") == date(2026, 10, 31)
    assert _parse_date(" 01.02.2025 ") == date(2025, 2, 1)
    assert _parse_date("31/02/2026") is None
    assert _parse_date("") is None


async def test_get_supplies():
    client = ItalgasClient("u", "p")
    try:
        with patch.object(
            client, "_get_authenticated", AsyncMock(return_value=("url", SUPPLIES_HTML))
        ):
            supplies = await client.get_supplies()
    finally:
        await client.close()
    assert supplies == [
        Supply(pdr=PDR_A, readings_id="enc%3DA", meter="MTRAAA0001"),
        Supply(pdr=PDR_B, readings_id="enc%3DB", meter="MTRBBB0002"),
    ]


def test_parse_csv():
    readings = ItalgasClient._parse_csv(READINGS_CSV)
    assert [(r.date, r.value, r.kind, r.meter) for r in readings] == [
        (date(2026, 10, 31), 1234.0, "Telelettura", "MTRAAA0001"),
        (date(2026, 9, 30), 1214.0, "Telelettura", "MTRAAA0001"),
        (date(2026, 8, 31), 1200.5, None, "MTRAAA0001"),
    ]


def test_parse_table():
    readings = ItalgasClient._parse_table(BeautifulSoup(READINGS_HTML, "html.parser"))
    # la riga senza valore numerico viene scartata
    assert [(r.date, r.value, r.kind, r.meter) for r in readings] == [
        (date(2026, 10, 31), 1234.0, "Telelettura", "MTRAAA0001"),
        (date(2026, 9, 30), 1214.0, "Telelettura", "MTRAAA0001"),
    ]


def test_csv_export_link_selected():
    soup = BeautifulSoup(READINGS_HTML, "html.parser")
    links = [a["href"] for a in soup.select(".exportlinks a[href]") if "-e=1" in a["href"]]
    assert len(links) == 1 and "d-1-e=1" in links[0]


def _r(d: date, v: float) -> Reading:
    return Reading(date=d, value=v)


async def test_get_readings_windows_and_stops_at_empty():
    end = date(2026, 12, 1)
    calls: list[tuple[date, date]] = []
    windows = [
        [_r(date(2026, 10, 31), 30), _r(date(2026, 9, 30), 20)],
        # sovrapposizione: la stessa data non va duplicata
        [_r(date(2025, 11, 30), 10), _r(date(2026, 9, 30), 999)],
        [],  # finestra vuota: lo storico finisce qui
        [_r(date(2020, 1, 31), 1)],
    ]

    async def fake_window(supply, start, stop):
        calls.append((start, stop))
        return windows[len(calls) - 1]

    client = ItalgasClient("u", "p", PDR_A)
    try:
        with (
            patch.object(client, "get_supply", AsyncMock(return_value=Supply(PDR_A, "x"))),
            patch.object(client, "_readings_window", side_effect=fake_window),
        ):
            readings = await client.get_readings(start=end - timedelta(days=3650), end=end)
    finally:
        await client.close()

    assert len(calls) == 3
    assert calls[0] == (end - timedelta(days=365), end)
    assert calls[1][1] == calls[0][0] - timedelta(days=1)
    assert [(r.date, r.value) for r in readings] == [
        (date(2025, 11, 30), 10),
        (date(2026, 9, 30), 20),
        (date(2026, 10, 31), 30),
    ]
    assert period_consumption(readings) == [(date(2026, 9, 30), 10), (date(2026, 10, 31), 10)]
