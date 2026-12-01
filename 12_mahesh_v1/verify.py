#!/usr/bin/env python3
"""Independent check of the last MAHESH v1 run (results/checks.csv, results/trades.csv).

Recomputes with plain pandas, not the strategy's code: first-candle range, PDH / PDL (previous
regular session), EMA 14 / 21 (ewm), futures VWAP (hlc3 x volume per day) and the fresh-cross,
body and breakout conditions; compares every tested day's values and decision. Every trade's
exit is re-simulated on its 1-minute option candles (SL 20 first, target 30, 15:15).

Usage: python 12_mahesh_v1/verify.py [results folder, default results/]
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"


def load(name):
    df = pd.read_csv(DATA / f"{name}.csv", index_col=0, parse_dates=True)
    df.index = pd.DatetimeIndex(df.index).tz_convert("Asia/Kolkata")
    return df


def main():
    import sys
    res = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "results"
    ck = pd.read_csv(res / "checks.csv")
    ck = ck[~ck.result.str.startswith("skipped")]
    errs = []
    for _, r in ck.iterrows():
        n, d = r.instrument, pd.Timestamp(r.day).date()
        s = load(f"spot_{n}_15m")
        e14, e21 = s.Close.ewm(span=14, adjust=False).mean(), s.Close.ewm(span=21, adjust=False).mean()
        day = s[s.index.date == d]
        regular = sorted(set(s.index[s.index.strftime("%H:%M") == "09:15"].date))
        prev = s[s.index.date == max(x for x in regular if x < d)]
        c1, c2, t1, t2 = day.iloc[0], day.iloc[1], day.index[0], day.index[1]
        f = s if r.futures == "cash" else load(f"fut_{r.futures}_15m")       # stocks: cash VWAP
        g = f.index.date
        vw = (((f.High + f.Low + f.Close) / 3) * f.Volume).groupby(g).cumsum() / f.Volume.groupby(g).cumsum()
        ft = f.index[(f.index.date == d) & (f.index.strftime("%H:%M") == "09:30")][0]
        vals = dict(first_range=c1.High - c1.Low, pdh=prev.High.max(), pdl=prev.Low.min(), ema14_2=e14[t2],
                    ema21_2=e21[t2], fut_vwap=vw[ft], fut_close=f.at[ft, "Close"])
        for k, v in vals.items():
            if abs(v - r[k]) > 0.01:
                errs.append(f"{n} {d} {k}: {v:.2f} vs {r[k]:.2f}")
        body = abs(c2.Close - c2.Open) / (c2.High - c2.Low)
        ce = (c2.Close > vals["pdh"] and c2.Close > c1.High and e14[t1] <= e21[t1] and e14[t2] > e21[t2]
              and c2.Close > c2.Open and body >= 0.6 and vals["fut_close"] > vals["fut_vwap"])
        pe = (c2.Close < vals["pdl"] and c2.Close < c1.Low and e14[t1] >= e21[t1] and e14[t2] < e21[t2]
              and c2.Close < c2.Open and body >= 0.6 and vals["fut_close"] < vals["fut_vwap"])
        want = "" if vals["first_range"] > 100 else ("CE" if ce else "PE" if pe else "")
        got = r.side if isinstance(r.get("side"), str) else ""
        if want != got:
            errs.append(f"{n} {d} decision {got!r} vs recomputed {want!r}")
    tl = pd.read_csv(res / "trades.csv") if (res / "trades.csv").stat().st_size > 1 else pd.DataFrame()
    for _, t in tl.iterrows():
        o = load(f"opt_{t.option}_{pd.Timestamp(t.day):%Y%m%d}_1m")
        o = o[(o.index.strftime("%H:%M") >= "09:45") & (o.index.strftime("%H:%M") < "15:15")]
        e = o.Open.iloc[0]
        ex = None
        for ts, b in o.iterrows():
            if b.Low <= e - 20:
                ex = (ts, min(b.Open, e - 20)); break
            if b.High >= e + 30:
                ex = (ts, max(b.Open, e + 30)); break
        ex = ex or (o.index[-1], o.Close.iloc[-1])
        if ex[0].strftime("%H:%M") != t.exit_time or abs(ex[1] - t.exit) > 1e-6:
            errs.append(f"{t.instrument} {t.day} exit {ex} vs {t.exit_time} {t.exit}")
    print(f"Days checked: {len(ck)}, trades checked: {len(tl)}, mismatches: {len(errs)}")
    for e in errs:
        print("  ", e)


if __name__ == "__main__":
    main()
