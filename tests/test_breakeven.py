"""본전 복귀 알림 테스트 (롱·숏)."""
from __future__ import annotations

from monitor.breakeven import BreakevenWatch
from monitor.defaults import DEFAULTS, deep_merge
from monitor.models import Position


def P(side, entry, mark, exch="bybit", coin="ZEC", size=10):
    upnl = (mark - entry) * size * (1 if side == "long" else -1)
    return Position(exchange=exch, coin=coin, side=side, size=size, entry_px=entry, mark_px=mark,
                    notional=size * mark, upnl=upnl, liq_px=None, margin_mode="cross",
                    leverage_setting=10, margin_used=0)


def W(**be):
    """기본은 쿨다운 없음 (규칙 자체를 확인). 쿨다운·묶음은 따로 테스트."""
    return BreakevenWatch(deep_merge(DEFAULTS, {"rules": {"breakeven": {"cooldown_min": 0, **be}}}))


def test_long_loss_then_back_to_entry():
    w = W()
    assert w.update([P("long", 100, 99.5)]) == []          # -0.5% : 아직 손실 구간 아님
    assert w.update([P("long", 100, 98.8)]) == []          # -1.2% : 손실 구간 진입(무장)
    assert w.update([P("long", 100, 98.0)]) == []          # 더 내려감 (최악 -2%)
    ev = w.update([P("long", 100, 99.96)])                  # 평단 -0.04% 이내 → 알림
    assert len(ev) == 1 and ev[0].side == "long" and ev[0].worst_pct == 2.0 and ev[0].worst_upnl == -20
    assert w.update([P("long", 100, 100.5)]) == []          # 한 번만
    assert w.update([P("long", 100, 99.95)]) == []          # 본전 근처 왕복은 알림 없음


def test_short_loss_then_back_and_rearm():
    w = W()
    w.update([P("short", 700, 712)])                        # 숏 -1.7% (가격 상승)
    ev = w.update([P("short", 700, 700.2)])                 # 평단 +0.03% → 알림
    assert len(ev) == 1 and ev[0].side == "short"
    w.update([P("short", 700, 710)])                        # 다시 -1.4% → 재무장
    assert len(w.update([P("short", 700, 699)])) == 1


def test_averaging_uses_new_entry():
    w = W()
    w.update([P("long", 100, 97)])                          # -3% 무장
    assert w.update([P("long", 98.5, 98.0)]) == []          # 물타기로 평단 98.5, 아직 아래
    ev = w.update([P("long", 98.5, 98.5)])                  # 새 평단 복귀 시 알림
    assert len(ev) == 1 and ev[0].origin == "loss"


def test_long_profit_then_back_to_entry():
    w = W()
    assert w.update([P("long", 100, 100.5)]) == []         # +0.5% : 아직 이익 구간 아님
    assert w.update([P("long", 100, 100.5)]) == [] and w.update([P("long", 100, 100.02)]) == []  # 무장 전 본전 → 없음
    w.update([P("long", 100, 101.2)])                       # +1.2% 무장
    w.update([P("long", 100, 103)])                         # 최고 +3%
    ev = w.update([P("long", 100, 100.04)])                 # 평단 +0.04% 이내 → 알림
    assert len(ev) == 1 and ev[0].origin == "profit" and ev[0].worst_pct == 3.0 and ev[0].worst_upnl == 30
    assert w.update([P("long", 100, 99.5)]) == []           # 한 번만
    assert w.update([P("long", 100, 100.03)]) == []


def test_short_profit_then_back_and_gap_through_entry():
    w = W()
    w.update([P("short", 700, 690)])                        # 숏 +1.4% (가격 하락)
    ev = w.update([P("short", 700, 699.8)])
    assert len(ev) == 1 and ev[0].origin == "profit" and ev[0].side == "short"
    w.update([P("short", 700, 680)])                        # 다시 이익 구간 → 재무장
    ev = w.update([P("short", 700, 712)])                   # 한 번에 손실 구간까지 급등 → 이익→본전 알림
    assert [e.origin for e in ev] == ["profit"]
    ev = w.update([P("short", 700, 700)])                   # 손실 → 본전
    assert [e.origin for e in ev] == ["loss"]


