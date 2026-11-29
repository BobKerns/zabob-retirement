"""symbols.ipynb (#436, #839): the price check, the symbol table and one
symbol's price history, with its research report and a price fetch, read
as the CLI reads them."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from pathlib import Path

import matplotlib
import numpy as np
import pytest

matplotlib.use("Agg")

from zabob.retirement.jupyter import server
from zabob.retirement.sim.connection import ScenarioConnection
from zabob.retirement.sim.notebook_ui import prices_widgets
from zabob.retirement.sim.notebook_ui.prices_widgets import (
    fetch_widget,
    price_check_view,
    price_check_widget,
    price_history_figure,
    price_history_widget,
    report_frame,
    research_widget,
    served_url,
    symbol_table_view,
    symbol_table_widget,
)
from zabob.retirement.sim import prices, research

def test_check_view_puts_the_flagged_lots_first(
    priced_lots: None, test_data_dir: Path, load_test_copy,
) -> None:
    load_test_copy()
    with ScenarioConnection(test_data_dir, "retire_alice") as scenario:
        heading, frame = price_check_view(scenario)
        loose_heading, loose = price_check_view(scenario, 0.5)
    assert [lot for _account, lot in frame.index] == ["old", "bare", "ok"]
    assert list(frame["flag"]) == ["stale", "no price", ""]
    assert heading.startswith("**2 of 3 lot(s) flagged**")
    assert list(loose["flag"]) == ["no price", "", ""]  # 18% is inside 50%
    assert "1 of 3" in loose_heading


def test_check_view_says_so_when_no_lot_has_a_quantity(test_retire_alice_scenario: ScenarioConnection) -> None:
    heading, frame = price_check_view(test_retire_alice_scenario)
    assert frame.empty and "no lot with a symbol and a quantity" in heading


def test_check_widget_reruns_when_the_tolerance_changes(
    priced_lots: None, test_data_dir: Path, load_test_copy,
) -> None:
    load_test_copy()
    with ScenarioConnection(test_data_dir, "retire_alice") as scenario:
        widget = price_check_widget(scenario)
        tolerance, _out = widget.children
        assert tolerance.value == 1.0
        tolerance.value = 50.0  # must not raise


def test_symbol_table_names_each_symbol_with_its_prices(
    qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    frame = symbol_table_view(test_retire_alice_scenario)
    assert frame.loc["QQQ", "name"] == "Nasdaq 100"
    assert frame.loc["QQQ", "prices"] == "3"
    assert (frame.loc["QQQ", "latest_price"], frame.loc["QQQ", "latest_date"]) == ("609.00", "2026-10-13")
    assert frame.loc["ABCDX", "prices"] == "none"
    assert len(symbol_table_widget(test_retire_alice_scenario).children) == 1


def test_history_widget_offers_every_symbol_and_limits_by_date(
    qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    widget = price_history_widget(test_retire_alice_scenario)
    selectors, out, research, _queue, fetch = widget.children
    picker, _other, since, zero = selectors.children
    zero.value = True  # redraws from 0; must not raise
    # ABCDX has no prices yet: offered, so Fetch can get them (#839).
    assert ("QQQ - Nasdaq 100", "QQQ") in picker.options
    assert ("ABCDX - A fund", "ABCDX") in picker.options
    assert not any(value in ("CASH", "CD") for _label, value in picker.options)
    since.value = date(2026, 10, 1)  # must not raise
    since.value = date(2030, 1, 1)  # nothing that late: says so
    picker.value = "ABCDX"  # no prices: says so
    assert fetch.get_title(0) == "Fetch prices (sim prices fetch)"
    assert "sim symbol research ABCDX" in research.children[0].children[0].value


def test_history_widget_with_no_symbols_takes_a_typed_one(tmp_path: Path) -> None:
    class _Source:
        data_dir = tmp_path

    widget = price_history_widget(_Source())  # ty: ignore[invalid-argument-type] - a stand-in
    picker, other, _since, _zero = widget.children[0].children
    assert picker.value is None and not widget.children[2].children  # nothing to show research of
    other.value = "newx"
    assert "sim symbol research NEWX" in widget.children[2].children[0].children[0].value
    other.value = "CD"  # no ticker: nothing to fetch or research
    assert not widget.children[2].children


def test_other_symbol_fetches_one_the_data_repo_lacks_and_marks_it_no_auto(
    fake_provider: None, qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #852: a look at a symbol that isn't in the data repo.
    shown: list[str] = []
    monkeypatch.setattr(prices_widgets, "display", lambda item, **_: shown.append(str(getattr(item, "data", item))))
    widget = price_history_widget(test_retire_alice_scenario)
    _picker, other, _since, _zero = widget.children[0].children
    other.value = "newx"
    assert any("no prices for NEWX" in line for line in shown)
    _since, _provider, _refresh, _dry_run, go, _out = _fetch_parts(widget.children[4].children[0])
    go.click()
    assert (qqq_prices / "prices" / "security_price__NEWX.csv").exists()
    assert prices.no_auto_symbols(qqq_prices) == {"NEWX"}
    assert any("NEWX: new to the data repo, so marked no_auto" in line for line in shown)
    assert any("**NEWX**: 2 price(s)" in line for line in shown)  # redrawn with them
    # Marked no_auto, it is still offered (unlike no_fetch).
    picker = price_history_widget(test_retire_alice_scenario).children[0].children[0]
    assert "NEWX" in [value for _label, value in picker.options]
    # A pick from the list clears the typed one.
    picked = price_history_widget(test_retire_alice_scenario)
    picked.children[0].children[1].value = "zzz"
    picked.children[0].children[0].value = "QQQ"
    assert picked.children[0].children[1].value == ""


def test_history_figure_starts_the_axis_at_zero_when_asked(qqq_prices: Path) -> None:
    history = prices.price_history(qqq_prices / "prices", "QQQ")
    assert history is not None
    assert price_history_figure(history, "QQQ").axes[0].get_ylim()[0] > 300
    assert price_history_figure(history, "QQQ", zero=True).axes[0].get_ylim()[0] == 0


def test_history_figure_draws_every_stored_price(qqq_prices: Path) -> None:
    history = prices.price_history(qqq_prices / "prices", "QQQ")
    assert history is not None
    fig = price_history_figure(history, "QQQ")
    line = fig.axes[0].get_lines()[0]
    assert np.asarray(line.get_ydata()).tolist() == [400.0, 580.0, 609.0]


def test_symbol_table_counts_a_scenarios_own_prices_as_present(
    scenario_own_prices: None, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    frame = symbol_table_view(test_retire_alice_scenario)
    assert frame.loc["QQQX", "prices"] == "0 (own file in retire_alice)"  # not "none", so not red


class _FakeProvider:
    name = "fake"
    names = {"ABCDX": "A Fund From The Provider"}

    def closes(self, symbol, start, end):  # noqa: ARG002
        return [(date(2024, 12, 31), Decimal("9.50")), (date(2025, 1, 31), Decimal("10.00"))]


@pytest.fixture
def fake_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(prices.PRICE_PROVIDERS, "yahoo", _FakeProvider)


def _fetch_parts(widget):
    (since, provider), (refresh, dry_run, go), out = (*widget.children[0].children,), \
        (*widget.children[1].children,), widget.children[2]
    return since, provider, refresh, dry_run, go, out


def test_fetch_widget_matches_the_fetch_commands_options_and_default(
    qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    since, provider, refresh, dry_run, go, _out = _fetch_parts(
        fetch_widget(test_retire_alice_scenario, lambda: "QQQ", lambda: None))
    # retire_alice and base start 2026-05: the December before that year, as `sim prices fetch`.
    assert since.value == date(2025, 12, 1)
    assert provider.value == "yahoo" and "yahoo" in provider.options
    assert (refresh.value, dry_run.value, go.description) == (False, False, "Fetch")


def test_fetch_widget_fills_in_older_history_and_redraws(
    fake_provider: None, qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    redrawn = []
    since, _provider, _refresh, dry_run, go, _out = _fetch_parts(
        fetch_widget(test_retire_alice_scenario, lambda: "ABCDX", lambda: redrawn.append(True)))
    since.value = date(2024, 12, 1)
    dry_run.value = True
    go.click()
    assert not (qqq_prices / "prices" / "security_price__ABCDX.csv").exists() and not redrawn
    dry_run.value = False
    go.click()
    history = prices.price_history(qqq_prices / "prices", "ABCDX")
    assert history is not None and list(history["effective_date"]) == [date(2024, 12, 31), date(2025, 1, 31)]
    assert redrawn == [True]
    # securities.csv already names ABCDX: the provider's name doesn't replace it.
    assert "ABCDX,A fund" in (qqq_prices / "securities.csv").read_text(encoding="utf-8")


def _servers(monkeypatch: pytest.MonkeyPatch, root: Path, url: str = "http://127.0.0.1:8888/user/alice/") -> None:
    found = server.Server(url=url, token="t", root_dir=root.resolve(), pid=1, port=8888)
    monkeypatch.setattr(server, "running", lambda: [found])


def test_served_url_is_the_files_route_of_the_server_serving_the_notebook(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    report = tmp_path / "data" / "research" / "QQQ" / "2026-11-02" / "report.html"
    report.parent.mkdir(parents=True)
    report.write_text("<html></html>", encoding="utf-8")
    (tmp_path / "notebooks").mkdir()
    _servers(monkeypatch, tmp_path)
    assert served_url(report, cwd=tmp_path / "notebooks") == (
        "/user/alice/files/data/research/QQQ/2026-11-02/report.html")
    # A server whose root holds the notebook but not the data repo can't serve it.
    _servers(monkeypatch, tmp_path / "notebooks")
    assert served_url(report, cwd=tmp_path / "notebooks") is None


def test_served_url_links_the_hubs_data_repo_directly(
    qqq_research: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hub's layout (hub_config.spawn_environment): the server's root is
    the login's home, with the repo (and its notebooks) and the data repo
    under it, so the resolved report path is under the root as it is."""
    data = qqq_research.parents[3]
    home = data.parent  # the data repo is <home>/data
    (home / "repo" / "notebooks").mkdir(parents=True)
    _servers(monkeypatch, home, "https://hub.example/user/alice/")
    with ScenarioConnection(data, "retire_alice") as scenario:
        report = research.latest_report(scenario.data_dir, "QQQ")
    assert report is not None
    assert served_url(report, cwd=home / "repo" / "notebooks") == (
        f"/user/alice/files/{data.name}/research/QQQ/2026-11-02-2/report.html")


