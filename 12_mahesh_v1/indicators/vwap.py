"""VWAP (TradingView built-in "VWAP", source: vwap.pine): anchor Session, source hlc3.
    vwap = cumulative(hlc3 * volume) / cumulative(volume) from the day's first candle.
Used on the index FUTURES 15-minute candles (the spot index has no volume)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def vwap(df: pd.DataFrame) -> pd.Series:
    src = (df["High"] + df["Low"] + df["Close"]) / 3
    vol = df["Volume"].astype(float)
    day = pd.Series(df.index.date, index=df.index)
    pv = (src * vol).groupby(day).cumsum()
    v = vol.groupby(day).cumsum()
    with np.errstate(divide="ignore", invalid="ignore"):
        out = pv / v
    return out.where(v > 0).rename("vwap")
