"""매매별 최대 역행(MAE)과 '운 좋은 승리' 판정.

MAE = 그 매매 중 평단 대비 가장 불리했던 순간의 미실현 손실.
  - 실시간: 감시 중 15초마다 본 미실현 손익의 최저값 (정확)
  - 추정: 감시 기록이 없는 매매는 그 기간 시세 최고·최저가 × 최대 보유 수량으로 계산 (조금 크게 나올 수 있음)
자본 대비 % 는 그 거래소의 자본 기준. 추정치는 계산 시점의 자본을 쓴다.

운 좋은 승리 = 수익으로 끝났지만 중간에 자본의 lucky_mae_pct % 이상 잃을 뻔한 매매.
결과만 보면 잘한 매매처럼 보이지만, 같은 방식이 반복되면 언젠가 큰 손실이 된다.
"""
from __future__ import annotations

from typing import Any, Optional

from monitor.models import Fill, Position

KEEP = 1000                       # 저장하는 매매 수
INTERVALS = (1, 5, 15, 60, 240)   # 분봉 단위 (거래소 공통으로 쓰는 것만)
MAX_BARS = 900                    # 한 번 조회에 받을 봉 수 상한 (Bybit 1000)


def trade_key(exchange: str, coin: str, start_ts: int) -> str:
    return f"{exchange}:{coin}:{start_ts}"


def interval_for(span_ms: int) -> int:
    for m in INTERVALS:
        if span_ms / (m * 60_000) <= MAX_BARS:
            return m
    return INTERVALS[-1]


def _signed(f: Fill) -> float:
    return f.sz if f.side == "buy" else -f.sz


def shape(fills: list[Fill], side: str) -> tuple[float, float]:
    """거래의 (평단, 최대 보유 수량). 같은 방향으로 늘릴 때만 평단이 바뀐다."""
    sign = 1 if side == "long" else -1
    avg, mx = 0.0, 0.0
    for f in sorted(fills, key=lambda f: (f.ts, f.tid)):
        p0 = f.start_position * sign
        p1 = p0 + _signed(f) * sign
        if (p1 > 0 and p0 <= 0) or (avg == 0 and p1 > 0):   # 새로 열거나 방향 전환 (기록 전 포지션 포함)
            avg = f.px
        elif p1 > p0 > 0:                            # 같은 방향 추가
            avg = (avg * p0 + f.px * (p1 - p0)) / p1
        mx = max(mx, p1)
    return avg, mx


def estimate(side: str, avg: float, size: float, hi: float, lo: float, equity: float) -> dict[str, Any]:
    worst = lo if side == "long" else hi
    best = hi if side == "long" else lo
    sign = 1 if side == "long" else -1
    mae = max(0.0, (avg - worst) * sign) * size
    mfe = max(0.0, (best - avg) * sign) * size
    return {"mae_usd": round(mae, 2), "mfe_usd": round(mfe, 2),
            "mae_px_pct": round(max(0.0, (avg - worst) * sign) / avg * 100, 2) if avg > 0 else None,
            "mae_eq_pct": round(mae / equity * 100, 2) if equity > 0 else None,
            "avg": avg, "size": size, "est": True}


class ExcursionBook:
    """state = {"live": {포지션키: {...}}, "ended": [...]}  — 15초마다 바뀜 (작음)
    done  = {거래키: {...}}                               — 매매가 끝날 때만 바뀜 (저장 횟수 줄이기)"""

    def __init__(self, state: Optional[dict[str, Any]] = None, done: Optional[dict[str, Any]] = None):
        self.state = state if state is not None else {}
        self.state.setdefault("live", {})
        self.state.setdefault("ended", [])
        self.done: dict[str, Any] = done if done is not None else {}

    # ------------------------------------------------------------ 실시간 기록
    def observe(self, positions: list[Position], equity: dict[str, float], live_exchanges: set,
                now: int) -> None:
        live = self.state["live"]
        seen = set()
        for p in positions:
            seen.add(p.key)
            r = live.setdefault(p.key, {"start": now, "min_upnl": 0.0, "min_eq_pct": 0.0, "max_upnl": 0.0})
            r["last"] = now
            eq = equity.get(p.exchange, 0.0)
            if p.upnl < r["min_upnl"]:
                r["min_upnl"] = round(p.upnl, 2)
            if eq > 0 and p.upnl / eq * 100 < r["min_eq_pct"]:
                r["min_eq_pct"] = round(p.upnl / eq * 100, 2)
            r["max_upnl"] = round(max(r["max_upnl"], p.upnl), 2)
        for k in [k for k in live if k not in seen and k.split(":", 1)[0] in live_exchanges]:
            r = live.pop(k)
            self.state.setdefault("ended", []).append({"key": k, **r})
        self.state["ended"] = self.state.get("ended", [])[-200:]

    def _live_for(self, exchange: str, coin: str, side: str, start: int, end: int) -> Optional[dict]:
        """그 매매 기간과 겹치는 실시간 기록 (끝난 것 우선, 아직 열려 있으면 열린 것)."""
        key = f"{exchange}:{coin}:{side}"
        cands = [r for r in self.state.get("ended", []) if r["key"] == key]
        if key in self.state["live"]:
            cands.append({"key": key, **self.state["live"][key]})
        for r in reversed(cands):
            if r["start"] <= end + 120_000 and r.get("last", r["start"]) >= start - 120_000:
                return r
        return None

    # ------------------------------------------------------------ 매매 확정
    def record(self, exchange: str, coin: str, side: str, start: int, end: int, fills: list[Fill],
               client: Any, equity: float) -> Optional[dict[str, Any]]:
        """끝난 매매의 MAE 를 저장. 실시간 기록이 있으면 그것을, 없으면 시세로 추정."""
        key = trade_key(exchange, coin, start)
        if key in self.done:
            return self.done[key]
        avg, size = shape(fills, side)
        rec: Optional[dict[str, Any]] = None
        if client is not None and avg > 0 and size > 0 and hasattr(client, "price_range"):
            try:
                rng = client.price_range(coin, int(start), int(end), interval_for(end - start))
            except Exception:  # noqa: BLE001 - 시세 조회 실패 → 실시간 기록만 사용
                rng = None
            if rng:
                rec = estimate(side, avg, size, rng[0], rng[1], equity)
        live = self._live_for(exchange, coin, side, start, end)
        if live is not None:
            rec = rec or {"avg": avg, "size": size, "mfe_usd": round(max(0.0, live["max_upnl"]), 2)}
            rec.update(mae_usd=round(-live["min_upnl"], 2), mae_eq_pct=round(-live["min_eq_pct"], 2), est=False)
        if rec is None:
            return None
        done = self.done
        done[key] = rec
        for k in list(done)[:-KEEP]:
            del done[k]
        return rec

    def get(self, exchange: str, coin: str, start: int) -> Optional[dict[str, Any]]:
        return self.done.get(trade_key(exchange, coin, start))


def is_lucky(pnl: float, rec: Optional[dict[str, Any]], mae_pct: float) -> bool:
    return bool(pnl > 0 and rec and (rec.get("mae_eq_pct") or 0) >= mae_pct)
