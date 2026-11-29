"""A git merge driver for run databases that only grow (#869, #857).

#857's "run so far" database is state committed to the data repo: each roll
appends the month that happened and what was predicted for it. Two clones
that both rolled hold the same history, one perhaps further along, so a
merge has one honest answer when one side's history is a prefix of the
other's: the longer side. Anything else is a conflict, which this refuses
rather than guess at.

Every table is declared in a ``MergeSpec``:

- ``Static``: both sides' rows must match, apart from the named columns
  (timestamps, an end date, provenance that differs from clone to clone).
- ``Growing``: rows taken in the declared order, the shorter side's must be
  the longer side's first rows. ``revisable`` names columns that mark a
  period still open on the shorter side (a partial year's tax summary): its
  rows for the last such value may differ, since the longer side finished it.
  ``forecast`` is an SQL condition for rows that aren't history at all but
  depend on the run's horizon (the after-tax drawdown's figures): they
  aren't compared, and the longer side's are kept.

Which side is longer comes from one ``Growing`` table, the spec's ``clock``
(``simulation_step``, a row per month); every other table must then agree.
A table the spec doesn't name, or a table whose columns differ between the
sides, is a conflict too, so a schema change has to classify its tables.

``RUN_SPEC`` configures it for today's run files as a stand-in until the
run-so-far database's own schema is designed (#857, step 8). Only the
standard library is used, so ``sim``'s launcher can run it before the CLI
loads, as git runs a merge driver once per conflicting file::

    git config merge.zabob-run.name "run databases that only grow"
    git config merge.zabob-run.driver "sim _merge-run %O %A %B %P"
    # .gitattributes: *.sqlite3 merge=zabob-run

It isn't configured in any data repo yet.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Growing", "MergeConflict", "MergeSpec", "RUN_SPEC", "Static", "main", "merge_runs", "newer_side"]

USAGE = "usage: sim _merge-run BASE OURS THEIRS [PATH]"
_SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class Static:
    """Rows that must match on both sides, apart from ``ignore``'s columns."""

    ignore: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Growing:
    """Rows that only grow: in ``order``, one side's are a prefix of the other's.

    ``revisable`` columns mark a period the shorter side hasn't finished: its
    rows sharing the last value of them may differ from the longer side's.
    Rows matching the SQL condition ``forecast`` aren't compared."""

    order: tuple[str, ...]
    ignore: frozenset[str] = frozenset()
    revisable: tuple[str, ...] = ()
    forecast: str = ""


@dataclass(frozen=True)
class MergeSpec:
    clock: str
    tables: Mapping[str, Static | Growing]


class MergeConflict(Exception):
    """The two sides aren't one history, one side further along."""


def _tables(con: sqlite3.Connection) -> dict[str, list[str]]:
    """Each table's columns, in order; sqlite's own tables left out."""
    names = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {name: [r[1] for r in con.execute(f'PRAGMA table_info("{name}")')] for name in names}


def _rows(con: sqlite3.Connection, table: str, columns: Sequence[str], order: Sequence[str],
          forecast: str = "") -> list[tuple]:
    cols = ", ".join(f'"{c}"' for c in columns)
    # The listed columns break ties too, so an order that isn't unique still
    # compares the same rows in the same order on both sides.
    keys = ", ".join(f'"{c}"' for c in (*order, *columns))
    where = f" WHERE NOT ({forecast})" if forecast else ""
    return con.execute(f'SELECT {cols} FROM "{table}"{where} ORDER BY {keys}').fetchall()


def _kept(columns: Sequence[str], rule: Static | Growing) -> list[str]:
    return [c for c in columns if c not in rule.ignore]


def _is_prefix(short: list[tuple], long: list[tuple], columns: Sequence[str], rule: Growing) -> bool:
    if len(short) > len(long):
        return False
    if not rule.revisable or not short:
        return short == long[:len(short)]
    where = [columns.index(c) for c in rule.revisable]
    last = tuple(short[-1][i] for i in where)
    settled = [r for r in short if tuple(r[i] for i in where) != last]
    return (settled == long[:len(settled)]
            and any(tuple(r[i] for i in where) == last for r in long[len(settled):]))


def newer_side(ours: sqlite3.Connection, theirs: sqlite3.Connection, spec: MergeSpec) -> str:
    """``"ours"`` or ``"theirs"``: the side whose history the other's is a
    prefix of (``"ours"`` when they are the same). Raises ``MergeConflict``
    naming the first table that says otherwise."""
    our_tables, their_tables = _tables(ours), _tables(theirs)
    for name in sorted(set(our_tables) ^ set(their_tables)):
        raise MergeConflict(f"table {name} is on only one side")
    for name, columns in our_tables.items():
        if name not in spec.tables:
            raise MergeConflict(f"table {name} has no merge rule")
        if their_tables[name] != columns:
            raise MergeConflict(f"table {name} has different columns on each side")
    clock = spec.tables[spec.clock]
    if not isinstance(clock, Growing):
        raise TypeError(f"the clock table {spec.clock} must be Growing")
    clock_cols = _kept(our_tables[spec.clock], clock)
    our_clock = _rows(ours, spec.clock, clock_cols, clock.order)
    their_clock = _rows(theirs, spec.clock, clock_cols, clock.order)
    side = "theirs" if len(their_clock) > len(our_clock) else "ours"
    short, long = (ours, theirs) if side == "theirs" else (theirs, ours)
    for name in sorted(our_tables):
        rule = spec.tables[name]
        columns = _kept(our_tables[name], rule)
        order, forecast = (rule.order, rule.forecast) if isinstance(rule, Growing) else (columns, "")
        a, b = _rows(short, name, columns, order, forecast), _rows(long, name, columns, order, forecast)
        if isinstance(rule, Static):
            if a != b:
                raise MergeConflict(f"table {name} differs between the sides")
        elif not _is_prefix(a, b, columns, rule):
            longer = "ours" if side == "ours" else "theirs"
            raise MergeConflict(f"table {name}: the shorter history isn't the start of {longer}")
    return side


