![Notebooks](../docs/assets/brand/banners/notebooks-readme.svg)

# Notebooks

> To read a formatted `.md` file:
> - In Jupyter: right-click on it and select `Open With / Markdown Preview`
> - In VSCode: Command `Markdown Preview Enhanced: Open Preview` or ⌘⇧V

Exploratory notebooks live here.

Notes:
- Keep reusable logic in the `src/zabob/retirement/` package, not in notebooks.
- Read inputs from `../data/` and write generated artifacts to `../out/`.
- Treat `../state/` as persistent runtime state used by CLI and notebooks.

## A table is clipped or a notebook is slow

VS Code's notebook renderer clips a table that is wider than the window instead of
scrolling it, and VS Code plus a Python kernel needs a fair amount of memory. If a
notebook is not satisfactory there, run `sim jupyter start` and open it in JupyterLab
instead: wide tables scroll sideways, and it can use less memory. (It may still be too
much for a small machine with many browser tabs open.)

Several views also have terminal equivalents that need no notebook or kernel:

| notebook view | terminal |
| --- | --- |
| accounts and opening balances | `analysis sim account list` |
| the lots in an account | `analysis sim account holdings <account>` |
| the portfolio by asset class (`accounts.ipynb`'s pie) | `analysis sim allocation [--by GROUP] [--graph]` |
| the accounts holding a symbol | `analysis sim account holders <symbol>` |
| every symbol with its name, allocation, prices and holders (`symbols.ipynb`) | `sim symbol list` |
| one symbol's prices as a chart and a table, with its research report (`symbols.ipynb`) | `sim symbol show SYMBOL [--graph]`, `sim prices show SYMBOL [--graph]` |
| fetching a symbol's prices, filling in older history (`symbols.ipynb`) | `sim prices fetch SYMBOL [--since DATE] [--refresh] [--dry-run]` |
| lots whose balance disagrees with quantity × price (`symbols.ipynb`) | `sim prices check` |
| chains, as a table and one chain at a time as a flowchart | `analysis sim chain list`, `analysis sim chain show CHAIN [--graph \| --mermaid]` |
| scheduled transactions | `analysis sim scheduled list` |
| one-time transfers | `analysis sim transfer list` |
| the scenario's description, lineage, dates, seed, ensemble size, reserve and latest run | `analysis sim scenario show [SCENARIO]` |
| every run, with its status (a notebook opens a scenario's newest run that succeeded, names it under the picker, and warns of a newer one that failed) | `analysis sim list` |
| persons and their lifespans | `analysis sim person list` |
| each person's age-at-death distribution, and the household's last death (`lifespan.ipynb`) | `analysis sim person show [PERSON] [--graph]` |
| every life table's death rates and expected age at death, by age and sex (`age_comparison.ipynb`) | `analysis sim lifespan tables`, `analysis sim lifespan check [AGE]` |
| calendar events of every kind, with their variation | `analysis sim calendar list [--kind KIND] [--tag TAG]` |
| year-to-date rows | `analysis sim ytd list` |
| itemizations, their totals and what references them | `analysis sim itemization list`, `analysis sim itemization show NAME` |
| a run's summary: provenance, lots, year-end net worth, negative-balance warnings, years past a guard rail | `analysis sim explain [SCENARIO \| RUNFILE]`; every notebook that opens a run lists its negative-balance warnings under the scenario picker |
| net worth by year or month, CPI-constant (default) or nominal | `analysis sim networth [SCENARIO] [--monthly] [--dollars cpi_constant\|nominal] [--graph]` |
| balance history of an account or lot (`accounts.ipynb`) | `analysis sim account history ACCOUNT [--lot LOT] [--yearly] [--graph]` |
| basis step-ups at a death, with the rule that applied (`accounts.ipynb`) | `analysis sim explain [SCENARIO \| RUNFILE]` |
| income and expenses by category (`net_worth.ipynb`) | `analysis sim report income`, `analysis sim report expenses [--year YEAR] [--by category\|account\|tag:ROLE] [--graph]` |
| economic income carried down to the change in net worth, after tax or pre-tax (`net_worth.ipynb`) | `analysis sim report income [--pre-tax] [--graph]` |
| realized vs. unrealized gains (`net_worth.ipynb`) | `analysis sim report gains [--graph]` |
| federal and state tax with their AGI, deduction and taxable income, and tax reconciliation (`net_worth.ipynb`) | `analysis sim report tax [--reconciliation] [--graph]` |
| guard rails: each year's margin and the cumulative one, and a summary (`net_worth.ipynb`) | `analysis sim report guard-rails [--rail NAME] [--carried] [--graph]` |
| spending against the plan: budgeted vs. delivered, redirected, filled (`net_worth.ipynb`) | `analysis sim report spending [--by category\|account\|tag:ROLE] [--graph]` |
| the portfolio's drift from its target allocation (`accounts.ipynb`) | `analysis sim allocation --drift [--targets SET] [--graph]` |
| a scenario's guard rails, as defined | `analysis sim guard-rail list` |
| every event, filtered by reason/tax/account/date | none yet (#189) |
| an ensemble's mean/median/SD, 5th–95th percentiles and tail means by year, for net worth, one account, or one lot, and its fan chart | `analysis sim ensemble summary <recipe> [--account NAME [--lot LOT]] [--log] [--graph]` |
| two or more scenarios side by side: run versions, what differs, year-end net worth, break-even, guard rails, strategies, spending, Social Security, tax, one account or lot (`scenario_compare.ipynb`) | `analysis sim compare [BASELINE] [VARIANT ...] [--section SECTION] [--account NAME [--lot LOT]] [--graph]` |
| an ensemble's members against its guard rails: share past, ever past, RMS overshoot (`ensemble.ipynb`) | `analysis sim ensemble guard-rails <recipe> [--rail NAME] [--graph]` |
| an ensemble's spending against the plan across members (`ensemble.ipynb`) | `analysis sim ensemble spending <recipe> [--category NAME] [--graph]` |
| how far an ensemble's portfolios stray from a target set (`ensemble.ipynb`) | `analysis sim ensemble drift <recipe> [--targets SET] [--asset-class CLASS] [--graph]` |
| two ensembles compared on risk: percentile, paired and tail-mean deltas, and each guard rail's change | `analysis sim ensemble compare <baseline> <variant> [--account NAME [--lot LOT]] [--log] [--graph]` |
| a baseline ensemble against several others in one table, net worth and guard rails (`ensemble.ipynb`) | `analysis sim ensemble compare <baseline> <variant> <variant> ...` |
| which varying rows matter, and when (`sensitivity.ipynb`) | `analysis sim ensemble sensitivity <recipe> [--row ROW] [--graph]` |
| an ensemble batch's draws against their distributions and correlations (`sensitivity.ipynb`) | `analysis sim ensemble draws <recipe> [--node NODE \| --pair A,B] [--csv-file FILE] [--graph]` |

Views with no terminal equivalent yet, and what the terminal shows that no notebook does yet, are listed in [TODO.md](../TODO.md), which also asks for a periodic review of both.

## Git status shows a notebook as modified after running it

Notebook outputs are private (they can contain real financial figures), so
this repo strips them from what actually gets committed via an `nbstripout`
git filter. That filter also strips `kernelspec.display_name` and
`language_info.version`, which VS Code's Python/Jupyter extension otherwise
rewrites inconsistently between runs (e.g. toggling `.venv (3.14.1)` vs
`.venv (3.14.1.final.0)`) even though the interpreter hasn't changed. See
[README.md](../README.md#setup) for the one-time filter setup. The filter
only runs when content is staged or diffed, not for `git status`'s quick
check, so a notebook you just ran will show as
"modified" even if nothing meaningful changed. Run `git diff` or `git add`
to see the real (usually empty) diff. See
[nbstripout](https://github.com/kynan/nbstripout) for details.

## Writing a widget for a notebook

Show a widget with `CONNECTIONS.show(fn, ...)` or `CONNECTIONS.show_scenario(fn, ...)`
(`zabob.retirement.sim.notebook_ui.pickers`); they own the draw and redraw logic, so a widget
function should not.

- **Return the widget** (or return `None` if the function displays things itself). Do not
  also `display()` the box you return: `show` displays the result, so doing both puts the
  widget on the page twice.
- **Don't worry about the first draw.** `show` runs the function after the cell that called
  it has finished (IPython's `post_execute` hook), like any later redraw. Drawing while the
  cell is still running, before the widget's view exists in the browser, could come out
  clipped or blank under Jupyter. Nothing else needs to be deferred.
- Draw a chart on a plain `matplotlib.figure.Figure` (the shared chart modules, such as
  `run_charts` or `compare_charts`, return one) and show it in the widget's `Output` with
  `show_figure(fig)` from `zabob.retirement.sim.notebook_ui.styled`, which displays it as a
  PNG. Don't use `plt.subplots()`, `plt.show()` or `display(fig)`: pyplot's open-figure list
  is shared across the kernel, and under JupyterLab's kernel subshells matplotlib-inline can
  render a pyplot figure from another thread while the widget is still drawing it, which
  leaves the chart blank or corrupted (#119, #123). `figure_image(fig)` gives the same PNG
  for a widget that gathers its outputs to display later. Redraws triggered by a control
  are drawn immediately.
- Fill a picker's options before you observe it, so setting them does not trigger a draw.
- Observe a shared control (one passed in, like `dollar_mode` or `time_range`) with
  `observe_while_shown(control, redraw)` (`pickers.py`), not `control.observe`: `show`
  rebuilds the widget on a scenario change and closes the old run, and this detaches the
  old widget's handler first, so it doesn't redraw a closed run.
- A widget with a time axis takes `time_range: TimeRangePicker | None = None`, the
  notebook's shared **Years** slider. Call `time_range.cover(run_years(rc))` when building
  the widget, cut what you draw with `time_range.clip(frame)`, and observe it with
  `observe_while_shown(time_range, redraw)`.
  Clip only what is drawn: results such as a break-even month stay whole-run.
  The ensemble widgets take it from `EnsembleControls.time_range`, spanned when the
  controls are built.
