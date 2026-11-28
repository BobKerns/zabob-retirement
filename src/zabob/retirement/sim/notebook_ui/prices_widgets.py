"""symbols.ipynb's widgets (#436, #839): the price check, the symbol table,
and one symbol's price history with its latest research report and a price
fetch, from the readers ``sim prices check``, ``sim symbol list``, ``sim
prices show SYMBOL`` and ``sim symbol show SYMBOL`` use, and the fetch ``sim
prices fetch`` runs. They read the scenario and the data repo's shared
``prices/`` and ``research/`` files, so they need no run.
"""

from __future__ import annotations

import html
import os
import webbrowser
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import pandas as pd
from IPython.display import HTML, display
from ipywidgets import widgets

from zabob.retirement.frames import named_rows
from zabob.retirement.sim import prices, registries, research, symbols
from zabob.retirement.sim.connection import ScenarioConnection
from zabob.retirement.sim.price_charts import price_history_figure
from zabob.retirement.sim.notebook_ui.styled import StyledMarkdown, show_figure

__all__ = [
    "fetch_widget", "price_check_view", "price_check_widget",
    "price_history_figure", "price_history_widget", "report_frame", "research_widget",
    "served_url", "symbol_table_view", "symbol_table_widget",
]


def _percent(value: float) -> str:
    return "" if pd.isna(value) else f"{value * 100:+.1f}%"


def _shares(value: float) -> str:
    return "-" if pd.isna(value) else (f"{value:,.6f}".rstrip("0").rstrip(".") or "0")


_CHECK_FORMATS: dict[str, str | Callable[..., Any] | None] = {
    "quantity": _shares,
    "balance": "${:,.2f}",
    "price": "${:,.4f}",
    "value": "${:,.2f}",
    "difference": _percent,
    "latest_price": "${:,.4f}",
    "latest_value": "${:,.2f}",
}


def price_check_view(
    source: ScenarioConnection, tolerance: float = 0.01,
) -> tuple[str, pd.DataFrame]:
    """Heading and table of ``prices.check_prices``: the flagged lots first
    (``stale``, then ``no price``), then the rest, each group in file order.
    ``tolerance`` is a fraction, as ``check_prices`` takes it."""
    frame = prices.check_prices(source, tolerance)
    if frame.empty:
        return f"_no lot with a symbol and a quantity in {source.name}_", frame
    order = frame["flag"].map({"stale": 0, "no price": 1}).fillna(2)
    frame = frame.assign(flag=frame["flag"].fillna(""), _order=order)
    frame = frame.sort_values("_order", kind="stable").drop(columns="_order")
    flagged = int((frame["flag"] != "").sum())
    heading = (f"**{flagged} of {len(frame)} lot(s) flagged** in {source.name}: stated balance "
               f"against quantity × price (tolerance {tolerance * 100:g}%)")
    if not flagged:
        heading = (f"**Every lot agrees with its price** in {source.name} "
                   f"(tolerance {tolerance * 100:g}%)")
    return heading, frame.set_index(["account", "lot"])


def _highlight_flagged(row: pd.Series) -> list[str]:
    color = {"stale": "background-color: #fbe3d6", "no price": "background-color: #fdf0c2"}
    return [color.get(row["flag"], "")] * len(row)


def price_check_widget(source: ScenarioConnection, **_) -> widgets.VBox:
    """``sim prices check`` as a table, flagged lots first and shaded, with a
    tolerance (percent) that re-runs the check."""
    tolerance = widgets.BoundedFloatText(
        value=1.0, min=0.0, max=100.0, step=0.5, description="Tolerance %:",
        style={"description_width": "initial"}, layout=widgets.Layout(width="max-content"),
    )
    out = widgets.Output()

    def _redraw(*_):
        heading, frame = price_check_view(source, tolerance.value / 100)
        with out:
            display(StyledMarkdown(heading), clear=True)
            if not frame.empty:
                display(frame.style.apply(_highlight_flagged, axis=1).format(_CHECK_FORMATS, na_rep="-"))

    tolerance.observe(_redraw, names="value")
    _redraw()
    return widgets.VBox([tolerance, out])


