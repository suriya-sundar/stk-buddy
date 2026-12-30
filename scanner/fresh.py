"""Trend signals on six timeframes, and whether each one has just turned.

Hour, week and month candles are worked out from Yahoo's hourly and daily prices, starting at
9:15 like Indian charts. Only finished candles count, so a signal can't vanish as a candle moves.

Fresh means the turn happened on the latest finished candle for day, week and month, and during
the latest trading day for the hourly timeframes, with the trend still that way at the last candle.
"""
from datetime import datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

FRAMES = ["1h", "2h", "4h", "1D", "1W", "1M"]
HOURS = {"1h": 1, "2h": 2, "4h": 4}
OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30   # minutes after midnight; the closing auction comes later
SETTLE = 5                                # minutes allowed for the last prices to arrive
AGG = {"High": "max", "Low": "min", "Close": "last"}


def ema(close, n):
    return close.ewm(span=n, adjust=False).mean()


def ema_state(close, fast, slow):
    """+1 / -1 per candle: fast EMA above or below the slow one. None without enough history."""
    if len(close) < slow * 1.1:
        return None
    return sign(ema(close, fast) - ema(close, slow))


def sign(gap):
    return np.sign(gap).replace(0, np.nan).ffill().fillna(1).astype(int)  # exactly equal keeps the earlier side


def supertrend(bars, n=10, mult=3.0):
    """+1 / -1 per candle, the usual Supertrend 10, 3 with Wilder's average true range."""
    if len(bars) < n * 4:
        return None
    hi, lo, cl = (bars[c].tolist() for c in ("High", "Low", "Close"))
    out, atr, up, dn, trend, total = [], None, None, None, 1, 0.0
    for i in range(len(cl)):
        tr = hi[i] - lo[i] if i == 0 else max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1]))
        if i < n:
            total += tr
            if i < n - 1:
                out.append(trend)
                continue
            atr = total / n
        else:
            atr = (atr * (n - 1) + tr) / n
        mid = (hi[i] + lo[i]) / 2
        low_band, high_band = mid - mult * atr, mid + mult * atr
        if up is not None:
            if cl[i - 1] > up:
                low_band = max(low_band, up)
            if cl[i - 1] < dn:
                high_band = min(high_band, dn)
            if trend == -1 and cl[i] > dn:
                trend = 1
            elif trend == 1 and cl[i] < up:
                trend = -1
        up, dn = low_band, high_band
        out.append(trend)
    return pd.Series(out, index=bars.index)


def clean_hours(raw, daily):
    """Hourly candles in Indian time. Days that miss a later split or bonus are scaled to match daily prices."""
    h = raw[["High", "Low", "Close"]].dropna()
    if h.empty:
        return h
    h = h.set_axis(h.index.tz_convert("Asia/Kolkata").tz_localize(None))
    day = pd.Series(h.index.date, index=h.index)
    ratio = daily["Close"] / h["Close"].groupby(day.values).last()
    ratio = ratio.where((ratio - 1).abs() > 0.05, 1.0).fillna(1.0)
    return h.mul(day.map(ratio).fillna(1.0), axis=0)


def hour_candles(h, hours, now):
    """Candles of 1, 2 or 4 hours, indexed by the time each one closed."""
    if h.empty:
        return h
    size = 60 * hours
    m = h.index.hour * 60 + h.index.minute
    end = OPEN + (m - OPEN) // size * size + size
    end = np.where(m < CLOSE, np.minimum(end, CLOSE), end)
    ends = h.index.normalize() + pd.to_timedelta(end, unit="min")
    out = h.groupby(ends).agg(AGG)
    return out[out.index <= now.replace(tzinfo=None) - timedelta(minutes=SETTLE)]


def day_candles(daily, frame, session):
    """Finished day, week or month candles before the session being prepared for, indexed by last date."""
    if frame == "1D":
        return daily[[d < session for d in daily.index]]
    keys = pd.DatetimeIndex(daily.index).to_period(frame[1])  # weeks run Monday to Sunday
    keep = keys < pd.Timestamp(session).to_period(frame[1])
    daily, keys = daily[keep], keys[keep]
    out = daily.groupby(keys).agg(AGG)
    return out.set_axis(pd.Series(daily.index, index=keys).groupby(level=0).last().tolist())


def candles(daily, hourly, session, now):
    return {f: hour_candles(hourly, HOURS[f], now) if f in HOURS else day_candles(daily, f, session) for f in FRAMES}


def code(state, frame):
    """0 unknown, 1 / -1 up or down, and when fresh: 2 / -2, or the closing time as 1315 / -1315."""
    if state is None or state.empty:
        return 0
    now = int(state.iloc[-1])
    turned = state.index[state.ne(state.shift()).values][-1]
    if turned == state.index[0]:
        return now
    if frame in HOURS:
        fresh = turned.date() == state.index[-1].date()
        return now * (turned.hour * 100 + turned.minute) if fresh else now
    return now * 2 if turned == state.index[-1] else now


def signals(bars, latest):
    """{"E": 9/21 EMA, "S": Supertrend, "G": 50/200 EMA}, one code per timeframe.
    A stock whose candles stop before everyone else's gets 0 rather than an old signal."""
    out = {"E": [], "S": [], "G": []}
    for f in FRAMES:
        b = bars[f]
        ok = not b.empty and period(b.index[-1], f) == period(latest[f], f)
        out["E"].append(code(ema_state(b["Close"], 9, 21), f) if ok else 0)
        out["S"].append(code(supertrend(b), f) if ok else 0)
        out["G"].append(code(ema_state(b["Close"], 50, 200), f) if ok else 0)
    return out


def period(t, frame):
    if frame in HOURS:
        return t.date()
    return tuple(t.isocalendar())[:2] if frame == "1W" else (t.year, t.month) if frame == "1M" else t
