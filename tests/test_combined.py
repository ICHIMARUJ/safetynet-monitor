"""같은 코인을 두 거래소에 나눠 든 경우의 합산 + 최악의 경우 손실."""
from __future__ import annotations

from monitor.models import AccountSnapshot, Position, combined_positions
from monitor.rules import worst_case


def P(exch, coin, side="long", size=10, entry=100, mark=100, liq=None):
    return Position(exchange=exch, coin=coin, side=side, size=size, entry_px=entry, mark_px=mark,
                    notional=size * mark, upnl=(mark - entry) * size, liq_px=liq, margin_mode="cross",
                    leverage_setting=10, margin_used=0)


def S(exch, eq, *ps):
    return AccountSnapshot(exchange=exch, ts=0, equity=eq, positions=list(ps), orders=[])


def test_combined_only_when_two_exchanges():
    g = combined_positions([S("bybit", 1000, P("bybit", "ZEC"), P("bybit", "BTC")),
                            S("hyperliquid", 500, P("hyperliquid", "ZEC", mark=110), P("hyperliquid", "xyz:SKHX"))])
    assert len(g) == 1
    z = g[0]
    assert z["coin"] == "ZEC" and z["exchanges"] == ["bybit", "hyperliquid"]
    assert z["notional"] == 2100 and z["upnl"] == 100 and z["equity"] == 1500 and z["leverage"] == 1.4


def test_worst_case_order_stop_then_plan_then_liq():
    p = P("bybit", "ZEC", liq=80)
    assert worst_case(p, 95, 90, 1000) == (50, 5.0, "stop", 95)
    assert worst_case(p, None, 90, 1000) == (100, 10.0, "plan", 90)
    assert worst_case(p, None, None, 1000) == (200, 20.0, "liq", 80)
    assert worst_case(P("bybit", "ZEC"), None, None, 1000) is None
    assert worst_case(P("bybit", "ZEC", side="short", liq=130), None, None, 1000)[0] == 300