def symbol_table_view(source: ScenarioConnection) -> pd.DataFrame:
    """``symbols.symbol_table`` for the data repo, shaped for display: name,
    latest allocation (with a count of earlier sets), stored prices (``-`` for
    CASH and CD, which need none), latest price and date, and the lots holding
    it in every scenario, one per line."""
    frame = symbols.symbol_table(source.data_dir)
    rows = []
    for r in named_rows(frame, index=False):
        allocation = r.allocation or "none"
        if r.allocation_sets > 1:
            allocation += f" (+{r.allocation_sets - 1} earlier)"
        if r.symbol in registries.SYMBOL_ASSET_CLASS:
            count = "-"
        else:
            count = str(r.prices) if r.prices or r.scenario_prices else "none"
            if r.scenario_prices:
                count += f" (own file in {', '.join(r.scenario_prices)})"
        rows.append({
            "symbol": r.symbol, "name": r.name, "allocation": allocation, "prices": count,
            "latest_price": r.latest_price, "latest_date": r.latest_date,
            "held_by": "\n".join(r.held_by),
        })
    columns = ["symbol", "name", "allocation", "prices", "latest_price", "latest_date", "held_by"]
    return pd.DataFrame(rows, columns=columns).set_index("symbol")


def _red_none(value: object) -> str:
    return "color: #c0392b" if isinstance(value, str) and value.startswith("none") else ""


def symbol_table_widget(source: ScenarioConnection, **_) -> widgets.VBox:
    """``sim symbol list`` as a table. A missing allocation or price is red,
    as in the terminal."""
    frame = symbol_table_view(source)
    out = widgets.Output()
    with out:
        if frame.empty:
            display(StyledMarkdown("_no symbols in securities.csv, allocations.csv, prices/ or any lot_"))
        else:
            styled = frame.style.map(_red_none, subset=["allocation", "prices"]).set_properties(
                subset=["held_by"], **{"white-space": "pre-wrap"})
            display(styled)
    return widgets.VBox([out])


def served_url(path: Path, cwd: Path | None = None) -> str | None:
    """The URL path at which the Jupyter server this kernel runs under
    serves ``path`` (its ``files/`` route), or None when there is no such
    server, or ``path`` is outside its root. The server is the one whose root
    holds the kernel's working folder, the notebook's own; its URL is given
    without scheme and host, so it holds wherever the browser reaches it
    (a hub behind a proxy).

    ``path`` usually arrives resolved (``ScenarioConnection`` resolves the
    data repo), so a data repo the root reaches only through a symlink
    (``data/private`` in a checkout) is found by resolving the root's own
    symlinks, two levels down, and the URL goes through the link."""
    from zabob.retirement.jupyter import server

    cwd = cwd or Path.cwd()
    try:
        running = server.running()
    except Exception:  # noqa: BLE001 - no jupyter_server, an unreadable runtime folder: no link
        return None
    for found in running:
        root = found.root_dir
        if not any(_is_under(c, root) for c in _forms(cwd)):
            continue
        relative = _served_path(path, root)
        if relative is not None:
            return f"{urlsplit(found.url).path.rstrip('/')}/files/{quote(relative)}"
    return None


def _served_path(path: Path, root: Path) -> str | None:
    """``path`` relative to ``root`` as the server names it: directly, or
    through a symlink in ``root`` or one folder below it."""
    for form in _forms(path):
        if _is_under(form, root):
            return form.relative_to(root).as_posix()
    target = path.resolve()
    for link in _links(root):
        try:
            real = link.resolve()
        except OSError:
            continue
        if _is_under(target, real):
            return (link.relative_to(root) / target.relative_to(real)).as_posix()
    return None


def _links(root: Path) -> list[Path]:
    """The symlinks in ``root`` and its folders one level down."""
    found: list[Path] = []
    try:
        top = list(root.iterdir())
    except OSError:
        return found
    for entry in top:
        if entry.is_symlink():
            found.append(entry)
        elif entry.is_dir() and not entry.name.startswith("."):
            try:
                found += [e for e in entry.iterdir() if e.is_symlink()]
            except OSError:
                continue
    return found


