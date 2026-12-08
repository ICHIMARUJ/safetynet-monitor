"""매매별 최대 역행(MAE) · 운 좋은 승리."""
from __future__ import annotations

from monitor.excursion import ExcursionBook, interval_for, is_lucky, shape
from monitor.models import Fill, Position

_n = [0]


def F(side, px, sz, start, ts):
    _n[0] += 1
    return Fill(exchange="bybit", coin="ZEC", tid=str(_n[0]), oid=str(_n[0]), ts=ts, side=side, px=px, sz=sz,
                action="open", position_side="long", start_position=start, closed_pnl=0, fee=0)


def P(upnl, mark=100):
    return Position(exchange="bybit", coin="ZEC", side="long", size=10, entry_px=100, mark_px=mark,
                    notional=10 * mark, upnl=upnl, liq_px=None, margin_mode="cross",
                    leverage_setting=10, margin_used=0)


class Client:
    def __init__(self, rng):
        self.rng, self.calls = rng, []

    def price_range(self, coin, start, end, interval_min=1):
        self.calls.append(interval_min)
        return self.rng


def test_shape_average_and_max_size():
    fills = [F("buy", 100, 10, 0, 1), F("buy", 90, 10, 10, 2), F("sell", 95, 15, 20, 3), F("sell", 99, 5, 5, 4)]
    avg, mx = shape(fills, "long")
    assert avg == 95 and mx == 20


def test_interval_scales_with_duration():
    assert interval_for(10 * 3600_000) == 1 and interval_for(2 * 86_400_000) == 5
    assert interval_for(5 * 86_400_000) == 15 and interval_for(10 * 86_400_000) == 60


def test_estimate_from_prices_and_lucky():
    b = ExcursionBook()
    fills = [F("buy", 100, 10, 0, 1_000)]
    rec = b.record("bybit", "ZEC", "long", 1_000, 50_000, fills, Client((120, 80)), 2_000)
    assert rec["est"] and rec["mae_usd"] == 200 and rec["mae_eq_pct"] == 10 and rec["mfe_usd"] == 200
    assert is_lucky(50, rec, 5) and not is_lucky(-50, rec, 5) and not is_lucky(50, rec, 15)
    assert b.get("bybit", "ZEC", 1_000) is rec


def test_live_record_preferred_over_estimate():
    b = ExcursionBook()
    b.observe([P(-30)], {"bybit": 1_000}, {"bybit"}, 1_000)
    b.observe([P(-120)], {"bybit": 1_000}, {"bybit"}, 2_000)
    b.observe([P(40)], {"bybit": 1_000}, {"bybit"}, 3_000)
    b.observe([], {"bybit": 1_000}, {"bybit"}, 4_000)                 # 청산
    rec = b.record("bybit", "ZEC", "long", 900, 3_500, [F("buy", 100, 10, 0, 900)], Client((110, 80)), 1_000)
    assert rec["est"] is False and rec["mae_usd"] == 120 and rec["mae_eq_pct"] == 12


def test_no_prices_no_live_returns_none():
    b = ExcursionBook()
    assert b.record("bybit", "ZEC", "long", 1, 2, [F("buy", 100, 1, 0, 1)], Client(None), 1_000) is None
