"""Offline checks: python scanner/test_scan.py"""
from datetime import date, datetime

import pandas as pd

import scan


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=scan.IST)


# Thursday during the session, after the close, Friday after the close, and Sunday
assert scan.target_session(date(2026, 12, 24), at(2026, 12, 24, 11)) == date(2026, 12, 24)
assert scan.target_session(date(2026, 12, 23), at(2026, 12, 23, 17)) == date(2026, 12, 24)
assert scan.target_session(date(2026, 12, 18), at(2026, 12, 18, 17)) == date(2026, 12, 21)
assert scan.target_session(date(2026, 12, 18), at(2026, 12, 20, 9)) == date(2026, 12, 21)
# Weekday morning, before Yahoo has today's bar
assert scan.target_session(date(2026, 12, 23), at(2026, 12, 24, 8)) == date(2026, 12, 24)

days = [d.date() for d in pd.bdate_range("2025-01-01", "2026-12-18")]
h = pd.DataFrame({"High": range(101, 101 + len(days)), "Low": range(99, 99 + len(days)),
                  "Close": range(100, 100 + len(days))}, index=days, dtype=float)
h["Close"] += 0.7


def width(a, b):
    x = h[(h.index >= a) & (h.index <= b)]
    hi, lo, c = x.High.max(), x.Low.min(), x.Close.iloc[-1]
    p = (hi + lo + c) / 3
    return round(abs(2 * (p - (hi + lo) / 2)) / p * 100, 2)


s = date(2026, 12, 21)
assert scan.cpr_width(h, "D", s) == width(date(2026, 12, 18), date(2026, 12, 18))
assert scan.cpr_width(h, "W", s) == width(date(2026, 12, 14), date(2026, 12, 18))
assert scan.cpr_width(h, "M", s) == width(date(2026, 11, 1), date(2026, 11, 30))
assert scan.cpr_width(h, "Q", s) == width(date(2026, 7, 1), date(2026, 9, 30))
assert scan.cpr_width(h, "H", s) == width(date(2026, 1, 1), date(2026, 6, 30))
assert scan.cpr_width(h, "Y", s) == width(date(2025, 1, 1), date(2025, 12, 31))
assert scan.cpr_width(h[h.index >= date(2026, 3, 1)], "Y", s) is None

assert scan.rsi(pd.Series(range(50), dtype=float)) == 100.0
assert scan.rsi(pd.Series([1.0] * 50)) == 50.0

# The published base plus the last price must give the same trend and RSI as the full history
import random
random.seed(7)
walk = [500.0]
for _ in range(len(days) - 1):
    walk.append(round(walk[-1] * (1 + random.uniform(-0.03, 0.03)), 2))
w = pd.DataFrame({"High": walk, "Low": walk, "Close": walk}, index=days)
r = scan.build("X", "Y", w, 50_000, s)
c, *emas, up, dn = r["b"]
p = walk[-1]
assert c == walk[-2]
assert r["t"] == [int(p > e + (p - e) * 2 / (n + 1)) for e, n in zip(emas, (20, 50, 100, 200))]
up, dn = (up * 13 + max(p - c, 0)) / 14, (dn * 13 + max(c - p, 0)) / 14
assert abs(r["rsi"] - (100 - 100 / (1 + up / dn))) < 0.06

# Market caps Yahoo leaves out: asked for again, then taken from the last scan, never dropped silently
real_ask, real_old, real_sleep = scan.ask_caps, scan.published_caps, scan.time.sleep
names, calls = [f"S{i}" for i in range(20)], []


def flaky(symbols):
    calls.append(list(symbols))
    return {x: 5.0 for x in symbols if x not in ("S1", "S2") or (x == "S1" and len(calls) == 2)}


scan.ask_caps, scan.published_caps, scan.time.sleep = flaky, lambda: {"S2": 7.0}, lambda _: None
got = scan.fetch_caps(names)
assert calls[1:] == [["S1", "S2"], ["S2"]] and got["S1"] == 5.0 and got["S2"] == 7.0 and len(got) == 20
scan.ask_caps = lambda symbols: {}  # Yahoo down: the scan must fail, not republish old caps
assert scan.fetch_caps(names) == {}
scan.ask_caps, scan.published_caps, scan.time.sleep = real_ask, real_old, real_sleep
print("scanner checks passed")