def _forms(path: Path) -> list[Path]:
    """``path`` as written (through any symlink, as a server's root may
    reach it) and resolved."""
    return list(dict.fromkeys([Path(os.path.abspath(path)), path.resolve()]))


def _is_under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def research_widget(report: Path | None, symbol: str) -> widgets.VBox:
    """The latest research report for ``symbol``: a link that opens it in a
    new tab where the Jupyter server serves it, else (on this computer,
    not a hub) a button that opens it in the browser; and **Show here**,
    which shows it in the notebook, wherever it runs."""
    if report is None:
        return widgets.VBox([widgets.HTML(
            f"Research: none. <code>sim symbol research {html.escape(symbol)}</code> makes a report.")])
    label = f"{report.parent.name} report"
    url = served_url(report)
    items: list[widgets.Widget] = []
    if url is not None:
        items.append(widgets.HTML(
            f'Research: <a href="{html.escape(url)}" target="_blank" rel="noopener">'
            f"open the {html.escape(label)} in a new tab</a>"))
    else:
        items.append(widgets.HTML(f"Research: <code>{html.escape(str(report))}</code>"))
        if not os.environ.get("ZABOB_HUB_LOGIN"):  # under the hub, the browser is elsewhere
            opener = widgets.Button(description="Open in browser", tooltip=f"Open the {label}")
            opener.on_click(lambda _b: webbrowser.open(report.as_uri()))
            items.append(opener)
    inline = widgets.ToggleButton(description="Show here", value=False)
    shown = widgets.Output()

    def _toggle(change: dict[str, Any]) -> None:
        with shown:
            shown.clear_output()
            if change["new"]:
                display(HTML(report_frame(report)))

    inline.observe(_toggle, names="value")
    items.append(inline)
    return widgets.VBox([widgets.HBox(items), shown])


def report_frame(report: Path) -> str:
    """``report`` in a sandboxed frame: its tabs are CSS, so it needs no
    scripts, and its links open in a new tab."""
    page = report.read_text(encoding="utf-8")
    # In the head, after the doctype: before it, the page would lay out in quirks mode.
    base = '<base target="_blank">'
    page = page.replace("<head>", "<head>" + base, 1) if "<head>" in page else base + page
    # In a div: IPython warns of a bare iframe, wanting its IFrame, which takes a URL.
    return ('<div><iframe sandbox="allow-popups allow-popups-to-escape-sandbox" '
            'style="width: 100%; height: 600px; border: 1px solid #ccc;" '
            f'srcdoc="{html.escape(page, quote=True)}"></iframe></div>')


def fetch_widget(source: ScenarioConnection, symbol: Callable[[], str],
                 fetched: Callable[[], None]) -> widgets.VBox:
    """``sim prices fetch SYMBOL`` for the picked symbol, with its options:
    **Since** (by default, as there, the December before the earliest
    scenario start's year), **Provider**, **Refresh** (overwrite stored
    prices) and **Dry run**. An earlier Since fills in older history;
    nothing already stored changes without Refresh. ``fetched`` runs after
    a fetch that wrote anything."""
    data = source.data_dir
    scenarios_dir = data / "scenarios"
    earliest = prices.prices_in_use(scenarios_dir).earliest_start if scenarios_dir.is_dir() else None
    since = widgets.DatePicker(description="Since:",
                               value=prices.default_since(earliest, datetime.now(UTC).date()))
    provider = widgets.Dropdown(options=sorted(prices.PRICE_PROVIDERS), value="yahoo",
                                description="Provider:", layout=widgets.Layout(width="max-content"))
    refresh = widgets.Checkbox(description="Refresh (overwrite stored prices)", value=False, indent=False)
    dry_run = widgets.Checkbox(description="Dry run", value=False, indent=False)
    go = widgets.Button(description="Fetch", button_style="primary")
    out = widgets.Output()

    def _fetch(_button: Any = None) -> None:
        picked = symbol()
        with out:
            out.clear_output()
            if since.value is None:
                display(StyledMarkdown("_pick a Since date_"))
                return
            if picked in prices.no_fetch_symbols(data):
                display(StyledMarkdown(prices.no_fetch_warning(picked)))
            # Today as of the click: a kernel can stay open for days.
            results = prices.fetch_prices(
                data / "prices", [picked], prices.PRICE_PROVIDERS[provider.value](),
                since=since.value, today=datetime.now(UTC).date(),
                refresh=refresh.value, dry_run=dry_run.value)
            for r in results:
                display(StyledMarkdown(prices.fetch_line(r)))
            if dry_run.value:
                display(StyledMarkdown("_dry run: no files written_"))
                return
            found = {r.symbol: r.name for r in results if r.name and r.error is None}
            for named in prices.fill_names(data, found):
                display(StyledMarkdown(f"{named}: named {found[named]!r} in securities.csv"))
        if any(r.added or r.changed for r in results):
            fetched()

    go.on_click(_fetch)
    return widgets.VBox([widgets.HBox([since, provider]), widgets.HBox([refresh, dry_run, go]), out])


