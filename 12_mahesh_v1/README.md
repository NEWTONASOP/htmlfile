# MAHESH v1 – 9:45 breakout with EMA cross, body and futures VWAP (NIFTY / BANK NIFTY ATM options)

One signal check per instrument per day at **9:45** on the **15-minute spot** chart; the trade
is the ATM option, managed on its premium. Data: **Angel One SmartAPI** (spot index 15m, index
futures 15m for VWAP, option 1m for entries and exits).

## Folder

| File | What it is |
|---|---|
| `strategy.py` | Backtest: day filter, CE/PE conditions at 9:45, ATM option entry, SL / target / square-off, report |
| `data.py` | Angel One login (env variables), contract list (scrip master), candle download and cache |
| `indicators/ema.py` + `ema.pine` | EMA (`ta.ema`): 14 and 21 on 15m spot closes |
| `indicators/vwap.py` + `vwap.pine` | VWAP, anchor Session, source hlc3, on 15m **futures** candles |
| `verify.py` | Independent check: range, PDH/PDL, EMAs, VWAP and every day's decision recomputed with pandas; exits re-simulated |
| `data/` | Downloaded candles (gitignored) |
| `results/` | `checks.csv` (every instrument/day with all values and why it did / did not trade), `trades.csv`, `summary.txt` |

## Run

Angel One credentials come **only from environment variables**: `ANGEL_API_KEY`,
`ANGEL_CLIENT_CODE`, `ANGEL_MPIN`, `ANGEL_TOTP_SECRET`.

```bash
python 12_mahesh_v1/strategy.py --download                 # download/refresh, then backtest
python 12_mahesh_v1/strategy.py                            # backtest on the cached data
python 12_mahesh_v1/strategy.py --instruments NIFTY --lots 2
python 12_mahesh_v1/verify.py                              # independent check of the last run
```

**Data limit:** Angel One serves only contracts that have **not expired**. A day is tested only
when its option expiry and current-month futures are still listed (on 1 Dec 2026: 25 Nov –
1 Dec, NIFTY 1 Dec weekly, BANK NIFTY 29 Dec monthly, Dec futures). Longer backtests need a
broker API that keeps expired contracts (ICICI Breeze).

## Rules as implemented

| Item | Implementation |
|---|---|
| Instruments | NIFTY (strike step 50, weekly options, lot 65) and BANK NIFTY (step 100, monthly options, lot 30); lot sizes from the exchange contract list |
| Signal chart | **Spot** index, 15-minute candles. First candle 09:15–09:30, second 09:30–09:45 |
| Day filter | Skip the day if the **first candle's range (high − low) > 100 points** (exactly 100 allowed). Same 100 for NIFTY and BANK NIFTY (setting `--max-range`) |
| CE at 9:45 | Second candle **closes above PDH** and **above the first candle's high** + **fresh EMA 14 / 21 cross up on the second candle** (EMA 14 ≤ EMA 21 at the first candle's close, > at the second's) + **bullish body ≥ 60%** (close > open, \|close − open\| ≥ 60% of high − low) + **futures close above futures VWAP** (second candle) |
| PE at 9:45 | Mirror: closes **below PDL** and **below the first candle's low** + fresh cross down + bearish body ≥ 60% + futures close below VWAP |
| PDH / PDL | High / low of the previous **regular** session (special sessions like Diwali Muhurat are skipped) |
| EMAs | EMA 14 and EMA 21 of the 15m spot close, running continuously across days like TradingView |
| VWAP | Current-month index **futures**, 15m candles, session VWAP (hlc3 × volume) |
| Entry | Buy the **ATM** option (spot close at 9:45 rounded to 50 / 100) at **9:45** (open of its 09:45 1-minute candle) |
| Expiry | **Nearest** (NIFTY weekly, BANK NIFTY monthly); on expiry day the expiring contract |
| Exits | Premium **SL ₹20** and **target ₹30** from the actual entry price, checked on **1-minute** option candles; if both are touched in the same minute the **SL counts first**; fill at the level, or at the open if the minute opens beyond it |
| Square-off | **15:15** (close of the 15:14 one-minute candle). No overnight positions |
| Limits | One trade per instrument per day; no re-entry, no averaging |

## Dashboard / live-trading requirements (from the spec, not in the backtest)

- **Max daily loss 1%** of capital (setting): both instruments signal together at 9:45, so it can
  only act live (e.g. block entries or exit when combined loss reaches it).
- Range limit per instrument (setting), lots, SL / target.
- Execution safety: prevent **duplicate orders**, handle **partial fills**, **rejected orders**
  and **data disconnections** (resume without re-entering a trade already taken that day).
- Extension to stocks (cash VWAP) and other indices.
- Chart markings: first and second candle, PDH / PDL, EMA 14 / 21, futures VWAP, entry, SL, target.

## Verification

- Synthetic: each condition failing on its own blocks the trade; range exactly 100 allowed;
  SL / target / square-off / gap fills on 1-minute candles; expiry choice (weekly, monthly,
  expired contract → day skipped).
- `verify.py` on Angel One data (25 Nov – 1 Dec 2026, 10 instrument-days): range, PDH, EMA 14 / 21,
  futures VWAP and every decision recomputed with pandas, 0 mismatches.
- Result on those days: every day skipped by the 100-point first-candle filter (NIFTY 103.85–
  156.50, BANK NIFTY 399.80–680.35), so no trades.
