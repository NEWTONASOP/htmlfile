#!/usr/bin/env python3
"""
MAHESH v1 - 9:45 opening breakout with EMA cross, body and futures VWAP (NIFTY / BANKNIFTY ATM options).

Signal chart: spot index (or stock cash), 15-minute candles. One check per instrument per day, at 9:45:
  first candle  = 09:15-09:30, second candle = 09:30-09:45
  skip the day  : first candle range (high - low) > 100 points (per instrument setting)
  CE            : second candle close > previous day's high (PDH) and > first candle high
                  + fresh EMA 14 / EMA 21 cross UP on the second candle (EMA 14 <= EMA 21 at the
                    first candle's close, > at the second's)
                  + bullish body >= 60% of the second candle's range (close > open)
                  + futures second-candle close > futures VWAP (current-month futures, 15m, session);
                    for stocks the cash close vs the cash VWAP
  PE            : mirror (below PDL and first low, cross down, bearish body >= 60%, futures < VWAP)
Trade        : buy the ATM option (spot close rounded to 50 NIFTY / 100 BANKNIFTY; stocks: nearest
               listed strike), nearest expiry (weekly NIFTY, monthly BANKNIFTY and stocks; the
               expiring contract on expiry day), at 9:45
               (open of the option's 09:45 1-minute candle). One trade per instrument per day.
Exits        : premium SL Rs 20 and target Rs 30 from the entry price, on 1-minute option candles
               (SL first if both in the same minute; fill at the level or the open if beyond);
               square-off 15:15 (close of the 15:14 candle).

Usage (from the repository root):
    python 12_mahesh_v1/strategy.py --download      # Angel One data (ANGEL_* env variables)
    python 12_mahesh_v1/strategy.py                 # run on the cached data
    python 12_mahesh_v1/strategy.py --download --instruments RELIANCE,SBIN,TCS   # stocks
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # this strategy folder only
from data import DATA_DIR, Angel, contracts, load_cached, save_cached  # noqa: E402
from indicators.ema import ema  # noqa: E402
from indicators.vwap import vwap  # noqa: E402

INSTRUMENTS = {  # strike step, weekly options?, max first-candle range; VWAP from futures
    "NIFTY": dict(step=50, weekly=True, max_range=100.0, stock=False),
    "BANKNIFTY": dict(step=100, weekly=False, max_range=100.0, stock=False),
}
STOCK = dict(step=None, weekly=False, max_range=100.0, stock=True)   # any NSE F&O stock: cash VWAP,
                                                                     # monthly options, nearest listed strike


def cfg_of(name: str) -> dict:
    return INSTRUMENTS.setdefault(name, dict(STOCK))
FIRST, SECOND = time(9, 15), time(9, 30)
ENTRY = time(9, 45)
SQUARE_OFF = time(15, 15)
EMA_FAST, EMA_SLOW = 14, 21
BODY_MIN = 0.60
SL_RS, TARGET_RS = 20.0, 30.0


# ---------------------------------------------------------------- expiries
def _last_tuesday(y: int, m: int) -> date:
    d = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return d - timedelta(days=(d.weekday() - 1) % 7)


def _monthly_target(day: date) -> date:
    e = _last_tuesday(day.year, day.month)
    if day > e:
        y, m = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
        e = _last_tuesday(y, m)
    return e


def pick_expiry(day: date, live: list[date], weekly: bool) -> date | None:
    """Nearest expiry on or after `day` (the expiring one on expiry day). None if that contract
    is no longer served (expired), i.e. the nearest live expiry is not the expected one."""
    later = sorted(e for e in live if e >= day)
    if not later:
        return None
    e = later[0]
    if weekly:
        tue = day + timedelta(days=(1 - day.weekday()) % 7)
        ok = tue - timedelta(days=6) < e <= tue
    else:
        tgt = _monthly_target(day)
        ok = tgt - timedelta(days=6) < e <= tgt
    return e if ok else None


# ---------------------------------------------------------------- signal
def check_day(name: str, day: date, spot: pd.DataFrame, fut: pd.DataFrame | None, a, strikes=None) -> dict:
    """`fut` = the candles whose close and VWAP are compared (index futures, or the stock's own
    cash candles). `strikes` = listed strikes, for instruments without a fixed strike step."""
    cfg = cfg_of(name)
    d = spot[spot.index.date == day]
    regular = set(spot.index[spot.index.time == FIRST].date)            # skip Muhurat-type special sessions
    prev_days = sorted(x for x in regular if x < day)
    row = dict(instrument=name, day=day)
    t = d.index.time
    if not prev_days or FIRST not in t or SECOND not in t:
        row["result"] = "missing candles"
        return row
    pdh_d = spot[spot.index.date == prev_days[-1]]
    c1, c2 = d[t == FIRST].iloc[0], d[t == SECOND].iloc[0]
    rng = c1.High - c1.Low
    body = abs(c2.Close - c2.Open) / (c2.High - c2.Low) if c2.High > c2.Low else 0.0
    row.update(pdh=pdh_d.High.max(), pdl=pdh_d.Low.min(), first_high=c1.High, first_low=c1.Low,
               first_range=round(rng, 2), close2=c2.Close, open2=c2.Open, body_pct=round(100 * body, 1),
               ema14_1=c1.ema_fast, ema21_1=c1.ema_slow, ema14_2=c2.ema_fast, ema21_2=c2.ema_slow)
    if fut is not None:
        f = fut[(fut.index.date == day) & (fut.index.time == SECOND)]
        if len(f):
            row.update(fut_close=f.Close.iloc[0], fut_vwap=f.vwap.iloc[0])
    if rng > cfg["max_range"]:
        row["result"] = f"skip day: first candle range {rng:.2f} > {cfg['max_range']:g}"
        return row
    res = {}
    for side in ("CE", "PE"):
        up = side == "CE"
        fails = []
        if not ((c2.Close > row["pdh"]) if up else (c2.Close < row["pdl"])):
            fails.append("not beyond PDH" if up else "not below PDL")
        if not ((c2.Close > c1.High) if up else (c2.Close < c1.Low)):
            fails.append("not beyond first-candle high" if up else "not below first-candle low")
        cross = (c1.ema_fast <= c1.ema_slow and c2.ema_fast > c2.ema_slow) if up else \
                (c1.ema_fast >= c1.ema_slow and c2.ema_fast < c2.ema_slow)
        if not cross:
            fails.append("no fresh EMA 14/21 cross")
        if not ((c2.Close > c2.Open) if up else (c2.Close < c2.Open)) or body < BODY_MIN:
            fails.append(f"body {100 * body:.0f}% {'bullish' if up else 'bearish'} < 60%"
                         if ((c2.Close > c2.Open) == up) else ("not a bullish candle" if up else "not a bearish candle"))
        if "fut_vwap" not in row:
            fails.append("no VWAP data")
        elif not ((row["fut_close"] > row["fut_vwap"]) if up else (row["fut_close"] < row["fut_vwap"])):
            fails.append("price below VWAP" if up else "price above VWAP")
        res[side] = fails
    ok = [s for s, f in res.items() if not f]
    row["result"] = f"{ok[0]} at 09:45" if ok else " | ".join(f"{s}: {', '.join(f)}" for s, f in res.items())
    row["side"] = ok[0] if ok else ""
    if cfg["step"]:
        row["atm"] = int(math.floor(c2.Close / cfg["step"] + 0.5) * cfg["step"])
    else:                                                     # nearest listed strike
        row["atm"] = float(min(strikes, key=lambda k: (abs(k - c2.Close), k)))
    return row


# ---------------------------------------------------------------- exits
def simulate(opt: pd.DataFrame, a) -> dict | None:
    """1-minute option candles of the trade day: entry at the 09:45 open, SL / target / 15:15."""
    o = opt[(opt.index.time >= ENTRY) & (opt.index.time < SQUARE_OFF)]
    if o.empty or o.index[0].time() != ENTRY:
        return None
    entry = float(o.Open.iloc[0])
    sl, tg = entry - a.sl, entry + a.target
    for ts, b in o.iterrows():
        if b.Low <= sl:
            return dict(entry=entry, exit_time=ts, exit=float(min(b.Open, sl)), reason="StopLoss")
        if b.High >= tg:
            return dict(entry=entry, exit_time=ts, exit=float(max(b.Open, tg)), reason="Target")
    return dict(entry=entry, exit_time=o.index[-1], exit=float(o.Close.iloc[-1]), reason="Square-off 15:15")


# ---------------------------------------------------------------- run
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--download", action="store_true", help="refresh data from Angel One (ANGEL_* env vars)")
    ap.add_argument("--days", type=int, default=30, help="calendar days back to look for testable days")
    ap.add_argument("--instruments", default="NIFTY,BANKNIFTY")
    ap.add_argument("--max-range", type=float, help="first-candle range limit for all instruments (default 100)")
    ap.add_argument("--sl", type=float, default=SL_RS)
    ap.add_argument("--target", type=float, default=TARGET_RS)
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    names = [n.strip().upper() for n in a.instruments.split(",")]
    for n in names:
        cfg_of(n)
        if a.max_range is not None:
            INSTRUMENTS[n]["max_range"] = a.max_range
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    days_from = today - timedelta(days=a.days)

    api = Angel() if a.download else None
    if a.download:
        allc = contracts(names)
        DATA_DIR.mkdir(exist_ok=True)
        for n in names:
            con = allc[allc.name == n]
            con.to_csv(DATA_DIR / f"contracts_{n}.csv", index=False)
            tok = con[con.kind == "SPOT"].token.iloc[0]
            s = api.candles("NSE", tok, 15, datetime.combine(today - timedelta(days=120), FIRST),
                            datetime.combine(today, time(15, 30)))
            save_cached(f"spot_{n}_15m", s)
            futs = con[(con.name == n) & (con.kind == "FUT")]
            for _, f in futs.iterrows():
                df = api.candles("NFO", f.token, 15, datetime.combine(days_from - timedelta(days=5), FIRST),
                                 datetime.combine(today, time(15, 30)))
                if len(df):
                    save_cached(f"fut_{f.symbol}_15m", df)
    con = pd.concat([pd.read_csv(DATA_DIR / f"contracts_{n}.csv") for n in names])
    con["expiry"] = pd.to_datetime(con.expiry).dt.date

    rows, trades = [], []
    qty_of = {n: int(con[(con.name == n) & (con.kind == "OPT")].lot.iloc[0]) for n in names}
    for n in names:
        spot = load_cached(f"spot_{n}_15m")
        spot["ema_fast"], spot["ema_slow"] = ema(spot, EMA_FAST), ema(spot, EMA_SLOW)
        cfg = cfg_of(n)
        if cfg["stock"]:
            spot["vwap"] = vwap(spot)                              # cash VWAP
        opt_live = sorted(set(con[(con.name == n) & (con.kind == "OPT")].expiry))
        fut_live = sorted(set(con[(con.name == n) & (con.kind == "FUT")].expiry))
        for day in sorted(set(spot.index.date)):
            if day < days_from:
                continue
            if spot[spot.index.date == day].index[-1].time() < SQUARE_OFF:
                continue                                           # session not finished
            oexp = pick_expiry(day, opt_live, cfg["weekly"])
            fexp = None if cfg["stock"] else pick_expiry(day, fut_live, False)
            if oexp is None or (fexp is None and not cfg["stock"]):
                rows.append(dict(instrument=n, day=day, result="skipped: contract expired (Angel One has no data)"))
                continue
            if cfg["stock"]:
                fsym, fut = "cash", spot
            else:
                fsym = con[(con.name == n) & (con.kind == "FUT") & (con.expiry == fexp)].symbol.iloc[0]
                fut = load_cached(f"fut_{fsym}_15m")
                if fut is not None:
                    fut["vwap"] = vwap(fut)
            strikes = sorted(set(con[(con.name == n) & (con.kind == "OPT") & (con.expiry == oexp)].strike))
            row = check_day(n, day, spot, fut, a, strikes)
            row.update(option_expiry=oexp, futures=fsym)
            rows.append(row)
            if not row.get("side"):
                continue
            k = con[(con.name == n) & (con.kind == "OPT") & (con.expiry == oexp) &
                    (con.strike == row["atm"]) & (con.type == row["side"])]
            if k.empty:
                row["result"] += " (option contract not found)"
                continue
            sym = k.symbol.iloc[0]
            cache = f"opt_{sym}_{day:%Y%m%d}_1m"
            opt = load_cached(cache)
            if opt is None and api is not None:
                opt = api.candles("NFO", k.token.iloc[0], 1, datetime.combine(day, FIRST), datetime.combine(day, time(15, 30)))
                save_cached(cache, opt)
                opt = load_cached(cache)
            sim = simulate(opt, a) if opt is not None else None
            if sim is None:
                row["result"] += " (no option data)"
                continue
            qty = qty_of[n] * a.lots
            pts = sim["exit"] - sim["entry"]
            trades.append(dict(instrument=n, day=day, side=row["side"], option=sym, strike=row["atm"], expiry=oexp,
                               entry_time="09:45", entry=round(sim["entry"], 2),
                               exit_time=sim["exit_time"].strftime("%H:%M"), exit=round(sim["exit"], 2),
                               reason=sim["reason"], pnl_pts=round(pts, 2), qty=qty, pnl_rs=round(pts * qty, 2)))
    ck, tl = pd.DataFrame(rows), pd.DataFrame(trades)
    os.makedirs(a.out, exist_ok=True)
    ck.to_csv(os.path.join(a.out, "checks.csv"), index=False)
    tl.to_csv(os.path.join(a.out, "trades.csv"), index=False)
    tested = ck[~ck.result.str.startswith("skipped")]
    lines = [f"MAHESH v1 | Angel One | days tested: " + ", ".join(
        f"{n} {', '.join(sorted(g.day.astype(str)))}" for n, g in tested.groupby("instrument")),
        f"SL Rs {a.sl:g}, target Rs {a.target:g}, lots {a.lots}, first-candle range limit "
        f"{INSTRUMENTS[names[0]]['max_range']:g}", ""]
    lines += [f"{r.instrument:<10} {r.day}  {r.result}" for r in tested.itertuples()]
    if not tl.empty:
        w = tl[tl.pnl_rs > 0]
        lines += ["", tl[["instrument", "day", "side", "option", "entry_time", "entry", "exit_time", "exit", "reason",
                          "pnl_pts", "pnl_rs"]].to_string(index=False), "",
                  f"Trades {len(tl)}, winners {len(w)}, net Rs {tl.pnl_rs.sum():+,.2f}"]
    else:
        lines += ["", "No trades."]
    with open(os.path.join(a.out, "summary.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