def merge_runs(ours: Path, theirs: Path, spec: MergeSpec) -> str:
    """Merge ``theirs`` into ``ours`` in place, as git expects of a driver:
    ``ours`` ends up as the longer history. Returns the side kept."""
    for path in (ours, theirs):
        with path.open("rb") as f:
            if f.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
                raise MergeConflict(f"{path.name} isn't a SQLite database")
    with (closing(sqlite3.connect(f"file:{ours}?mode=ro", uri=True)) as a,
          closing(sqlite3.connect(f"file:{theirs}?mode=ro", uri=True)) as b):
        side = newer_side(a, b, spec)
    if side == "theirs":
        shutil.copyfile(theirs, ours)
    return side


def _step(*extra: str, revisable: tuple[str, ...] = ()) -> Growing:
    """A table of month-by-month rows: in step order, then its own key."""
    return Growing(order=("step_id", *extra), revisable=revisable)


# Provenance that differs from clone to clone, or roll to roll, without the
# history differing: who ran it, where, when, and from which commits.
_PROVENANCE = frozenset({
    "started_at", "finished_at", "status", "failure_reason", "code_version", "code_dirty",
    "code_repo_path", "data_version", "data_dirty", "scenario_tree_id", "data_repo_path",
    "data_repo_name", "allow_dirty_data", "allow_dirty_code", "run_by", "host", "python_version",
    "loaded_at", "loaded_by",
})

# Today's run files, as a stand-in (#869). The tables snapshotted from intent
# must match: a run-so-far database spanning rolls will need them keyed by
# name, since load assigns their integer ids (#857, step 8).
RUN_SPEC = MergeSpec(clock="simulation_step", tables={
    **{name: Static() for name in (
        "person", "security", "security_allocation", "account", "chain", "chain_steps",
        "account_lot", "calendar_event", "scheduled_transaction", "tax_jurisdiction",
        "residence", "aux_table", "person_lifespan", "year_to_date", "tag", "account_tag",
        "scheduled_transaction_tag", "calendar_event_tag", "strategy_source", "tax_source",
        "strategy", "strategy_trigger", "strategy_vary", "strategy_disabled", "allocation_target",
        "ensemble_draw", "ensemble_tail_scale", "ensemble_path_shock",
        "load_warning")},
    # Stamped when loaded, so two loads of the same data differ.
    "calendar": Static(ignore=frozenset({"created_at"})),
    "ensemble_manifest": Static(ignore=frozenset({"generated_at"})),
    "scenario": Static(ignore=frozenset({"end", "created_at"})),
    "intent_manifest": Static(ignore=_PROVENANCE),
    # run_args_json holds the negative-balance warnings, which grow with the
    # run; until they have a table of their own they aren't compared.
    "simulation_run": Static(ignore=_PROVENANCE | {"run_args_json"}),
    "simulation_step": Growing(order=("step_index",)),
    "lot_state": _step("lot_id"),
    "transfer_event": _step("id"),
    "strategy_decision": _step("id"),
    "breach_event": _step("id"),
    "spending_baseline": _step("id"),
    "capital_loss": _step("id"),
    "hsa_gain": _step("id"),
    "basis_step_up": _step("id"),
    "inheritance": _step("id"),
    "mortgage_balance": _step("id"),
    "applied_calendar_event": _step("calendar_event_id"),
    "inflation_index_state": _step("series"),
    # The engine sums the final year at the end, partial or not, so the
    # shorter run's last year is revised by the longer one. The after-tax
    # drawdown's rows (ADR-011) price every year against the whole horizon,
    # so a longer run changes them all: they are forecast, not history.
    "tax_year_summary": Growing(order=("year", "bucket"), ignore=frozenset({"computed_at"}),
                                revisable=("year",), forecast="bucket LIKE '%\\_drawdown\\_%' ESCAPE '\\'"),
})


def main(argv: Sequence[str] | None = None, spec: MergeSpec = RUN_SPEC) -> int:
    """``sim _merge-run BASE OURS THEIRS [PATH]``, as git's ``%O %A %B %P``.
    The base isn't read: a prefix needs no common ancestor to be checked."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (3, 4):
        print(USAGE, file=sys.stderr)
        return 2
    _, ours, theirs, *where = args
    try:
        merge_runs(Path(ours), Path(theirs), spec)
    except (MergeConflict, sqlite3.DatabaseError, OSError) as exc:
        print(f"{where[0] if where else ours}: can't merge: {exc}", file=sys.stderr)
        return 1
    return 0
