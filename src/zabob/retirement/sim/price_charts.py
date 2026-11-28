"""A symbol's stored prices as a chart (#436, #839), widget-free so
``symbols.ipynb``'s price history and ``sim symbol show --graph`` /
``sim prices show SYMBOL --graph`` draw the same figure. It works on
``prices.price_history``'s frame and draws on a plain matplotlib figure,
not pyplot's, as the other ``*_charts`` modules do.
"""

from __future__ import annotations

import pandas as pd
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

__all__ = ["price_history_figure"]


def price_history_figure(history: pd.DataFrame, symbol: str, *, zero: bool = False) -> Figure:
    """``symbol``'s stored prices (``prices.price_history``) as a step line:
    a price holds until the next one. ``zero`` starts the price axis at 0,
    so a move is seen against the whole price rather than magnified."""
    fig = Figure(figsize=(9, 3.5), layout="constrained")
    ax = fig.subplots()
    when = pd.to_datetime(history["effective_date"])
    ax.step(when, history["price"].astype(float), where="post", marker=".")
    ax.set_title(f"{symbol} stored prices")
    ax.set_ylabel("price")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:,.2f}"))
    if zero:
        ax.set_ylim(bottom=0)
    ax.grid(True, alpha=0.3)
    return fig