def test_served_url_gives_no_link_under_sim_jupyter_start(
    qqq_research: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """`sim jupyter start` serves the repo's notebooks/ alone, so a data repo
    beside it, even linked at data/private, can't be linked: the widget
    falls back to the path and Open in browser."""
    repo = tmp_path / "repo"
    (repo / "notebooks").mkdir(parents=True)
    (repo / "data").mkdir()
    (repo / "data" / "private").symlink_to(qqq_research.parents[3])
    _servers(monkeypatch, repo / "notebooks", "http://localhost:8888/")
    with ScenarioConnection(repo / "data" / "private", "retire_alice") as scenario:
        report = research.latest_report(scenario.data_dir, "QQQ")
    assert report is not None and served_url(report, cwd=repo / "notebooks") is None


def test_served_url_reaches_a_data_repo_through_the_roots_symlink(
    qqq_research: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """A server started by hand at the repo's top: the data repo lives
    elsewhere behind data/private, and ScenarioConnection resolves it, so the
    report path arrives as the symlink's target."""
    repo = tmp_path / "repo"
    (repo / "notebooks").mkdir(parents=True)
    (repo / "data").mkdir()
    (repo / "data" / "private").symlink_to(qqq_research.parents[3])
    _servers(monkeypatch, repo, "http://localhost:8888/")
    with ScenarioConnection(repo / "data" / "private", "retire_alice") as scenario:
        report = research.latest_report(scenario.data_dir, "QQQ")
    assert report is not None and repo not in report.parents  # resolved, as the widget gets it
    assert served_url(report, cwd=repo / "notebooks") == (
        "/files/data/private/research/QQQ/2026-11-02-2/report.html")


def test_research_widget_links_where_served_and_offers_a_button_elsewhere(
    qqq_research: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(prices_widgets, "served_url", lambda _p: "/files/report.html")
    linked = research_widget(qqq_research, "QQQ").children[0].children
    assert 'href="/files/report.html" target="_blank"' in linked[0].value
    assert [w.description for w in linked[1:]] == ["Show here"]

    monkeypatch.setattr(prices_widgets, "served_url", lambda _p: None)
    monkeypatch.delenv("ZABOB_HUB_LOGIN", raising=False)
    opened = []
    monkeypatch.setattr(prices_widgets.webbrowser, "open", opened.append)
    local = research_widget(qqq_research, "QQQ").children[0].children
    assert str(qqq_research) in local[0].value
    local[1].click()
    assert opened == [qqq_research.as_uri()]

    # Under the hub the browser is on another machine: no button that opens one here.
    monkeypatch.setenv("ZABOB_HUB_LOGIN", "alice")
    hub = research_widget(qqq_research, "QQQ").children[0].children
    assert [w.description for w in hub[1:]] == ["Show here"]
    hub[1].value = True  # shows it inline; must not raise


def test_report_frame_is_sandboxed_and_opens_links_in_a_new_tab(qqq_research: Path) -> None:
    frame = report_frame(qqq_research)
    assert frame.startswith('<div><iframe sandbox="allow-popups allow-popups-to-escape-sandbox"')
    assert "allow-scripts" not in frame
    assert "&lt;base target=&quot;_blank&quot;&gt;" in frame and "QQQ 2026-11-02-2" in frame


def test_report_frame_keeps_the_doctype_first(qqq_research: Path) -> None:
    qqq_research.write_text('<!doctype html>\n<html><head><meta charset="utf-8"></head><body>x</body></html>',
                            encoding="utf-8")
    frame = report_frame(qqq_research)
    assert 'srcdoc="&lt;!doctype html&gt;\n&lt;html&gt;&lt;head&gt;&lt;base target=&quot;_blank&quot;&gt;' in frame


def test_fetch_widget_warns_of_a_no_fetch_symbol_and_goes_ahead(
    fake_provider: None, qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(prices_widgets, "display", lambda item, **_: shown.append(str(getattr(item, "data", item))))
    (qqq_prices / "securities.csv").write_text("symbol,name,no_fetch\nABCDX,A fund,1\n", encoding="utf-8")
    # Kept in dollars, it has nothing to chart: not offered (Bob, #839).
    picker = price_history_widget(test_retire_alice_scenario).children[0].children[0]
    assert "ABCDX" not in [value for _label, value in picker.options] and "QQQ" in picker.value
    _since, _provider, _refresh, _dry_run, go, _out = _fetch_parts(
        fetch_widget(test_retire_alice_scenario, lambda: "ABCDX", lambda: None))
    go.click()
    assert any("ABCDX is marked no_fetch" in line for line in shown)
    assert (qqq_prices / "prices" / "security_price__ABCDX.csv").exists()


def test_queue_research_queues_it_clears_the_report_and_shows_the_new_one(
    qqq_research: Path, test_retire_alice_scenario: ScenarioConnection, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #852: queued to the background builder, not run in the kernel.
    from zabob.retirement.sim import builder

    asked: list[str] = []

    def queue(data_dir: Path, symbol: str) -> tuple[float, str]:
        asked.append(symbol)
        return time.time(), f"queued {symbol} for research; asked the background builder to look again"

    monkeypatch.setattr(builder, "queue_research", queue)
    monkeypatch.setattr(prices_widgets, "POLL_SECONDS", 0.01)
    widget = price_history_widget(test_retire_alice_scenario, symbol="QQQ")
    research_box, (button, status) = widget.children[2], widget.children[3].children
    assert research_box.children  # the 2026-11-02-2 report
    button.click()
    assert asked == ["QQQ"] and not research_box.children  # cleared while it runs
    assert "Queued QQQ for research" in status.value
    widget.children[0].children[3].value = True  # Show 0 redraws: the old report stays hidden
    assert not research_box.children
    newer = qqq_research.parents[1] / "2026-11-28" / "report.html"
    newer.parent.mkdir()
    newer.write_text("<html><body>QQQ 2026-11-28</body></html>", encoding="utf-8")
    deadline = time.monotonic() + 10
    while "ready" not in status.value and time.monotonic() < deadline:
        time.sleep(0.02)
    assert status.value == "QQQ&#x27;s research is ready."
    assert "QQQ/2026-11-28/report.html" in research_box.children[0].children[0].children[0].value


def test_queue_research_says_why_it_was_not_queued(
    qqq_prices: Path, test_retire_alice_scenario: ScenarioConnection,
) -> None:
    widget = price_history_widget(test_retire_alice_scenario, symbol="QQQ")
    button, status = widget.children[3].children
    button.click()  # the tests switch the builder off
    assert "Not queued: background builds are off" in status.value
    assert "sim symbol research QQQ" in status.value


def test_the_research_waiter_reports_a_failure_and_waiting_to_merge(
    qqq_prices: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zabob.retirement.sim import research_schedule

    said: list[str] = []
    waiter = prices_widgets.ResearchWaiter(qqq_prices, "NEWX", None, 100.0, lambda _r: None, said.append)
    state: dict = {"queued": [{"symbol": "NEWX", "at": 100.0}]}
    monkeypatch.setattr(research_schedule, "read_state", lambda _data: state)
    assert not waiter.check() and not waiter.check()
    assert said == ["NEWX is queued for research; the report shows here when it is ready"]  # once
    state.update(queued=[], waiting="main has uncommitted changes")
    monkeypatch.setattr(research_schedule, "last_researched", lambda _data: {"NEWX": 150.0})
    assert not waiter.check()
    assert said[-1].startswith("NEWX is researched, waiting to merge into the data repo's main: "
                               "main has uncommitted changes")
    state["failing"] = {"NEWX": {"error": "the skill gave up", "at": 200.0}}
    assert waiter.check()
    assert said[-1] == "research of NEWX failed: the skill gave up"
