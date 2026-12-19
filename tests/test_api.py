"""Test offline del parsing delle pagine del portale.

Le fixture sono sintetiche: riproducono la struttura delle pagine reali
(novembre 2026) con dati inventati, senza PdR, indirizzi o token veri.
"""
from collections import deque
from contextlib import asynccontextmanager
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from bs4 import BeautifulSoup

from custom_components.italgas.api import (
    TOSCANA_ENERGIA,
    ItalgasClient,
    ItalgasError,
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


LOGIN_FORM = """<form id="headerLogin" action="login.action" method="post">
    <input name="username"><input name="password" type="password">
    <input name="struts.token.name" type="hidden" value="token">
    <input name="token" type="hidden" value="test-login-token">
</form>"""
DETAIL_FORM = f"""<p>PdR {PDR_A}</p>
<form id="ricercaLetture" action="ricercaLetture.action" method="post">
    <input name="dataDa"><input name="dataA">
    <input name="pdr" type="hidden" value="">
    <input name="struts.token.name" type="hidden" value="token">
    <input name="token" type="hidden" value="test-search-token">
</form>"""
CSV_HEADER = "\ufeffMatricola contatore;Data Lettura;Lettura;Tipologia lettura\n"
TOSCANA_CSV = CSV_HEADER + (
    "MTRAAA0001;31/10/2026;1.245,25;Telelettura\n"
    "MTRAAA0001;31/10/2026;1245.25;Telelettura\n"
    "MTRAAA0001;30/10/2026;1243;Telelettura\n"
    "MTRAAA0001;30/09/2026;1214;Telelettura\n"
    "MTRAAA0001;31/08/2026;1200;Stimata\n"
)
START = date(2026, 8, 1)
END = date(2026, 11, 25)


class PortalResponse:
    def __init__(self, body="", *, status=200, location=None):
        self.body = body
        self.status = status
        self.headers = {"Location": location} if location is not None else {}

    def raise_for_status(self):
        assert self.status < 400

    async def text(self, **kwargs):
        return self.body


class PortalSession:
    """Provide one response per request, in order, without network I/O."""

    def __init__(self, *responses):
        self.responses = deque(responses)
        self.requests = []

    @asynccontextmanager
    async def request(self, method, url, *, headers, allow_redirects, **kwargs):
        assert allow_redirects is False
        self.requests.append((method, str(url), headers.get("Referer")))
        assert self.responses, f"Unexpected request: {method} {url}"
        response = self.responses.popleft()
        response.url = url
        yield response


@pytest.mark.parametrize(
    ("config", "base", "csv", "expected"),
    [
        (
            {},
            "https://clienti.italgas.it/clienti/",
            READINGS_CSV,
            [
                (date(2026, 8, 31), 1200.5),
                (date(2026, 9, 30), 1214),
                (date(2026, 10, 31), 1234),
            ],
        ),
        (
            {"portal": TOSCANA_ENERGIA},
            "https://clienti.toscanaenergia.eu/clienti/",
            TOSCANA_CSV,
            [(date(2026, 9, 30), 1214), (date(2026, 10, 31), 1245.25)],
        ),
    ],
)
async def test_portal_requests_use_selected_origin(config, base, csv, expected):
    session = PortalSession(
        PortalResponse(status=302, location="login.action?entry=welcome"),
        PortalResponse(LOGIN_FORM),
        PortalResponse(status=303, location="/clienti/home.action"),
        PortalResponse('<a href="logout.action">Esci</a>'),
        PortalResponse(SUPPLIES_HTML),
        PortalResponse(DETAIL_FORM),
        PortalResponse(READINGS_HTML),
        PortalResponse(csv),
    )
    client = ItalgasClient("test-user", "test-password", PDR_A, session=session, **config)

    readings = await client.get_readings(start=START, end=END)

    assert [(r.date, r.value) for r in readings] == expected
    assert [r.meter for r in readings] == ["MTRAAA0001"] * len(expected)
    assert not session.responses
    assert [(method, url) for method, url, _ in session.requests] == [
        ("GET", base + "login.action"),
        ("GET", base + "login.action?entry=welcome"),
        ("POST", base + "login.action"),
        ("GET", base + "home.action"),
        ("GET", base + "elencoLettForn.action"),
        ("GET", base + "elencoLetture.action?id=enc%3DA"),
        ("POST", base + "ricercaLetture.action"),
        (
            "GET",
            base + "ricercaLetture.action?dataDa=01%2F01%2F2026&6578706f7274=1&d-1-e=1&token=X",
        ),
    ]
    assert session.requests[2][2] == base + "login.action?entry=welcome"
    assert session.requests[6][2] == base + "elencoLetture.action?id=enc%3DA"


def test_unknown_portal_is_rejected():
    with pytest.raises(ValueError, match="Portale non supportato"):
        ItalgasClient("test-user", "test-password", portal="unknown")


@pytest.mark.parametrize(
    "responses",
    [
        [
            PortalResponse(
                LOGIN_FORM.replace('action="login.action"', 'action="https://other.invalid/login"')
            )
        ],
        [PortalResponse(status=302, location="//other.invalid/login.action")],
        [PortalResponse(LOGIN_FORM), PortalResponse(status=307, location="//other.invalid/login")],
        [PortalResponse(LOGIN_FORM), PortalResponse(status=303, location="https://other.invalid/home.action")],
    ],
)
async def test_login_blocks_external_form_or_redirect(responses):
    session = PortalSession(*responses)
    client = ItalgasClient(
        "test-user", "test-password", session=session, portal=TOSCANA_ENERGIA
    )

    with pytest.raises(ItalgasError, match="Indirizzo esterno"):
        await client.login()

    assert len(session.requests) == len(responses)
    assert all(url.startswith("https://clienti.toscanaenergia.eu/") for _, url, _ in session.requests)


@pytest.mark.parametrize("status", [307, 308])
async def test_same_portal_redirect_keeps_post(status):
    session = PortalSession(
        PortalResponse(LOGIN_FORM),
        PortalResponse(status=status, location="authenticate.action"),
        PortalResponse('<a href="logout.action">Esci</a>'),
    )
    await ItalgasClient("test-user", "test-password", session=session).login()
    assert session.requests[-1][:2] == (
        "POST", "https://clienti.italgas.it/clienti/authenticate.action"
    )


@pytest.fixture
def toscana_client():
    def create(*responses):
        session = PortalSession(
            PortalResponse(LOGIN_FORM),
            PortalResponse(status=303, location="/clienti/home.action"),
            PortalResponse('<a href="logout.action">Esci</a>'),
            PortalResponse(SUPPLIES_HTML),
            *responses,
        )
        return ItalgasClient(
            "test-user", "test-password", PDR_A, session=session, portal=TOSCANA_ENERGIA
        ), session

    return create


@pytest.mark.parametrize(
    "detail",
    [
        DETAIL_FORM.replace(PDR_A, PDR_B),
        DETAIL_FORM.replace(PDR_A, ""),
        DETAIL_FORM.replace(f"<p>PdR {PDR_A}</p>", f"<p>PdR {PDR_A} / {PDR_B}</p>"),
        DETAIL_FORM.replace(
            'name="pdr" type="hidden" value=""', f'name="pdr" type="hidden" value="{PDR_B}"'
        ),
    ],
)
async def test_toscana_rejects_missing_or_ambiguous_pdr_before_search(toscana_client, detail):
    client, session = toscana_client(PortalResponse(detail))

    with pytest.raises(ItalgasError, match="PdR del dettaglio"):
        await client.get_readings(start=START, end=END)

    assert len(session.requests) == 5


@pytest.mark.parametrize(
    "responses",
    [
        [
            PortalResponse(
                DETAIL_FORM.replace(
                    'action="ricercaLetture.action"', 'action="https://other.invalid/search"'
                )
            )
        ],
        [
            PortalResponse(DETAIL_FORM),
            PortalResponse(
                READINGS_HTML.replace("?dataDa=01%2F01%2F2026", "https://other.invalid/export?")
            ),
        ],
    ],
)
async def test_toscana_blocks_external_search_or_csv(toscana_client, responses):
    client, session = toscana_client(*responses)

    with pytest.raises(ItalgasError, match="Indirizzo esterno"):
        await client.get_readings(start=START, end=END)

    assert len(session.requests) == 4 + len(responses)
    assert all(url.startswith("https://clienti.toscanaenergia.eu/") for _, url, _ in session.requests)


@pytest.mark.parametrize(
    "conflict",
    ["MTRAAA0001;31/10/2026;1246;Telelettura\n", "MTRBBB0002;31/10/2026;1245.25;Telelettura\n"],
)
async def test_toscana_rejects_conflicting_monthly_rows(toscana_client, conflict):
    client, _ = toscana_client(
        PortalResponse(DETAIL_FORM),
        PortalResponse(READINGS_HTML),
        PortalResponse(TOSCANA_CSV + conflict),
    )

    with pytest.raises(ItalgasError, match="discordanti"):
        await client.get_readings(start=START, end=END)


async def test_toscana_rejects_telelettura_outside_requested_range(toscana_client):
    csv = CSV_HEADER + "MTRAAA0001;31/07/2026;1190;Telelettura\n"
    client, _ = toscana_client(
        PortalResponse(DETAIL_FORM), PortalResponse(READINGS_HTML), PortalResponse(csv)
    )

    with pytest.raises(ItalgasError, match="fuori dal periodo"):
        await client.get_readings(start=START, end=END)


async def test_toscana_accepts_explicit_empty_search(toscana_client):
    empty_results = (
        '<span class="pagebanner not-found">La ricerca non ha prodotto alcun risultato</span>'
    )
    client, session = toscana_client(
        PortalResponse(DETAIL_FORM), PortalResponse(empty_results)
    )

    assert await client.get_readings(start=START, end=END) == []
    assert not session.responses


@pytest.mark.parametrize(
    "export_body",
    [
        None,
        "<html><body>Un errore ha impedito l'esportazione</body></html>",
        "unexpected;header\nfoo;bar",
        CSV_HEADER,
        TOSCANA_CSV + ";30/11/2026;14;Telelettura\n",
        TOSCANA_CSV + "MTRAAA0001;30/11/2026;1x23;Telelettura\n",
    ],
)
async def test_toscana_requires_valid_csv_for_results(toscana_client, export_body):
    html_without_csv = READINGS_HTML.split('<div class="exportlinks">')[0]
    responses = [PortalResponse(html_without_csv)]
    if export_body is not None:
        responses = [PortalResponse(READINGS_HTML), PortalResponse(export_body)]
    client, _ = toscana_client(PortalResponse(DETAIL_FORM), *responses)

    with pytest.raises(ItalgasError, match="CSV"):
        await client.get_readings(start=START, end=END)


async def test_toscana_checks_latest_meter(toscana_client):
    client, _ = toscana_client(
        PortalResponse(DETAIL_FORM),
        PortalResponse(READINGS_HTML),
        PortalResponse(TOSCANA_CSV.replace("MTRAAA0001", "MTRBBB0002")),
    )
    with pytest.raises(ItalgasError, match="Matricola"):
        await client.get_readings(start=START, end=END)


@pytest.mark.parametrize("body", [LOGIN_FORM, "<p>Errore di sistema</p>"])
async def test_toscana_search_error_is_not_an_empty_period(toscana_client, body):
    client, _ = toscana_client(PortalResponse(DETAIL_FORM), PortalResponse(body))
    with pytest.raises(ItalgasError, match="Sessione scaduta|Errore di sistema"):
        await client.get_readings(start=START, end=END)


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
