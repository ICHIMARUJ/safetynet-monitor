"""주간 리포트."""
from __future__ import annotations

from monitor.defaults import DEFAULTS, deep_merge
from monitor.models import Fill
from monitor.report import weekly
from monitor.store import Store, Violation

DAY = 86_400_000
NOW = 1_800_000_000_000


def F(ts, side, sz, start, pnl=0.0, oid=None):
    return Fill(exchange="bybit", coin="ZEC", tid=f"{ts}{side}", oid=oid or f"{ts}", ts=ts, side=side, px=100,
                sz=sz, action="open" if start == 0 else "close", position_side="long",
                start_position=start, closed_pnl=pnl, fee=0)


def test_weekly_compares_with_previous_week(tmp_path):
    cfg = deep_merge(DEFAULTS, {})
    st = Store(tmp_path / "t.db")
    st.add_fills([F(NOW - 10 * DAY, "buy", 1, 0), F(NOW - 10 * DAY + 3600_000, "sell", 1, 1, pnl=-50),
                  F(NOW - 2 * DAY, "buy", 1, 0), F(NOW - 2 * DAY + 3600_000, "sell", 1, 1, pnl=300)])
    st.add_violation(Violation(rule="no_stop", message="m", penalty=5, ts=NOW - 2 * DAY + 600_000,
                               exchange="bybit", coin="ZEC", dedupe_key="a"))
    st.set_kv("exc_done", {f"bybit:ZEC:{NOW - 2 * DAY}": {"mae_usd": 900, "mae_eq_pct": 9.0, "est": False}})
    r = weekly(cfg, st, NOW)
    assert r["trades"]["n"] == 1 and r["trades"]["pnl"] == 300
    assert r["grades"]["dist"]["B"] == 1 and r["prev_grades"]["dist"]["A"] == 1
    assert r["lucky_n"] == 1 and r["scariest"]["mae"]["mae_eq_pct"] == 9.0
    assert r["mistakes"]["kinds"][0]["label"] == "손절 미설정" and r["mistakes"]["kinds"][0]["pnl"] == 300
    assert any("나빠짐" in x for x in r["lines"]) and any("운 좋은 승리 1건" in x for x in r["lines"])
    st.close()
