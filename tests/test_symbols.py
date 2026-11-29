"""`sim symbol add|edit|delete|list`: a stock or fund's name, allocation and prices (#127, #191)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from zabob.retirement.cli import main
from zabob.retirement.sim import prices, symbols
from zabob.retirement.sim.prices import PriceError


class _Provider:
    name = "fake"

    def __init__(self, known: set[str]) -> None:
        self.known = known

    def closes(self, symbol, start, end):  # noqa: ARG002
        if symbol not in self.known:
            raise PriceError("not found")
        return [(date(2026, 5, 29), Decimal("11.50")), (date(2026, 6, 2), Decimal("12.50"))]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(prices.PRICE_PROVIDERS, "yahoo", lambda: _Provider({"ABCDX"}))


def _sim(data_dir: Path, *args: str, input: str | None = None):
    return CliRunner().invoke(main, ["sim", "symbol", *args, "--data-dir", str(data_dir)],
                              input=input, terminal_width=200)


def test_add_writes_name_weights_and_prices(test_data_dir: Path, provider: None, load_test_copy) -> None:
    result = _sim(test_data_dir, "add", "ABCDX", "--name", "A Balanced Fund",
                  "--weight", "stock_us=60", "--weight", "bond=40%")
    assert result.exit_code == 0, result.output
    assert "ABCDX,A Balanced Fund" in (test_data_dir / "securities.csv").read_text(encoding="utf-8")
    allocations = (test_data_dir / "allocations.csv").read_text(encoding="utf-8").splitlines()
    assert allocations[1:] == ["ABCDX,,stock_us,60%", "ABCDX,,bond,40%"]  # % added on the way in
    assert (test_data_dir / "prices" / "security_price__ABCDX.csv").exists()
    load_test_copy()  # what it wrote loads


def test_add_without_weights_points_to_the_guide(test_data_dir: Path) -> None:
    result = _sim(test_data_dir, "add", "ABCDX", "--no-fetch")
    assert result.exit_code == 0, result.output
    assert "unclassified" in result.output and "Part 4.11" in result.output
    assert not (test_data_dir / "prices" / "security_price__ABCDX.csv").exists()


@pytest.mark.parametrize(("args", "message"), [
    (["--weight", "stock_us=60%", "--weight", "bond=30%"], "add up to 90%, not 100%"),
    (["--weight", "stocks=100%"], "unknown asset class 'stocks'"),
    (["--weight", "stock_us"], "must be CLASS=PERCENT"),
    (["--as-of", "2026-01"], "give the weights too"),
    (["--weight", "bond=100%", "--as-of", "soon"], "not a YYYY-MM month"),
    (["--weight", "stock_us=110%", "--weight", "bond=-10%"], "weight percent value '110%' must be between 0 and 100"),
])
def test_add_refuses_rows_that_would_not_load(test_data_dir: Path, args: list[str], message: str) -> None:
    before = (test_data_dir / "allocations.csv").read_text(encoding="utf-8")
    result = _sim(test_data_dir, "add", "ABCDX", "--no-fetch", *args)
    assert result.exit_code != 0
    assert message in result.output
    assert (test_data_dir / "allocations.csv").read_text(encoding="utf-8") == before


def test_add_refuses_a_second_name_or_a_second_set_for_one_date(test_data_dir: Path) -> None:
    first = _sim(test_data_dir, "add", "ABCDX", "--no-fetch", "--name", "A Fund",
                 "--weight", "bond=100%", "--as-of", "2026-01")
    assert first.exit_code == 0, first.output
    renamed = _sim(test_data_dir, "add", "ABCDX", "--no-fetch", "--name", "Another")
    assert renamed.exit_code != 0 and "already in securities.csv, named 'A Fund'" in renamed.output
    same_month = _sim(test_data_dir, "add", "ABCDX", "--no-fetch", "--weight", "cash=100%",
                      "--as-of", "2026-01-15")
    assert same_month.exit_code != 0 and "already has weights as of 2026-01-15" in same_month.output
    later = _sim(test_data_dir, "add", "ABCDX", "--no-fetch", "--weight", "cash=100%", "--as-of", "2027-01")
    assert later.exit_code == 0, later.output  # a later set follows a glide path


def test_add_puts_back_the_first_file_when_the_second_cannot_be_written(
    test_data_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = (test_data_dir / "securities.csv").read_bytes()
    real_replace = symbols.os.replace

    def replace(src, dst):
        if Path(dst).name == "allocations.csv":
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(symbols.os, "replace", replace)
    with pytest.raises(OSError, match="disk full"):
        symbols.add_symbol(test_data_dir, "ABCDX", name="A Fund", weights={"bond": "100%"})
    assert (test_data_dir / "securities.csv").read_bytes() == before
    assert not list(test_data_dir.glob(".*.csv.*"))  # no temp files left


def test_add_keeps_the_rows_when_the_fetch_fails(test_data_dir: Path, provider: None) -> None:
    result = _sim(test_data_dir, "add", "ZZZ", "--weight", "other=100%")
    assert result.exit_code != 0
    assert "ZZZ was added, but its prices could not be fetched" in result.output
    assert "ZZZ,,other,100%" in (test_data_dir / "allocations.csv").read_text(encoding="utf-8")


def test_guided_add_asks_and_prints_the_command(test_data_dir: Path) -> None:
    answers = "ABCDX\nA Fund\nstock_us=50% bond=40%\nstock_us=50% bond=50%\n2026-01\n"
    result = _sim(test_data_dir, "add", "--no-fetch", input=answers)
    assert result.exit_code == 0, result.output
    assert "these add up to 90%, not 100%" in result.output  # asked again
    assert ("equivalent command: sim symbol add ABCDX --name 'A Fund' --weight stock_us=50% "
            "--weight bond=50% --as-of 2026-01 --no-fetch") in result.output
    assert "ABCDX,2026-01,bond,50%" in (test_data_dir / "allocations.csv").read_text(encoding="utf-8")


def test_list_shows_every_symbol_and_its_gaps(
    test_data_dir: Path, provider: None, add_account_value,
) -> None:
    assert _sim(test_data_dir, "add", "ABCDX", "--name", "A Fund", "--weight", "bond=100%").exit_code == 0
    add_account_value("Asset_Roth_Alice", lot="x", symbol="QQQX", quantity="10", opening_balance="1.00")
    frame = symbols.symbol_table(test_data_dir).set_index("symbol")
    assert frame.loc["ABCDX", "allocation"] == "bond 100%"
    assert frame.loc["ABCDX", "prices"] == 2 and frame.loc["ABCDX", "latest_date"] == "2026-06-02"
    assert frame.loc["QQQX", "allocation"] == "" and frame.loc["QQQX", "prices"] == 0
    assert frame.loc["QQQX", "held_by"] == ["retire_alice: Asset_Roth_Alice (x)"]
    result = _sim(test_data_dir, "list")
    assert result.exit_code == 0, result.output
    assert "ABCDX" in result.output and "QQQX" in result.output and "none" in result.output


def test_list_counts_a_scenarios_own_prices_and_needs_none_for_cd(
    test_data_dir: Path, add_account_value, retire_alice_csv,
) -> None:
    own = retire_alice_csv("prices")
    own.mkdir(exist_ok=True)
    (own / "security_price__QQQX.csv").write_text("effective_date,price\n2026-05-29,10.00\n", encoding="utf-8")
    add_account_value("Asset_Roth_Alice", lot="x", symbol="QQQX", quantity="10", opening_balance="1.00")
    add_account_value("Asset_Savings", lot="cd", symbol="CD", opening_balance="5000.00")
    frame = symbols.symbol_table(test_data_dir).set_index("symbol")
    assert frame.loc["QQQX", "scenario_prices"] == ["retire_alice"]
    result = CliRunner().invoke(main, ["sim", "symbol", "list", "--data-dir", str(test_data_dir)],
                                env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    rows = {line.split("│")[1].strip(): line.split("│") for line in result.output.splitlines()
            if line.count("│") > 2}
    assert rows["QQQX"][4].strip() == "0"  # not "none": retire_alice has its own file
    assert "own file in retire_alice" in result.output
    assert rows["CD"][4].strip() == "-"  # a CD has no ticker, so no prices to miss


def test_add_writes_a_ticker_in_upper_case(test_data_dir: Path) -> None:
    result = _sim(test_data_dir, "add", "abcdx", "--no-fetch", "--weight", "bond=100%")
    assert result.exit_code == 0, result.output
    assert "ABCDX,,bond,100%" in (test_data_dir / "allocations.csv").read_text(encoding="utf-8")
    assert result.output.startswith("ABCDX:")


def test_add_keeps_the_case_of_an_account_lot_key(test_data_dir: Path, load_test_copy) -> None:
    # An <account>:<lot> row classes a lot by its names as written, so it
    # mustn't be upper-cased like a ticker, nor looked up for prices (#410).
    result = _sim(test_data_dir, "add", "Asset_TraditionalIRA_Alice:default", "--weight", "stock_us=100%")
    assert result.exit_code == 0, result.output
    allocations = (test_data_dir / "allocations.csv").read_text(encoding="utf-8").splitlines()
    assert allocations[-1] == "Asset_TraditionalIRA_Alice:default,,stock_us,100%"
    assert not list((test_data_dir / "prices").glob("security_price__Asset*"))
    assert not any("did you mean" in note for note in load_test_copy().unused)


def test_load_notes_an_account_lot_key_in_the_wrong_case(test_data_dir: Path, load_test_copy) -> None:
    with (test_data_dir / "allocations.csv").open("a", encoding="utf-8") as f:
        f.write("ASSET_TRADITIONALIRA_ALICE:default,,stock_us,100%\n")
    notes = load_test_copy().unused
    assert any("did you mean Asset_TraditionalIRA_Alice?" in note for note in notes), notes


# ---------- #640: the no_fetch mark ----------


def test_add_never_fetch_marks_the_row_and_fetches_nothing(test_data_dir: Path, provider: None) -> None:
    result = _sim(test_data_dir, "add", "XOLD", "--never-fetch")
    assert result.exit_code == 0, result.output
    assert "XOLD: marked no_fetch" in result.output
    assert (test_data_dir / "securities.csv").read_text(encoding="utf-8").splitlines()[-1] == "XOLD,,1"
    assert prices.no_fetch_symbols(test_data_dir) == {"XOLD"}
    assert not (test_data_dir / "prices" / "security_price__XOLD.csv").exists()


def test_add_clears_no_auto_and_no_auto_sets_it(test_data_dir: Path, load_test_copy) -> None:
    # #852: adding puts it on the builder's schedules.
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nNEWX,New fund,1\n", encoding="utf-8")
    result = _sim(test_data_dir, "add", "NEWX", "--no-fetch")
    assert result.exit_code == 0, result.output
    assert "NEWX: no_auto cleared" in result.output
    assert prices.no_auto_symbols(test_data_dir) == set()
    assert symbols.security_name(test_data_dir, "NEWX") == "New fund"  # kept
    marked = _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--no-auto")
    assert marked.exit_code == 0, marked.output
    assert "NEWX: marked no_auto" in marked.output
    fresh = _sim(test_data_dir, "add", "OTHER", "--no-fetch", "--no-auto")
    assert fresh.exit_code == 0, fresh.output
    assert prices.no_auto_symbols(test_data_dir) == {"NEWX", "OTHER"}
    load_test_copy()  # what it wrote loads
    # Neither edit nor a weights write clears it.
    assert _sim(test_data_dir, "edit", "NEWX", "--weight", "bond=100%").exit_code == 0
    assert "NEWX" in prices.no_auto_symbols(test_data_dir)
    assert "marked no_auto" in _sim(test_data_dir, "edit", "NEWX", "--name", "Renamed").output


def test_no_research_is_set_and_cleared_by_add_and_edit(test_data_dir: Path, load_test_copy) -> None:
    # #866: off the monthly research, still on the daily fetch.
    result = _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--no-research")
    assert result.exit_code == 0, result.output
    assert "NEWX: marked no_research" in result.output
    assert prices.no_research_symbols(test_data_dir) == {"NEWX"}
    assert prices.no_auto_symbols(test_data_dir) == set()
    load_test_copy()  # what it wrote loads
    again = _sim(test_data_dir, "add", "NEWX", "--no-fetch")  # left out: the mark stays
    assert again.exit_code == 0, again.output
    assert "no_research" not in again.output
    assert prices.no_research_symbols(test_data_dir) == {"NEWX"}
    edited = _sim(test_data_dir, "edit", "NEWX", "--may-research")
    assert edited.exit_code == 0, edited.output
    assert "fetched and researched" in edited.output
    assert prices.no_research_symbols(test_data_dir) == set()
    marked = _sim(test_data_dir, "edit", "NEWX", "--no-research")
    assert "marked no_research: fetched, researched only when named" in marked.output
    cleared = _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--may-research")
    assert "NEWX: no_research cleared" in cleared.output
    assert symbols.symbol_table(test_data_dir).set_index("symbol").loc["NEWX", "no_research"] == False  # noqa: E712


def test_guided_edit_asks_for_no_research(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name\nNEWX,New fund\n", encoding="utf-8")
    # name (kept), no_fetch? no, no_research? yes, weights (kept)
    result = _sim(test_data_dir, "edit", "NEWX", input="\nn\ny\n\n")
    assert result.exit_code == 0, result.output
    assert "mark it no_research" in result.output
    assert prices.no_research_symbols(test_data_dir) == {"NEWX"}
    # no_auto already keeps it off the research schedule, so it isn't asked.
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nNEWX,New fund,1\n", encoding="utf-8")
    by_hand = _sim(test_data_dir, "edit", "NEWX", input="\nn\n\n")
    assert by_hand.exit_code == 0, by_hand.output
    assert "mark it no_research" not in by_hand.output


def test_putting_a_symbol_on_a_lot_clears_no_auto_but_a_held_one_keeps_it(
    test_data_dir: Path, add_account_value,
) -> None:
    # #852 (Bob): a symbol on a lot is one kept; one already held stays marked on purpose.
    add_account_value("Asset_Roth_Alice", lot="held", symbol="KEPT", opening_balance="1.00")
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nKEPT,,1\nNEWX,New fund,1\n",
                                                   encoding="utf-8")
    result = CliRunner().invoke(main, ["sim", "account", "lot", "add", "Asset_Roth_Alice", "fresh",
                                       "--symbol", "NEWX", "--opening-balance", "100", "--subkind", "roth_ira",
                                       "--scenario", "retire_alice", "--data-dir", str(test_data_dir)],
                                terminal_width=200)
    assert result.exit_code == 0, result.output
    assert "NEWX: no_auto cleared in securities.csv, since a lot now holds it" in result.output
    assert prices.no_auto_symbols(test_data_dir) == {"KEPT"}
    # Another lot for a symbol a lot held already keeps a mark given on purpose.
    second = CliRunner().invoke(main, ["sim", "account", "lot", "add", "Asset_Roth_Alice", "more",
                                       "--symbol", "KEPT", "--opening-balance", "5", "--subkind", "roth_ira",
                                       "--scenario", "retire_alice", "--data-dir", str(test_data_dir)],
                                terminal_width=200)
    assert second.exit_code == 0, second.output
    assert prices.no_auto_symbols(test_data_dir) == {"KEPT"}
    # An edit that leaves the symbols where they were clears nothing.
    edited = CliRunner().invoke(main, ["sim", "account", "lot", "edit", "Asset_Roth_Alice", "held",
                                       "--opening-balance", "2.00", "--scenario", "retire_alice",
                                       "--data-dir", str(test_data_dir)], terminal_width=200)
    assert edited.exit_code == 0, edited.output
    assert prices.no_auto_symbols(test_data_dir) == {"KEPT"}


def test_add_names_a_symbol_whose_row_has_no_name(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nNEWX,,1\n", encoding="utf-8")
    result = _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--name", "New fund")
    assert result.exit_code == 0, result.output
    assert symbols.security_name(test_data_dir, "NEWX") == "New fund"
    assert prices.no_auto_symbols(test_data_dir) == set()


def test_add_takes_a_name_in_place_of_the_one_a_look_up_found(test_data_dir: Path, provider: None) -> None:
    # #852: the look-up named it; adding it with a name of your own isn't refused.
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nNEWX,Provider Name,1\n",
                                                   encoding="utf-8")
    result = _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--name", "My Fund", "--weight", "stock_us=100%")
    assert result.exit_code == 0, result.output
    assert "named 'My Fund' in securities.csv, in place of 'Provider Name'" in result.output
    assert symbols.security_name(test_data_dir, "NEWX") == "My Fund"
    assert prices.no_auto_symbols(test_data_dir) == set()
    assert symbols.latest_set(test_data_dir, "NEWX") is not None
    # The same name again is no change; another one, on a row not marked, is still refused.
    assert _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--name", "My Fund").exit_code == 0
    assert "already in securities.csv" in _sim(test_data_dir, "add", "NEWX", "--no-fetch", "--name", "X").output


def test_add_of_a_symbol_with_no_other_trace_writes_its_row(test_data_dir: Path) -> None:
    # #852: so a research's mark waiting to merge finds it named.
    result = _sim(test_data_dir, "add", "LONE", "--no-fetch")
    assert result.exit_code == 0, result.output
    assert symbols.security_name(test_data_dir, "LONE") == ""


def test_require_ticker_refuses_cash_cd_and_lot_keys() -> None:
    assert symbols.require_ticker("vti") == "VTI"
    for key in ("CASH", "cd", "Acct:lot"):
        with pytest.raises(ValueError, match="isn't a ticker"):
            symbols.require_ticker(key)


def test_unknown_symbols_are_those_named_nowhere(test_data_dir: Path, add_account_value) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name\nQQQ,Q\n", encoding="utf-8")
    add_account_value("Asset_Roth_Alice", lot="x", symbol="HELD", opening_balance="1.00")
    assert symbols.unknown(test_data_dir, {"QQQ", "HELD", "NEWX", "CASH", "Acct:lot"}) == {"NEWX"}


def test_list_and_show_mark_a_no_auto_symbol(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name,no_auto\nNEWX,New fund,1\n", encoding="utf-8")
    assert symbols.symbol_table(test_data_dir).set_index("symbol").loc["NEWX", "no_auto"]
    assert "on request" in _sim(test_data_dir, "list").output
    shown = _sim(test_data_dir, "show", "NEWX")
    assert shown.exit_code == 0, shown.output
    assert "(on request)" in shown.output
    assert "no_auto: `sim symbol add NEWX` puts it on the schedule" in shown.output


def test_edit_marks_a_symbol_with_no_row_and_clears_the_mark(test_data_dir: Path, load_test_copy) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name\nVTI,Total market\n", encoding="utf-8")
    result = _sim(test_data_dir, "edit", "gone", "--never-fetch")
    assert result.exit_code == 0, result.output
    assert "GONE: name (none); marked no_fetch" in result.output
    assert (test_data_dir / "securities.csv").read_text(encoding="utf-8").splitlines() == [
        "symbol,name,no_fetch", "VTI,Total market,", "GONE,,1"]
    load_test_copy()  # what it wrote loads
    assert _sim(test_data_dir, "edit", "GONE", "--may-fetch").exit_code == 0
    assert prices.no_fetch_symbols(test_data_dir) == set()
    assert "unchanged" in _sim(test_data_dir, "edit", "GONE", "--may-fetch").output


def test_guided_edit_asks_for_the_name_the_mark_and_the_weights(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name\nVTI,Total market\n", encoding="utf-8")
    result = _sim(test_data_dir, "edit", "VTI", input="Total stock market\ny\n\n")  # blank: keep weights
    assert result.exit_code == 0, result.output
    assert symbols.security_name(test_data_dir, "VTI") == "Total stock market"
    assert prices.no_fetch_symbols(test_data_dir) == {"VTI"}


def test_list_shows_the_no_fetch_mark(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name,no_fetch\nXOLD,Old fund,1\n", encoding="utf-8")
    frame = symbols.symbol_table(test_data_dir)
    assert frame.set_index("symbol").loc["XOLD", "no_fetch"]
    assert "never fetched" in _sim(test_data_dir, "list").output


def test_each_symbol_has_one_schedule(test_data_dir: Path) -> None:
    # #862: the marks nest, so one column says what the builder does with each.
    (test_data_dir / "securities.csv").write_text(
        "symbol,name,no_fetch,no_auto,no_research\n"
        "AAA,,,,\nBBB,,,,1\nCCC,,,1,1\nDDD,,1,1,1\nCASH,Cash,,,\n", encoding="utf-8")
    schedule = symbols.symbol_table(test_data_dir).set_index("symbol")["schedule"]
    assert schedule[["AAA", "BBB", "CCC", "DDD", "CASH"]].tolist() == [
        "prices + research", "prices only", "on request", "never fetched", ""]
    listed = _sim(test_data_dir, "list")
    assert listed.exit_code == 0, listed.output
    assert "Schedule" in listed.output and "prices only" in listed.output
    shown = _sim(test_data_dir, "show", "BBB", "--json")
    assert '"schedule": "prices only"' in shown.output.replace('":"', '": "')
    assert '"no_research": true' in shown.output.replace('":', '": ').replace(":  ", ": ")



def _allocations(data_dir: Path) -> list[str]:
    return (data_dir / "allocations.csv").read_text(encoding="utf-8").splitlines()[1:]


def test_edit_weights_correct_the_latest_set_and_keep_its_date(test_data_dir: Path, load_test_copy) -> None:
    (test_data_dir / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nTGT,,stock_us,90%\nTGT,,bond,10%\n"
        "TGT,2030-01,stock_us,60%\nTGT,2030-01,bond,40%\nVTI,,stock_us,100%\n", encoding="utf-8")
    result = _sim(test_data_dir, "edit", "tgt", "--weight", "stock_us=55", "--weight", "bond=45%")
    assert result.exit_code == 0, result.output
    assert "TGT: stock_us 55%, bond 45% as of 2030-01 (replaced allocations.csv)" in result.output
    assert _allocations(test_data_dir) == [
        "TGT,,stock_us,90%", "TGT,,bond,10%",
        "TGT,2030-01,stock_us,55%", "TGT,2030-01,bond,45%", "VTI,,stock_us,100%"]
    load_test_copy()  # what it wrote loads


def test_edit_weights_as_of_adds_a_dated_set_or_replaces_that_months(test_data_dir: Path) -> None:
    (test_data_dir / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nTGT,,stock_us,90%\nTGT,,bond,10%\n", encoding="utf-8")
    added = _sim(test_data_dir, "edit", "TGT", "--weight", "bond=100%", "--as-of", "2040-01")
    assert added.exit_code == 0, added.output
    assert "as of 2040-01 (added to allocations.csv)" in added.output
    fixed = _sim(test_data_dir, "edit", "TGT", "--weight", "cash=100%", "--as-of", "2040-01-31")
    assert fixed.exit_code == 0, fixed.output
    assert "(replaced allocations.csv)" in fixed.output
    assert _allocations(test_data_dir) == ["TGT,,stock_us,90%", "TGT,,bond,10%", "TGT,2040-01-31,cash,100%"]


def test_edit_weights_give_a_symbol_without_any_a_set_for_every_date(test_data_dir: Path) -> None:
    result = _sim(test_data_dir, "edit", "ABCDX", "--weight", "other=100%")
    assert result.exit_code == 0, result.output
    assert "ABCDX: other 100% for every date (added to allocations.csv)" in result.output
    assert _allocations(test_data_dir) == ["ABCDX,,other,100%"]


@pytest.mark.parametrize(("args", "message"), [
    (["--weight", "stock_us=60%"], "add up to 60%, not 100%"),
    (["--as-of", "2026-01"], "give --weight too"),
    (["--weight", "stocks=100%"], "unknown asset class 'stocks'"),
])
def test_edit_refuses_weights_that_would_not_load(test_data_dir: Path, args: list[str], message: str) -> None:
    before = (test_data_dir / "allocations.csv").read_text(encoding="utf-8")
    result = _sim(test_data_dir, "edit", "TGT", *args)
    assert result.exit_code != 0
    assert message in result.output
    assert (test_data_dir / "allocations.csv").read_text(encoding="utf-8") == before


def test_guided_edit_takes_new_weights_for_the_latest_set(test_data_dir: Path) -> None:
    (test_data_dir / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nTGT,2030-01,stock_us,60%\nTGT,2030-01,bond,40%\n", encoding="utf-8")
    answers = "\nn\nn\nstock_us=50%\nstock_us=50% bond=50%\n\n"
    result = _sim(test_data_dir, "edit", "TGT", input=answers)
    assert result.exit_code == 0, result.output
    assert "weights stock_us 60%, bond 40% (as of 2030-01)" in result.output
    assert "these add up to 50%, not 100%" in result.output  # asked again
    assert "blank: the latest set, as of 2030-01" in result.output
    assert _allocations(test_data_dir) == ["TGT,2030-01,stock_us,50%", "TGT,2030-01,bond,50%"]


_BROKERAGE_LOT = {"lot": "fund", "symbol": "XOLD", "quantity": "10", "opening_balance": "100.00"}


def test_delete_refuses_while_a_lot_holds_it_and_lists_them(
    test_data_dir: Path, mistaken_symbol: str, set_brokerage_lots,
) -> None:
    set_brokerage_lots([_BROKERAGE_LOT])
    before = (test_data_dir / "allocations.csv").read_text(encoding="utf-8")
    result = _sim(test_data_dir, "delete", mistaken_symbol, "--yes", "--prices")
    assert result.exit_code != 0
    assert "XOLD is held by 1 lot(s)" in result.output
    assert "retire_alice: Asset_Brokerage_Joint (fund)" in result.output
    assert (test_data_dir / "allocations.csv").read_text(encoding="utf-8") == before
    assert (test_data_dir / "prices" / "security_price__XOLD.csv").exists()


def test_delete_refuses_a_lot_key_while_the_lot_exists(test_data_dir: Path, set_brokerage_lots) -> None:
    set_brokerage_lots([{"lot": "stable", "opening_balance": "100.00"}])
    (test_data_dir / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nAsset_Brokerage_Joint:stable,,bond,100%\n", encoding="utf-8")
    result = _sim(test_data_dir, "delete", "Asset_Brokerage_Joint:stable", "--yes")
    assert result.exit_code != 0
    assert "retire_alice: Asset_Brokerage_Joint (stable)" in result.output
    assert "Asset_Brokerage_Joint:stable" in (test_data_dir / "allocations.csv").read_text(encoding="utf-8")


def test_delete_removes_its_rows_and_asks_about_its_prices(
    test_data_dir: Path, mistaken_symbol: str, load_test_copy,
) -> None:
    research = test_data_dir / "research" / "XOLD"
    research.mkdir(parents=True)
    result = _sim(test_data_dir, "delete", "xold", input="y\ny\n")  # the prices, then the whole
    assert result.exit_code == 0, result.output
    assert "prices/security_price__XOLD.csv" in result.output  # named in the question
    assert "delete its securities.csv row and 2 set(s) of weights in allocations.csv and 2 price file(s)?" \
        in result.output
    assert (test_data_dir / "securities.csv").read_text(encoding="utf-8").splitlines() == (
        ["symbol,name", "VTI,Total market"])
    assert _allocations(test_data_dir) == ["VTI,,stock_us,100%"]
    assert "removed 2 set(s) of weights" in result.output
    assert not (test_data_dir / "prices" / "security_price__XOLD.csv").exists()
    assert not (test_data_dir / "scenarios" / "retire_alice" / "prices" / "security_price__XOLD.csv").exists()
    assert not list(test_data_dir.rglob(".*.deleting"))
    assert "left in place: research/XOLD" in result.output
    assert research.is_dir()
    load_test_copy()  # what it left loads


def test_delete_yes_asks_nothing_and_keeps_the_prices(test_data_dir: Path, mistaken_symbol: str) -> None:
    result = _sim(test_data_dir, "delete", mistaken_symbol, "--yes")  # no input: a question would abort
    assert result.exit_code == 0, result.output
    assert "kept prices/security_price__XOLD.csv" in result.output
    assert (test_data_dir / "prices" / "security_price__XOLD.csv").exists()
    assert symbols.security_name(test_data_dir, "XOLD") is None


def test_delete_of_price_files_only_that_keeps_them_deletes_nothing(test_data_dir: Path) -> None:
    (test_data_dir / "prices" / "security_price__XOLD.csv").write_text("effective_date,price\n2026-01-02,10.00\n",
                                                                       encoding="utf-8")
    result = _sim(test_data_dir, "delete", "XOLD", "--keep-prices")
    assert result.exit_code != 0
    assert "nothing to delete" in result.output
    assert "from securities.csv" not in result.output  # never asked about rows it doesn't have


def test_delete_puts_the_price_files_back_when_a_csv_cannot_be_written(
    test_data_dir: Path, mistaken_symbol: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_replace = symbols.os.replace

    def replace(src, dst):
        if Path(dst).name == "allocations.csv":
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(symbols.os, "replace", replace)
    result = _sim(test_data_dir, "delete", mistaken_symbol, "--yes", "--prices")
    assert result.exit_code != 0 and "disk full" in result.output
    assert (test_data_dir / "prices" / "security_price__XOLD.csv").exists()
    assert (test_data_dir / "scenarios" / "retire_alice" / "prices" / "security_price__XOLD.csv").exists()
    assert symbols.security_name(test_data_dir, "XOLD") == "A mistake"


def test_delete_refuses_a_symbol_nothing_names(test_data_dir: Path) -> None:
    result = _sim(test_data_dir, "delete", "NOPE", "--yes")
    assert result.exit_code != 0
    assert "NOPE is not in securities.csv" in result.output


def test_delete_without_confirmation_changes_nothing(test_data_dir: Path, mistaken_symbol: str) -> None:
    result = _sim(test_data_dir, "delete", mistaken_symbol, "--keep-prices", input="n\n")
    assert result.exit_code != 0
    assert symbols.security_name(test_data_dir, "XOLD") == "A mistake"


def test_edit_writes_neither_file_when_the_weights_would_not_load(test_data_dir: Path) -> None:
    (test_data_dir / "securities.csv").write_text("symbol,name\nTGT,Old name\n", encoding="utf-8")
    result = _sim(test_data_dir, "edit", "TGT", "--name", "New name", "--weight", "stock_us=60%")
    assert result.exit_code != 0 and "add up to 60%" in result.output
    assert symbols.security_name(test_data_dir, "TGT") == "Old name"


def test_guided_edit_asks_again_for_a_month_that_does_not_parse(test_data_dir: Path) -> None:
    answers = "\nn\nn\nbond=100%\n2040\n2040-01\n"
    result = _sim(test_data_dir, "edit", "TGT", input=answers)
    assert result.exit_code == 0, result.output
    assert "'2040' is not a YYYY-MM month" in result.output
    assert _allocations(test_data_dir) == ["TGT,2040-01,bond,100%"]


def test_allocation_sets_lists_every_set_latest_first(test_data_dir: Path) -> None:
    (test_data_dir / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nQQQ,2025-06,stock_us,100%\nQQQ,2026-10,stock_us,95%\n"
        "QQQ,2026-10,cash,5%\nABCDX,,bond,100%\n", encoding="utf-8")
    assert symbols.allocation_sets(test_data_dir, "QQQ") == [
        ("2026-10", [("stock_us", "95%"), ("cash", "5%")]), ("2025-06", [("stock_us", "100%")])]
    assert symbols.allocation_sets(test_data_dir, "NOPE") == []


def test_latest_report_takes_the_newest_bundle_with_a_page(qqq_research: Path) -> None:
    from zabob.retirement.sim import research

    data = qqq_research.parents[3]
    assert research.latest_report(data, "QQQ") == qqq_research
    # A newer bundle with no page (a run that failed) is passed over.
    (data / "research" / "QQQ" / "2026-11-03").mkdir()
    assert research.latest_report(data, "QQQ") == qqq_research
    assert research.latest_report(data, "ABCDX") is None


def test_show_gives_name_allocations_holders_prices_and_research(
    qqq_research: Path, priced_lots: None,
) -> None:
    data = qqq_research.parents[3]
    (data / "allocations.csv").write_text(
        "symbol,as_of,asset_class,weight\nQQQ,2025-06,stock_us,100%\nQQQ,2026-10,stock_us,95%\n"
        "QQQ,2026-10,cash,5%\n", encoding="utf-8")
    result = _sim(data, "show", "qqq")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "QQQ: Nasdaq 100" in out
    assert out.index("stock_us 95%, cash 5%") < out.index("stock_us 100%")  # latest first
    assert "held by: no lot" in out
    assert "prices: 3, 2025-12-31 to 2026-10-13; latest 609.00, +5.0% since month-end" in out
    assert f"research: {qqq_research}" in out
    assert "start after" not in out  # 2025-12-31 is before retire_alice's 2026-05 start
    held = _sim(data, "show", "AAA")
    assert held.exit_code == 0, held.output
    assert "retire_alice: Asset_Roth_Alice (ok)" in held.output
    assert "allocation: none" in held.output and "research: none; `sim symbol research AAA`" in held.output


@pytest.fixture
def late_prices(test_data_dir: Path) -> Path:
    """LATE's shared prices start in 2026-08, after retire_alice's 2026-05 start."""
    (test_data_dir / "prices").mkdir(exist_ok=True)
    (test_data_dir / "prices" / "security_price__LATE.csv").write_text(
        "effective_date,price\n2026-08-31,10.00\n", encoding="utf-8")
    return test_data_dir


def test_show_says_how_to_fill_in_prices_a_held_lot_needs(late_prices: Path, add_account_value) -> None:
    nobody_holds = _sim(late_prices, "show", "LATE")
    assert nobody_holds.exit_code == 0, nobody_holds.output
    assert "start after" not in nobody_holds.output  # nothing in retire_alice needs those months
    add_account_value("Asset_Roth_Alice", lot="late", symbol="LATE", quantity="10", opening_balance="100.00")
    held = _sim(late_prices, "show", "LATE")
    assert held.exit_code == 0, held.output
    assert "the prices start after retire_alice's start (2026-05-01)" in held.output
    assert "`sim prices fetch LATE --since 2025-12-01`" in held.output


def test_show_gives_no_fetch_hint_where_a_scenario_has_its_own_prices(
    late_prices: Path, add_account_value, retire_alice_csv,
) -> None:
    add_account_value("Asset_Roth_Alice", lot="late", symbol="LATE", quantity="10", opening_balance="100.00")
    own = retire_alice_csv("prices")
    own.mkdir(exist_ok=True)
    (own / "security_price__LATE.csv").write_text("effective_date,price\n2026-05-29,9.00\n", encoding="utf-8")
    result = _sim(late_prices, "show", "LATE")
    assert result.exit_code == 0, result.output
    assert "start after" not in result.output and "own price file in retire_alice" in result.output


def test_show_gives_a_no_fetch_symbol_no_fetch_advice(late_prices: Path, add_account_value) -> None:
    (late_prices / "securities.csv").write_text(
        "symbol,name,no_fetch\nLATE,Late Fund,1\nPRIV,A private fund,1\n", encoding="utf-8")
    add_account_value("Asset_Roth_Alice", lot="late", symbol="LATE", quantity="10", opening_balance="100.00")
    late = _sim(late_prices, "show", "LATE")
    assert late.exit_code == 0, late.output
    assert "(never fetched)" in late.output and "start after" not in late.output
    private = _sim(late_prices, "show", "PRIV")
    assert private.exit_code == 0, private.output
    assert "prices: none (marked no_fetch" in private.output and "sim prices fetch" not in private.output


@pytest.mark.parametrize("args, message", [
    (["--json", "--graph"], "--json prints the data alone"),
    (["--csv", "--graph-file", "x.png"], "--csv prints the data alone"),
    (["--since", "2026-01-01"], "--since limits the chart; add --graph or --graph-file"),
    (["--zero"], "--zero sets the chart's axis; add --graph or --graph-file"),
])
def test_show_refuses_options_that_would_be_ignored(qqq_prices: Path, args: list[str], message: str) -> None:
    result = _sim(qqq_prices, "show", "QQQ", *args)
    assert result.exit_code == 2 and message in result.output


def test_show_refuses_an_unknown_symbol(test_data_dir: Path) -> None:
    result = _sim(test_data_dir, "show", "NOPE")
    assert result.exit_code == 1 and "`sim symbol add NOPE` adds it" in result.output


def test_show_json_has_the_symbol_its_allocations_and_holders(qqq_research: Path) -> None:
    import json

    data = qqq_research.parents[3]
    result = _sim(data, "show", "QQQ", "--json")
    assert result.exit_code == 0, result.output
    tables = json.loads(result.output[result.output.index("{"):])["tables"]
    row = tables["symbol"]["rows"][0]
    assert (row["name"], row["prices"], row["report"]) == ("Nasdaq 100", 3, str(qqq_research))
    assert tables["allocations"]["rows"] == [] and tables["held_by"]["rows"] == []


def test_show_graph_file_draws_the_prices_since(qqq_prices: Path, tmp_path: Path) -> None:
    chart = tmp_path / "qqq.png"
    result = _sim(qqq_prices, "show", "QQQ", "--since", "2026-09-01", "--graph-file", str(chart), "--zero")
    assert result.exit_code == 0, result.output
    assert chart.read_bytes().startswith(b"\x89PNG")
    assert "prices: 3" not in result.output  # the chart alone, without --table
    both = _sim(qqq_prices, "show", "QQQ", "--graph-file", str(chart), "--table")
    assert both.exit_code == 0 and "prices: 3" in both.output
    none = _sim(qqq_prices, "show", "ABCDX", "--graph-file", str(chart))
    assert none.exit_code == 1 and "no prices for ABCDX" in none.output
