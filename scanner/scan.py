"""Nifty 500 scanner: writes data/market_data.json for the Android app.

Exits with an error, leaving the previous file untouched, if too little data came back.
"""
import io
import json
import math
import os
import sys
import time
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf
from yfinance.data import YfData

import fresh

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "market_data.json"
LIST_CACHE = ROOT / "data" / "nifty500.csv"
CAP_CACHE = ROOT / "data" / "caps.json"   # last known market cap of every stock, in crores
NSE_LIST = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"

IST = timezone(timedelta(hours=5, minutes=30))
SESSION_DONE = dtime(15, 45)   # 15:30 close plus a little settling time
CHUNK = 50
YEARS = 20                     # a monthly 200 EMA needs about 17
MIN_BARS = 200                 # needed for a meaningful 200 EMA
MIN_CAP_CR = 10_000
MIN_COVERAGE = 0.85            # share of the index that must have price data
MIN_HOURLY = 0.5               # below this the hourly signals are left out, never the whole scan

# Trading themes that NSE has no industry for. Everything else uses NSE's own industry.
THEMES = {
    "Railway": {"IRCTC", "IRFC", "RVNL", "CONCOR", "RAILTEL", "RITES", "IRCON",
                "TITAGARH", "JWL", "TEXRAIL"},
    "Defence": {"HAL", "BEL", "BDL", "MAZDOCK", "COCHINSHIP", "GRSE", "DATAPATTNS",
                "BEML", "ZENTEC", "MTARTECH", "ASTRAMICRO"},
}