def price_history_widget(source: ScenarioConnection, symbol: str | None = None, **_) -> widgets.VBox:
    """One symbol's stored prices: a chart, then the table (newest first) with
    each price's change from the one before; its latest research report; and
    a fetch of its prices, which can fill in older history (#839). Offers
    every symbol the data repo names that has prices to fetch (not CASH or
    CD, nor one marked no_fetch); a "From" date limits the chart and table,
    and "Show 0" starts the price axis at zero."""
    prices_dir = source.data_dir / "prices"
    table = symbols.symbol_table(source.data_dir)
    # A symbol marked no_fetch is kept in dollars, with no prices to chart (Bob, #839).
    marked = set(table.loc[table["no_fetch"], "symbol"])
    choices = sorted(s for s in table["symbol"]
                     if s not in registries.SYMBOL_ASSET_CLASS and ":" not in s and s not in marked)
    if not choices:
        out = widgets.Output()
        with out:
            display(StyledMarkdown("_no symbols with prices to chart in securities.csv, allocations.csv, "
                                   "prices/ or any lot; `sim symbol add` adds one_"))
        return widgets.VBox([out])
    names = {s: n for s, n in zip(table["symbol"], table["name"], strict=True) if n}
    picker = widgets.Dropdown(
        options=[(f"{s} - {names[s]}" if s in names else s, s) for s in choices],
        value=symbol if symbol in choices else choices[0],
        description="Symbol:", layout=widgets.Layout(width="max-content"),
    )
    since = widgets.DatePicker(description="From:", value=None)
    zero = widgets.Checkbox(description="Show 0 on the price axis", value=False, indent=False)
    out = widgets.Output()
    research_box = widgets.VBox()

    def _redraw(*_):
        start: date | None = since.value
        history = prices.price_history(prices_dir, picker.value, start)
        research_box.children = [research_widget(research.latest_report(source.data_dir, picker.value),
                                                 picker.value)]
        with out:
            if history is None or history.empty:
                why = f" since {start}" if start else "; Fetch prices below gets them"
                display(StyledMarkdown(f"_no prices for {picker.value}{why}_"), clear=True)
                return
            display(StyledMarkdown(f"**{picker.value}**: {len(history)} price(s), "
                                   f"{history['effective_date'].iloc[0]} to "
                                   f"{history['effective_date'].iloc[-1]}"), clear=True)
            show_figure(price_history_figure(history, picker.value, zero=zero.value))
            shown = history.iloc[::-1].set_index("effective_date")
            display(shown.style.format({"price": prices.format_price, "change": _percent}, na_rep=""))

    picker.observe(_redraw, names="value")
    since.observe(_redraw, names="value")
    zero.observe(_redraw, names="value")
    fetch = widgets.Accordion(children=[fetch_widget(source, lambda: picker.value, _redraw)])
    fetch.set_title(0, "Fetch prices (sim prices fetch)")
    fetch.selected_index = None
    _redraw()
    return widgets.VBox([widgets.HBox([picker, since, zero]), out, research_box, fetch])
