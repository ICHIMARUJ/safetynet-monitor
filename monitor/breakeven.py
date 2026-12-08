"""본전(평단) 복귀 알림. 감점 없는 안내용.

두 방향 모두 한 번씩 알린다.
  손실 → 본전: 평단 대비 min_loss_pct % 이상 불리했다가 평단 ± tolerance 로 돌아옴
    롱: 현재가 ≥ 평단 × (1 − tolerance)   숏: 현재가 ≤ 평단 × (1 + tolerance)
  이익 → 본전: 평단 대비 min_profit_pct % 이상 유리했다가 평단 ± tolerance 로 밀려옴
    롱: 현재가 ≤ 평단 × (1 + tolerance)   숏: 현재가 ≥ 평단 × (1 − tolerance)
알린 뒤에는 다시 같은 쪽 구간(손실/이익)에 들어가야 다음 알림이 가능하다 (본전 근처에서 반복 알림 방지).
같은 코인·방향·종류(손실/이익)는 거래소가 달라도 한 묶음으로 보고, cooldown_min 분 안에는 한 번만 알린다.
쿨다운 중 복귀도 횟수(그날 몇 번째 복귀인지)에는 센다.
평단은 매번 현재 값을 쓴다 (물타기로 평단이 바뀌면 바뀐 평단 기준).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from monitor.models import Position


@dataclass
class BreakevenEvent:
    exchange: str
    coin: str
    side: str
    entry: float
    mark: float
    worst_pct: float        # 그 구간에서 평단과 가장 멀었던 가격 거리 (%, 항상 양수)
    worst_upnl: float       # 그때의 미실현 손익 (손실이면 음수, 이익이면 양수)
    size: float
    origin: str = "loss"    # "loss": 손실 → 본전 · "profit": 이익 → 본전
    exchanges: list = field(default_factory=list)   # 같은 순간 함께 복귀한 거래소 (묶음)
    count_today: int = 1    # 오늘 이 코인·방향·종류로 본전에 돌아온 횟수 (쿨다운으로 생략된 것 포함)


def group_key(coin: str, side: str, origin: str) -> str:
    """거래소가 달라도 같은 코인이면 한 묶음 (Hyperliquid HIP-3 "xyz:SKHX" → "SKHX")."""
    return f"{coin.split(':')[-1].upper()}:{side}:{origin}"


class BreakevenWatch:
    def __init__(self, cfg: dict[str, Any], state: dict[str, Any] | None = None):
        be = cfg["rules"]["breakeven"]
        self.enabled = bool(be.get("enabled", True))
        self.min_loss = float(be["min_loss_pct"])
        self.min_profit = float(be.get("min_profit_pct", 1.0))
        self.profit_on = bool(be.get("from_profit", True))
        self.cooldown_ms = float(be.get("cooldown_min", 180)) * 60_000
        self.tol = float(be["tolerance_pct"]) / 100
        self.state: dict[str, dict] = state if state is not None else {}

    @staticmethod
    def adverse_pct(p: Position) -> float:
        """평단 대비 불리한 방향 가격 거리 (%). 이익이면 음수."""
        if p.entry_px <= 0:
            return 0.0
        d = (p.entry_px - p.mark_px) / p.entry_px * 100
        return d if p.side == "long" else -d

    def update(self, positions: list[Position], live_exchanges: set | None = None,
               now_ms: int | None = None) -> list[BreakevenEvent]:
        """live_exchanges: 이번에 조회에 성공한 거래소. 조회 실패한 거래소의 포지션 상태는 지우지 않는다."""
        if not self.enabled:
            return []
        now = int(time.time() * 1000) if now_ms is None else now_ms
        raw = self._raw(positions, live_exchanges)
        return self._group(raw, now)

    def _group(self, raw: list[BreakevenEvent], now: int) -> list[BreakevenEvent]:
        """거래소 묶음 + 쿨다운 + 오늘 횟수."""
        meta = self.state.setdefault("_meta", {})
        day = datetime.fromtimestamp(now / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        if meta.get("day") != day:
            meta.update(day=day, count={})
        last: dict = meta.setdefault("last", {})
        groups: dict[str, list[BreakevenEvent]] = {}
        for e in raw:
            groups.setdefault(group_key(e.coin, e.side, e.origin), []).append(e)
        out: list[BreakevenEvent] = []
        for g, evs in groups.items():
            meta["count"][g] = meta["count"].get(g, 0) + 1
            if now - last.get(g, -10**15) < self.cooldown_ms:
                continue
            last[g] = now
            top = max(evs, key=lambda e: e.worst_pct)
            top.exchanges = sorted({e.exchange for e in evs})
            top.count_today = meta["count"][g]
            out.append(top)
        for g in [g for g, t in last.items() if now - t >= self.cooldown_ms]:
            del last[g]
        return out

    def _raw(self, positions: list[Position], live_exchanges: set | None) -> list[BreakevenEvent]:
        out: list[BreakevenEvent] = []
        seen = set()
        for p in positions:
            k = p.key
            seen.add(k)
            st = self.state.setdefault(k, {})
            for f, v in (("armed", False), ("worst", 0.0), ("worst_upnl", 0.0),
                         ("p_armed", False), ("best", 0.0), ("best_upnl", 0.0)):
                st.setdefault(f, v)                    # 예전 버전에서 저장된 상태에도 새 항목 채움
            adv = self.adverse_pct(p)
            if adv >= self.min_loss:
                st["armed"] = True
                if adv > st["worst"]:
                    st["worst"], st["worst_upnl"] = adv, p.upnl
            if self.profit_on and -adv >= self.min_profit:
                st["p_armed"] = True
                if -adv > st["best"]:
                    st["best"], st["best_upnl"] = -adv, p.upnl
            is_long = p.side == "long"
            up_back = (p.mark_px >= p.entry_px * (1 - self.tol)) if is_long else (p.mark_px <= p.entry_px * (1 + self.tol))
            down_back = (p.mark_px <= p.entry_px * (1 + self.tol)) if is_long else (p.mark_px >= p.entry_px * (1 - self.tol))
            if st["armed"] and up_back:
                out.append(BreakevenEvent(p.exchange, p.coin, p.side, p.entry_px, p.mark_px,
                                          round(st["worst"], 2), st["worst_upnl"], p.size, "loss"))
                st.update(armed=False, worst=0.0, worst_upnl=0.0)
                if st["p_armed"] and down_back:        # 평단 띠 안이면 같은 자리에서 두 번 알리지 않음
                    st.update(p_armed=False, best=0.0, best_upnl=0.0)
            elif st["p_armed"] and down_back:
                out.append(BreakevenEvent(p.exchange, p.coin, p.side, p.entry_px, p.mark_px,
                                          round(st["best"], 2), st["best_upnl"], p.size, "profit"))
                st.update(p_armed=False, best=0.0, best_upnl=0.0)
        for k in [k for k in self.state if k not in seen and not k.startswith("_")
                  and (live_exchanges is None or k.split(":", 1)[0] in live_exchanges)]:   # 정리된 포지션은 상태 삭제
            del self.state[k]
        return out
