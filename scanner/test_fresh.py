"""Offline checks of the fresh signals: python scanner/test_fresh.py"""
import random
from datetime import date, datetime

import pandas as pd

import fresh


def slow_ema(values, n):
    out = [values[0]]
    for v in values[1:]:
        out.append(v * 2 / (n + 1) + out[-1] * (1 - 2 / (n + 1)))
    return out


def slow_cross(values, fast, slow):
    return [1 if a > b else -1 if a < b else 0 for a, b in zip(slow_ema(values, fast), slow_ema(values, slow))]


def slow_supertrend(H, L, C, n=10, mult=3):
    """Line by line from the Pine script most charts use, kept separate from the scanner's version."""
    N = len(C)
    TR = [H[0] - L[0]] + [max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1])) for i in range(1, N)]
    ATR = [None] * N
    ATR[n - 1] = sum(TR[:n]) / n
    for i in range(n, N):
        ATR[i] = (TR[i] + (n - 1) * ATR[i - 1]) / n
    up, dn, trend = [None] * N, [None] * N, [1] * N
    for i in range(n - 1, N):
        basic_up, basic_dn = (H[i] + L[i]) / 2 - mult * ATR[i], (H[i] + L[i]) / 2 + mult * ATR[i]
        up1 = up[i - 1] if up[i - 1] is not None else basic_up
        dn1 = dn[i - 1] if dn[i - 1] is not None else basic_dn
        up[i] = max(basic_up, up1) if C[i - 1] > up1 else basic_up
        dn[i] = min(basic_dn, dn1) if C[i - 1] < dn1 else basic_dn
        was = trend[i - 1]
        trend[i] = 1 if was == -1 and C[i] > dn1 else -1 if was == 1 and C[i] < up1 else was
    return trend


def check(bars):
    """Both versions must agree on every candle. The first ones are skipped while averages settle."""
    H, L, C = (bars[c].tolist() for c in ("High", "Low", "Close"))
    for a, b in ((9, 21), (50, 200)):
        got = fresh.ema_state(bars["Close"], a, b)
        if got is not None:
            assert all(x == y for x, y in zip(got.tolist()[1:], slow_cross(C, a, b)[1:]) if y), (a, b)
    got = fresh.supertrend(bars)
    if got is not None:
        assert got.tolist() == slow_supertrend(H, L, C)


def walk(n, seed):
    random.seed(seed)
    c, rows = 500.0, []
    for _ in range(n):
        o, c = c, c * (1 + random.uniform(-0.03, 0.03))
        rows.append((max(o, c) * 1.004, min(o, c) * 0.996, c))
    return pd.DataFrame(rows, columns=["High", "Low", "Close"])


def main():
    for seed in range(20):
        check(walk(700, seed))
    assert fresh.ema_state(walk(210, 1)["Close"], 50, 200) is None and fresh.supertrend(walk(30, 1)) is None

    # Seven hourly candles make 1, 2 and 4 hour candles that start at 9:15 and stop at 3:30
    hours = pd.DatetimeIndex([f"2026-12-29 {h:02}:15" for h in range(9, 16)])
    h = pd.DataFrame({"High": [5, 9, 6, 7, 8, 4, 3], "Low": [3, 4, 2, 5, 6, 1, 2], "Close": [4, 5, 3, 6, 7, 2, 2.5]}, index=hours)
    late = datetime(2026, 12, 29, 17, tzinfo=scan_tz())
    two, four = fresh.hour_candles(h, 2, late), fresh.hour_candles(h, 4, late)
    assert [t.strftime("%H%M") for t in two.index] == ["1115", "1315", "1515", "1530"]
    assert [t.strftime("%H%M") for t in four.index] == ["1315", "1530"]
    assert four.values.tolist() == [[9, 2, 6], [8, 1, 2.5]]
    # A candle that is still moving is left out
    assert len(fresh.hour_candles(h, 1, datetime(2026, 12, 29, 9, 47, tzinfo=scan_tz()))) == 0
    assert len(fresh.hour_candles(h, 1, datetime(2026, 12, 29, 11, 30, tzinfo=scan_tz()))) == 2

    # Weeks and months end at the last session before the one being prepared for
    days = [d.date() for d in pd.bdate_range("2026-10-01", "2026-12-30") if d.date() != date(2026, 12, 25)]
    d = pd.DataFrame({"High": 2.0, "Low": 1.0, "Close": range(len(days))}, index=days)
    assert fresh.day_candles(d, "1W", date(2026, 12, 31)).index[-1] == date(2026, 12, 24)
    assert fresh.day_candles(d, "1M", date(2026, 12, 31)).index.tolist() == [date(2026, 10, 30), date(2026, 11, 30)]
    assert fresh.day_candles(d, "1M", date(2027, 1, 1)).index[-1] == date(2026, 12, 30)
    assert fresh.day_candles(d, "1D", date(2026, 12, 30)).index[-1] == date(2026, 12, 29)  # today isn't finished
    assert fresh.day_candles(d, "1D", date(2026, 12, 31)).index[-1] == date(2026, 12, 30)

    # Fresh or not
    S = lambda v, idx: pd.Series(v, index=idx)
    assert fresh.code(S([1, 1, -1], days[:3]), "1D") == -2 and fresh.code(S([1, -1, -1], days[:3]), "1D") == -1
    assert fresh.code(S([1, 1, 1], days[:3]), "1D") == 1 and fresh.code(None, "1D") == 0
    t = [datetime(2026, 12, 28, 15, 30), datetime(2026, 12, 29, 11, 15), datetime(2026, 12, 29, 13, 15)]
    assert fresh.code(S([-1, 1, 1], t), "2h") == 1115       # turned today, still up
    assert fresh.code(S([-1, 1, -1], t), "2h") == -1315     # turned back, so the later turn counts
    assert fresh.code(S([1, 1, 1], t), "2h") == 1

    # Old hourly prices from before a 1:1 bonus are halved; a normal closing-auction gap is left alone
    raw = pd.DataFrame({"High": [200.0, 101], "Low": [198.0, 99], "Close": [200.0, 100]},
                       index=pd.DatetimeIndex(["2026-12-28 09:45", "2026-12-29 09:45"], tz="UTC"))
    daily = pd.DataFrame({"Close": [100.0, 103.0]}, index=[date(2026, 12, 28), date(2026, 12, 29)])
    assert fresh.clean_hours(raw, daily)["Close"].tolist() == [100, 100]

    # A stock that stopped trading gets no signal rather than an old one
    flat = {f: walk(300, 3).set_axis(pd.bdate_range("2025-01-01", periods=300)) for f in fresh.FRAMES}
    now = {f: b.index[-1] for f, b in flat.items()}
    assert all(fresh.signals(flat, now)["E"])
    assert fresh.signals(flat, {f: pd.Timestamp("2026-12-30") for f in now})["S"] == [0] * 6
    print("fresh signal checks passed")


def scan_tz():
    import scan
    return scan.IST


if __name__ == "__main__":
    main()