def test_no_double_alert_when_both_armed_at_entry():
    w = W()
    w.update([P("long", 100, 102)])                         # 이익 무장
    w.update([P("long", 100, 98)])                          # 급락: 이익→본전 알림 + 손실 무장
    w.update([P("long", 100, 102)])                         # 급등: 손실→본전 알림 + 이익 재무장
    ev = w.update([P("long", 100, 100)])                    # 정확히 평단 → 한 번만
    assert len(ev) == 1
    assert w.update([P("long", 100, 100)]) == []


def test_profit_alert_can_be_turned_off_and_old_state_upgrades():
    w = W(from_profit=False)
    w.update([P("long", 100, 105)])
    assert w.update([P("long", 100, 100)]) == []
    old = {"bybit:ZEC:long": {"armed": True, "worst": 2.0, "worst_upnl": -20}}   # 1.0.2 저장 상태
    w = BreakevenWatch(deep_merge(DEFAULTS, {"rules": {"breakeven": {"cooldown_min": 0}}}), old)
    ev = w.update([P("long", 100, 100)])
    assert len(ev) == 1 and ev[0].origin == "loss" and w.state["bybit:ZEC:long"]["p_armed"] is False


def test_state_kept_when_exchange_poll_fails_and_cleared_when_closed():
    w = W()
    w.update([P("long", 100, 98)], {"bybit"})
    w.update([], {"hyperliquid"})                            # bybit 조회 실패 → 상태 유지
    assert w.state["bybit:ZEC:long"]["armed"]
    w.update([], {"bybit"})                                  # bybit 조회 성공, 포지션 없음 → 삭제
    assert {k for k in w.state if not k.startswith("_")} == set()


def test_disabled():
    w = BreakevenWatch(deep_merge(DEFAULTS, {"rules": {"breakeven": {"enabled": False}}}))
    w.update([P("long", 100, 90)])
    assert w.update([P("long", 100, 100)]) == []


H = 3_600_000


def test_cooldown_merges_exchanges_and_counts_returns():
    w = W(cooldown_min=180)
    t = 1_000 * H
    w.update([P("long", 833, 820), P("long", 826, 815, exch="hyperliquid")], now_ms=t)
    ev = w.update([P("long", 833, 833), P("long", 826, 826, exch="hyperliquid")], now_ms=t + 60_000)
    assert len(ev) == 1 and ev[0].exchanges == ["bybit", "hyperliquid"] and ev[0].count_today == 1
    w.update([P("long", 833, 820)], now_ms=t + H)                         # 1시간 뒤 다시 손실 구간
    assert w.update([P("long", 833, 833)], now_ms=t + H + 60_000) == []   # 쿨다운 → 생략
    w.update([P("long", 833, 820)], now_ms=t + 3 * H)
    ev = w.update([P("long", 833, 833)], now_ms=t + 3 * H + 120_000)      # 3시간 지남 → 알림
    assert len(ev) == 1 and ev[0].count_today == 3 and ev[0].exchanges == ["bybit"]


def test_cooldown_is_per_origin_and_hip3_coin_name():
    w = W(cooldown_min=180)
    t = 1_000 * H
    w.update([P("long", 100, 98, exch="hyperliquid", coin="xyz:SKHX")], now_ms=t)
    assert len(w.update([P("long", 100, 100, exch="hyperliquid", coin="xyz:SKHX")], now_ms=t + 1)) == 1
    w.update([P("long", 100, 102, exch="hyperliquid", coin="xyz:SKHX")], now_ms=t + 2)
    ev = w.update([P("long", 100, 100, exch="hyperliquid", coin="xyz:SKHX")], now_ms=t + 3)
    assert len(ev) == 1 and ev[0].origin == "profit"                      # 종류가 다르면 따로
