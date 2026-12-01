"""Market data for this strategy, from Angel One SmartAPI (historical candles).

  * spot 15m: index (NIFTY 99926000, BANKNIFTY 99926009) or stock cash (-EQ): range, PDH/PDL,
    EMAs, body; for stocks also the VWAP (cash price and volume)
  * index futures 15m (current month): VWAP for indices
  * ATM option 1m on signal days: entry and exits (SL / target / square-off)

Credentials come from environment variables only, never from files:
    ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_MPIN, ANGEL_TOTP_SECRET
Contract tokens come from Angel One's scrip master (margincalculator.angelone.in).
Limit: Angel One serves only contracts that have not expired, so a day can be tested only
when its futures and option contracts are still listed.
Downloads are cached in data/ (gitignored).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import time as _time
import urllib.request
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd

IST = "Asia/Kolkata"
BASE = "https://apiconnect.angelone.in"
SCRIP_MASTER = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
SPOT_TOKEN = {"NIFTY": "99926000", "BANKNIFTY": "99926009"}
SESSION_START, SESSION_END = time(9, 15), time(15, 30)
DATA_DIR = Path(__file__).resolve().parent / "data"
_MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG",
                                       "SEP", "OCT", "NOV", "DEC"], 1)}
INTERVAL = {1: "ONE_MINUTE", 5: "FIVE_MINUTE", 15: "FIFTEEN_MINUTE"}


def _totp(secret: str) -> str:
    key = base64.b32decode(secret.upper().replace(" ", "") + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(_time.time()) // 30), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10 ** 6).zfill(6)


class Angel:
    def __init__(self):
        try:
            self.key = os.environ["ANGEL_API_KEY"]
            client, mpin, secret = (os.environ[k] for k in ("ANGEL_CLIENT_CODE", "ANGEL_MPIN", "ANGEL_TOTP_SECRET"))
        except KeyError as e:
            raise SystemExit(f"Set the environment variable {e.args[0]} (Angel One login).")
        self.jwt = None
        self.jwt = self._post("/rest/auth/angelbroking/user/v1/loginByPassword",
                              {"clientcode": client, "password": mpin, "totp": _totp(secret)})["data"]["jwtToken"]

    def _post(self, path: str, body: dict, tries: int = 6) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json", "X-UserType": "USER",
             "X-SourceID": "WEB", "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1",
             "X-MACAddress": "00:00:00:00:00:00", "X-PrivateKey": self.key}
        if self.jwt:
            h["Authorization"] = f"Bearer {self.jwt}"
        last_err = None
        for k in range(tries):
            try:
                req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers=h)
                with urllib.request.urlopen(req, timeout=30) as r:
                    out = json.loads(r.read().decode())
            except Exception as e:                              # rate limit / network: back off
                last_err = e
                _time.sleep(2.0 * (k + 1))
                continue
            if out.get("status"):
                return out
            if out.get("errorcode") in ("AB1004", "AB2001") and k < tries - 1:
                _time.sleep(2.0 * (k + 1))
                continue
            raise SystemExit(f"Angel One API error {path}: {out.get('message')} ({out.get('errorcode')})")
        raise SystemExit(f"Angel One API: no answer for {path} ({last_err})")

    def candles(self, exchange: str, token: str, minutes: int, start: datetime, end: datetime) -> pd.DataFrame:
        out = self._post("/rest/secure/angelbroking/historical/v1/getCandleData",
                         {"exchange": exchange, "symboltoken": token, "interval": INTERVAL[minutes],
                          "fromdate": start.strftime("%Y-%m-%d %H:%M"), "todate": end.strftime("%Y-%m-%d %H:%M")})
        _time.sleep(0.6)
        df = pd.DataFrame(out.get("data") or [], columns=["Datetime", "Open", "High", "Low", "Close", "Volume"])
        df["Datetime"] = pd.to_datetime(df["Datetime"])
        return df.set_index("Datetime")


def contracts(names: list[str]) -> pd.DataFrame:
    """From the scrip master, for each name: the NSE cash/index token (kind SPOT), and the
    futures (FUT, indices) and options (OPT) contracts: symbol, token, name, kind, expiry,
    strike, type, lot. Indices: NIFTY, BANKNIFTY; any other name is an NSE stock (-EQ)."""
    with urllib.request.urlopen(SCRIP_MASTER, timeout=120) as r:
        rows = json.loads(r.read().decode())
    want = set(names)
    out = [dict(symbol=n, token=t, name=n, kind="SPOT", expiry=None, strike=0, type="IDX", lot=1)
           for n, t in SPOT_TOKEN.items() if n in want]
    for r in rows:
        n = r.get("name")
        if r.get("exch_seg") == "NSE" and r.get("symbol") == f"{n}-EQ" and n in want:
            out.append(dict(symbol=r["symbol"], token=r["token"], name=n, kind="SPOT", expiry=None, strike=0,
                            type="EQ", lot=1))
            continue
        if r.get("exch_seg") != "NFO" or n not in want:
            continue
        kind = {"FUTIDX": "FUT", "OPTIDX": "OPT", "OPTSTK": "OPT"}.get(r.get("instrumenttype"))
        if kind is None:
            continue
        m = re.fullmatch(re.escape(n) + r"(\d{2})([A-Z]{3})(\d{2})(?:[\d.]+(CE|PE)|FUT)", r["symbol"])
        if not m:
            continue
        dd, mon, yy, typ = m.groups()
        out.append(dict(symbol=r["symbol"], token=r["token"], name=n, kind=kind,
                        expiry=date(2000 + int(yy), _MONTHS[mon], int(dd)), strike=float(r["strike"]) / 100,
                        type=typ or "FUT", lot=int(r["lotsize"])))
    return pd.DataFrame(out)


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    t = df.index.time
    return df[(t >= SESSION_START) & (t < SESSION_END)]


def load_cached(name: str) -> pd.DataFrame | None:
    p = DATA_DIR / f"{name}.csv"
    return clean(pd.read_csv(p, index_col=0, parse_dates=True)) if p.exists() else None


def save_cached(name: str, df: pd.DataFrame) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    clean(df).to_csv(DATA_DIR / f"{name}.csv")
