"""The prefix merge driver for run databases (#869): a side whose history is
the start of the other's merges to the longer one; anything else conflicts."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Callable, Generator
from contextlib import closing
from pathlib import Path

import pytest

from zabob.retirement.sim import run_merge
from zabob.retirement.sim.engine import run_scenario
from zabob.retirement.sim.loader import LoadResult
from zabob.retirement.sim.run_merge import Growing, MergeConflict, MergeSpec, Static, newer_side
from zabob.retirement.sim.schema import apply_run_schema

DDL = """
CREATE TABLE step (id INTEGER PRIMARY KEY, month TEXT NOT NULL);
CREATE TABLE balance (step_id INTEGER NOT NULL, lot TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE summary (year INTEGER NOT NULL, bucket TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE info (name TEXT NOT NULL, finished_at TEXT);
"""
SPEC = MergeSpec(clock="step", tables={
    "step": Growing(order=("id",)),
    "balance": Growing(order=("step_id", "lot")),
    "summary": Growing(order=("year", "bucket"), revisable=("year",), forecast="bucket = 'outlook'"),
    "info": Static(ignore=frozenset({"finished_at"})),
})


def _history(con: sqlite3.Connection, months: int, finished: str = "t1") -> sqlite3.Connection:
    """``months`` months of a toy run: a step and two lots' balances each, a
    summary per year begun (the last one partial), and a horizon-dependent
    'outlook' row that changes with the length."""
    con.executescript(DDL)
    for i in range(1, months + 1):
        con.execute("INSERT INTO step VALUES (?, ?)", (i, f"2030-{i:02}"))
        con.executemany("INSERT INTO balance VALUES (?, ?, ?)", [(i, "a", 100 * i), (i, "b", 7 * i)])
    for year in range(1, (months + 5) // 6 + 1):
        done = min(months - 6 * (year - 1), 6)
        con.executemany("INSERT INTO summary VALUES (?, ?, ?)",
                        [(year, "tax", 10 * done), (year, "outlook", months)])
    con.execute("INSERT INTO info VALUES ('alice', ?)", (finished,))
    return con


@pytest.fixture
def toy() -> Generator[Callable[..., sqlite3.Connection]]:
    """``toy(months)``: an in-memory toy run database (closed afterwards)."""
    made: list[sqlite3.Connection] = []

    def _make(months: int, finished: str = "t1") -> sqlite3.Connection:
        made.append(_history(sqlite3.connect(":memory:"), months, finished))
        return made[-1]
    yield _make
    for con in made:
        con.close()


@pytest.fixture
def toy_files(tmp_path: Path) -> Callable[[int, int], tuple[Path, Path]]:
    """``toy_files(ours, theirs)``: two toy run files of those lengths."""
    def _make(ours: int, theirs: int) -> tuple[Path, Path]:
        paths = (tmp_path / "ours.sqlite3", tmp_path / "theirs.sqlite3")
        for path, months in zip(paths, (ours, theirs), strict=True):
            path.unlink(missing_ok=True)
            con = _history(sqlite3.connect(path), months)
            con.commit()
            con.close()
        return paths
    return _make


@pytest.mark.parametrize(("ours", "theirs", "side"), [(4, 9, "theirs"), (9, 4, "ours"), (5, 5, "ours")])
def test_the_longer_history_wins(toy, ours, theirs, side):
    assert newer_side(toy(ours), toy(theirs), SPEC) == side


def test_an_ignored_column_may_differ(toy):
    assert newer_side(toy(3, finished="t1"), toy(8, finished="t2"), SPEC) == "theirs"


def test_a_changed_past_conflicts(toy):
    short, long = toy(3), toy(8)
    long.execute("UPDATE balance SET amount = amount + 1 WHERE step_id = 2 AND lot = 'b'")
    with pytest.raises(MergeConflict, match="table balance"):
        newer_side(short, long, SPEC)


def test_an_extra_row_in_the_shorter_past_conflicts(toy):
    short, long = toy(3), toy(8)
    short.execute("INSERT INTO balance VALUES (2, 'c', 1)")
    with pytest.raises(MergeConflict, match="table balance"):
        newer_side(short, long, SPEC)


def test_a_static_table_must_match(toy):
    short, long = toy(3), toy(8)
    long.execute("UPDATE info SET name = 'bill'")
    with pytest.raises(MergeConflict, match="table info differs"):
        newer_side(short, long, SPEC)


def test_the_open_period_may_be_revised(toy):
    """Month 8 ends year 2 partway; the longer run finished it."""
    short, long = toy(8), toy(12)
    assert short.execute("SELECT amount FROM summary WHERE year = 2 AND bucket = 'tax'").fetchone() != \
        long.execute("SELECT amount FROM summary WHERE year = 2 AND bucket = 'tax'").fetchone()
    assert newer_side(short, long, SPEC) == "theirs"


def test_a_settled_period_may_not_be_revised(toy):
    short, long = toy(8), toy(12)
    long.execute("UPDATE summary SET amount = 0 WHERE year = 1 AND bucket = 'tax'")
    with pytest.raises(MergeConflict, match="table summary"):
        newer_side(short, long, SPEC)


def test_the_open_period_must_go_on(toy):
    """The longer side has to have the shorter's open period at all."""
    short, long = toy(8), toy(12)
    long.execute("DELETE FROM summary WHERE year = 2")
    with pytest.raises(MergeConflict, match="table summary"):
        newer_side(short, long, SPEC)


def test_an_unclassified_table_conflicts(toy):
    short, long = toy(3), toy(8)
    for con in (short, long):
        con.execute("CREATE TABLE extra (x)")
    with pytest.raises(MergeConflict, match="table extra has no merge rule"):
        newer_side(short, long, SPEC)


def test_a_table_on_one_side_conflicts(toy):
    short, long = toy(3), toy(8)
    long.execute("CREATE TABLE extra (x)")
    with pytest.raises(MergeConflict, match="table extra is on only one side"):
        newer_side(short, long, SPEC)


def test_different_columns_conflict(toy):
    short, long = toy(3), toy(8)
    long.execute("ALTER TABLE balance ADD COLUMN basis INTEGER")
    with pytest.raises(MergeConflict, match="table balance has different columns"):
        newer_side(short, long, SPEC)


def test_every_run_table_has_a_rule():
    """A schema change must say how its tables merge."""
    con = sqlite3.connect(":memory:")
    apply_run_schema(con)
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    con.close()
    assert set(run_merge.RUN_SPEC.tables) == tables


def test_merge_keeps_the_longer_file(toy_files):
    ours, theirs = toy_files(3, 8)
    assert run_merge.main(["base", str(ours), str(theirs), "run.sqlite3"], SPEC) == 0
    with closing(sqlite3.connect(ours)) as con:
        assert con.execute("SELECT count(*) FROM step").fetchone() == (8,)


def test_merge_leaves_ours_when_it_is_longer(toy_files):
    ours, theirs = toy_files(8, 3)
    before = ours.read_bytes()
    assert run_merge.merge_runs(ours, theirs, SPEC) == "ours"
    assert ours.read_bytes() == before


def test_a_conflict_exits_1_and_leaves_ours(toy_files, capsys):
    ours, theirs = toy_files(3, 8)
    with closing(sqlite3.connect(theirs)) as con, con:
        con.execute("UPDATE step SET month = 'x' WHERE id = 1")
    before = ours.read_bytes()
    assert run_merge.main(["base", str(ours), str(theirs), "runs/alice.sqlite3"], SPEC) == 1
    assert ours.read_bytes() == before
    assert "runs/alice.sqlite3: can't merge: table step" in capsys.readouterr().err


def test_a_file_not_a_database_conflicts(toy_files, capsys):
    ours, theirs = toy_files(3, 8)
    theirs.write_text("not a database", encoding="utf-8")
    assert run_merge.main(["base", str(ours), str(theirs)], SPEC) == 1
    assert "can't merge: theirs.sqlite3 isn't a SQLite database" in capsys.readouterr().err


def test_sim_runs_it_before_the_cli_loads():
    """git runs a merge driver once per file, so it skips the CLI's load."""
    code = ("import sys; sys.argv = ['sim', '_merge-run']; "
            "from zabob.retirement.sim import launcher\n"
            "try:\n    launcher.main()\nexcept SystemExit as e:\n    status = e.code\n"
            "print('\\n', status, 'zabob.retirement.sim.cli' in sys.modules, 'pandas' in sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.split()[-3:] == ["2", "False", "False"]
    assert "usage: sim _merge-run" in done.stderr


def test_usage(capsys):
    assert run_merge.main(["only", "two"]) == 2
    assert "usage" in capsys.readouterr().err


@pytest.fixture
def horizon_runs(add_tax: Callable[..., Path], retire_alice_csv: Callable[[str], Path],
                 load_test_copy: Callable[[], LoadResult], runs_dir: Path) -> tuple[Path, Path]:
    """The taxed retire_alice copy run twice, to mid-2033 and to late 2037,
    as two rolls of one history would be. (Taxed, it runs short of cash in
    2039, which a test makes an error.)"""
    add_tax()
    scenario_csv = retire_alice_csv("scenario.csv")
    full = scenario_csv.read_text(encoding="utf-8")
    runs = []
    for end, name in (("2033-06-30", "short"), ("2037-09-30", "long")):
        scenario_csv.write_text(full.replace("2040-12-31", end), encoding="utf-8")
        intent = load_test_copy().intent_path
        runs.append(run_scenario(intent, runs_dir / f"{name}.sqlite3", run_by="TEST",
                                 allow_dirty_data=True, allow_dirty_code=True))
    return runs[0], runs[1]


def test_a_real_run_merges_with_its_longer_self(horizon_runs):
    """The engine's own runs: only the end date, the open tax year and the
    drawdown's forecast rows differ, and RUN_SPEC allows exactly those."""
    short, long = horizon_runs
    with closing(sqlite3.connect(short)) as a, closing(sqlite3.connect(long)) as b:
        # Loads a second apart stamp different times; make them differ always.
        for table, column in (("calendar", "created_at"), ("scenario", "created_at"),
                              ("intent_manifest", "loaded_at"), ("simulation_run", "started_at")):
            a.execute(f"UPDATE {table} SET {column} = '2000-01-01T00:00:00'")
        assert newer_side(a, b, run_merge.RUN_SPEC) == "theirs"
        assert newer_side(b, a, run_merge.RUN_SPEC) == "ours"
        assert a.execute("SELECT count(*) FROM tax_year_summary").fetchone()[0] > 0