PERIODS = {
    "D": lambda d: (d.year, d.month, d.day),
    "W": lambda d: tuple(d.isocalendar())[:2],
    "M": lambda d: (d.year, d.month),
    "Q": lambda d: (d.year, (d.month - 1) // 3),
    "H": lambda d: (d.year, (d.month - 1) // 6),
    "Y": lambda d: (d.year,),
}


def load_index():
    """Symbol -> sector. Falls back to the last good copy if NSE refuses the request."""
    try:
        r = requests.get(NSE_LIST, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        if len(df) < 400 or not {"Symbol", "Industry"} <= set(df.columns):
            raise ValueError("unexpected index file")
        LIST_CACHE.write_text(r.text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    except Exception as e:
        print(f"NSE list unavailable ({e}); using saved copy")
        df = pd.read_csv(LIST_CACHE)
    out = {}
    for sym, ind in zip(df["Symbol"], df["Industry"]):
        sym = str(sym).strip()
        if sym.startswith("DUMMY"):
            continue
        theme = next((t for t, s in THEMES.items() if sym in s), None)
        out[sym] = theme or str(ind).strip()
    return out


def fetch_prices(symbols, **span):
    """Symbol -> price frame. Prices are split-adjusted, not dividend-adjusted, like charts."""
    got = {}
    for attempt in range(3):
        todo = [s for s in symbols if s not in got]
        if not todo:
            break
        if attempt:
            if attempt == 2 and len(todo) < 0.02 * len(symbols):
                break  # a few symbols Yahoo simply doesn't have
            print(f"Retrying {len(todo)} symbols")
            time.sleep(5 if len(todo) < 0.02 * len(symbols) else 20 * attempt)
        for i in range(0, len(todo), CHUNK):
            part = todo[i:i + CHUNK]
            try:
                df = yf.download([s + ".NS" for s in part], group_by="ticker", **span,
                                 auto_adjust=False, progress=False, threads=8)
            except Exception as e:
                print(f"Price batch failed: {e}")
                continue
            have = set(df.columns.get_level_values(0))
            for s in part:
                if s + ".NS" in have:
                    h = df[s + ".NS"][["High", "Low", "Close"]].dropna()
                    if not h.empty:
                        got[s] = h
            print(f"Prices, {span.get('interval', 'daily')}: {len(got)}/{len(symbols)}", flush=True)
            time.sleep(1)
    return got


def known_caps():
    try:
        return json.loads(CAP_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember_caps(caps):
    text = json.dumps({s: round(c) for s, c in sorted(caps.items())}, indent=0)
    CAP_CACHE.write_text(text + "\n", encoding="utf-8", newline="\n")


def fetch_caps(symbols):
    """Symbol -> market cap in crores. Yahoo sometimes leaves a few out, even large companies,
    so ask again for those, then use the last known value: caps change little from day to day."""
    caps = ask_caps(symbols)
    for pause in (3, 8):
        missing = [s for s in symbols if s not in caps]
        if not missing:
            return caps
        print(f"Asking again for {len(missing)} market caps")
        time.sleep(pause)
        caps.update(ask_caps(missing))
    if len(caps) >= MIN_COVERAGE * len(symbols):
        old = known_caps()
        reused = [s for s in symbols if s not in caps and s in old]
        caps.update({s: old[s] for s in reused})
        if reused:
            print(f"Using the last known market cap for {', '.join(reused)}")
    return caps


def ask_caps(symbols):
    """One pass over Yahoo's quotes, many symbols per request."""
    caps = {}
    for i in range(0, len(symbols), CHUNK):
        part = [s + ".NS" for s in symbols[i:i + CHUNK]]
        for attempt in range(3):
            try:
                res = YfData().get_raw_json(QUOTE_URL, params={"symbols": ",".join(part)})
                for q in res["quoteResponse"]["result"]:
                    if q.get("marketCap"):
                        caps[q["symbol"].removesuffix(".NS")] = q["marketCap"] / 1e7
                break
            except Exception as e:
                print(f"Market cap batch failed: {e}")
                time.sleep(5 * (attempt + 1))
    return caps


def target_session(last_bar, now):
    """The session a trader is preparing for: today until the close, then the next weekday."""
    if last_bar == now.date() and now.time() < SESSION_DONE:
        return last_bar
    d = max(last_bar + timedelta(days=1), now.date())
    if d == now.date() and now.time() >= SESSION_DONE:
        d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def cpr_width(hist, period, session):
    """CPR width % from the last completed period before the one containing `session`."""
    key = PERIODS[period]
    current = key(session)
    keys = [key(d) for d in hist.index]
    past = [k for k in keys if k < current]
    if not past:
        return None
    rows = hist[[k == past[-1] for k in keys]]
    h, l, c = rows["High"].max(), rows["Low"].min(), rows["Close"].iloc[-1]
    pivot = (h + l + c) / 3
    bc = (h + l) / 2
    tc = 2 * pivot - bc
    return round(abs(tc - bc) / pivot * 100, 2)


def rsi_averages(close, n=14):
    """Wilder's average gain and loss, seeded with a simple average as charting tools do."""
    d = close.diff().dropna().tolist()
    if len(d) < n:
        return None
    up = sum(max(x, 0) for x in d[:n]) / n
    dn = sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]:
        up = (up * (n - 1) + max(x, 0)) / n
        dn = (dn * (n - 1) + max(-x, 0)) / n
    return up, dn


def rsi(close):
    avg = rsi_averages(close)
    if avg is None:
        return None
    up, dn = avg
    if dn == 0:
        return 100.0 if up else 50.0
    return round(100 - 100 / (1 + up / dn), 1)


def tier(cap):
    return "Large" if cap > 100_000 else "Mid" if cap > 50_000 else "Low"


def build(sym, sector, hist, cap, session, turns):
    recent = hist.iloc[-600:]  # over two years, enough for a yearly CPR
    close = hist["Close"]
    p = float(close.iloc[-1])
    emas = [close.ewm(span=n, adjust=False).mean() for n in (20, 50, 100, 200)]
    return {
        "s": sym,
        "sec": sector,
        "p": round(p, 2),
        "chg": round((p / float(close.iloc[-2]) - 1) * 100, 2),
        "cap": round(cap),
        "cat": tier(cap),
        "t": [int(p > e.iloc[-1]) for e in emas],
        "rsi": rsi(close),
        "cw": {k: cpr_width(recent, k, session) for k in PERIODS},
        # Where things stood one bar earlier: close, the four EMAs, RSI average gain and loss.
        # The app adds a live price to this to update the trend and RSI between scans.
        "b": [round(float(v), 4) for v in
              (close.iloc[-2], *(e.iloc[-2] for e in emas), *rsi_averages(close.iloc[:-1]))],
        "f": turns,
    }


def main():
    now = datetime.now(IST)
    index = load_index()
    symbols = list(index)
    prices = fetch_prices(symbols, start=(now.date() - timedelta(days=YEARS * 365)).isoformat())
    if len(prices) < MIN_COVERAGE * len(symbols):
        sys.exit(f"Only {len(prices)}/{len(symbols)} symbols have prices; keeping the old data")

    for h in prices.values():
        h.index = [ts.date() for ts in h.index]
    last_bar = max(h.index[-1] for h in prices.values())
    session = target_session(last_bar, now)

    caps = fetch_caps(list(prices))
    if len(caps) < MIN_COVERAGE * len(prices):
        sys.exit(f"Only {len(caps)}/{len(prices)} market caps found; keeping the old data")

    remember_caps({**known_caps(), **caps})

    # Yahoo keeps 730 days of hourly prices, and refuses newer listings if asked for all of it
    raw = fetch_prices(list(prices), interval="1h", start=(now.date() - timedelta(days=720)).isoformat())
    if len(raw) < MIN_HOURLY * len(prices):
        print(f"Only {len(raw)} symbols have hourly prices; leaving out the hourly signals")
        raw = {}
    none = pd.DataFrame(columns=["High", "Low", "Close"], index=pd.DatetimeIndex([]), dtype=float)
    bars = {s: fresh.candles(h, fresh.clean_hours(raw[s], h) if s in raw else none, session, now)
            for s, h in prices.items()}
    latest = {f: max((b[f].index[-1] for b in bars.values() if len(b[f])), default=None) for f in fresh.FRAMES}

    stocks, skipped = [], {"no price": [s for s in symbols if s not in prices],
                           "stale price": [], "short history": [], "no market cap": [], "small cap": []}
    for s, h in prices.items():
        cap = caps.get(s)
        if (last_bar - h.index[-1]).days > 7:
            skipped["stale price"].append(s)
        elif len(h) < MIN_BARS:
            skipped["short history"].append(s)
        elif not cap or not math.isfinite(cap):
            skipped["no market cap"].append(s)
        elif cap <= MIN_CAP_CR:
            skipped["small cap"].append(s)
        else:
            stocks.append(build(s, index[s], h, cap, session, fresh.signals(bars[s], latest)))
    stocks.sort(key=lambda x: x["s"])

    payload = {
        "v": 1,
        "updated": now.isoformat(timespec="seconds"),
        "price_date": last_bar.isoformat(),
        "session": session.isoformat(),
        "candles": [latest[f] and latest[f].isoformat() for f in fresh.FRAMES],  # last finished one of each
        "stocks": stocks,
    }
    text = json.dumps(payload, separators=(",", ":"), allow_nan=False)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, OUT)

    for i, f in enumerate(fresh.FRAMES):
        n = {k: [sum(x["f"][k][i] > 1 for x in stocks), sum(x["f"][k][i] < -1 for x in stocks),
                 sum(x["f"][k][i] == 0 for x in stocks)] for k in "ESG"}
        print(f"Fresh on {f}, candle {latest[f]}: up/down/unknown 9-21 {n['E']}, Supertrend {n['S']}, 50-200 {n['G']}")
    for why, names in skipped.items():
        print(f"Skipped, {why}: {len(names)} {', '.join(names[:12])}")
    print(f"Wrote {len(stocks)} stocks, prices {last_bar}, CPR for {session}, {len(text) // 1024} KB")


if __name__ == "__main__":
    main()
