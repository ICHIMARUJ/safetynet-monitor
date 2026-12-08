"""주간 리포트: 지난 7일을 그 전 7일과 비교.

- 매매: 건수 · 손익 · 등급 평균 (그 전 주 대비)
- 실수: 유형별 건수와 그 유형이 낀 매매의 손익
- 운 좋은 승리: 수익이지만 중간에 크게 잃을 뻔한 매매
- 가장 위험했던 순간: 최대 역행이 자본 대비 가장 컸던 매매 · 가장 큰 '최악의 경우 손실' 경고
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any

from monitor.history import grade_summary, trade_rows
from monitor.mistakes import KINDS, kind_of
from monitor.store import Store
from monitor.trades import build_trades, link_violations

DAY_MS = 86_400_000
_PCT = re.compile(r"자본의 ([\d.]+)%")


def iso_week(ts_ms: int) -> str:
    y, w, _ = datetime.fromtimestamp(ts_ms / 1000).isocalendar()   # PC 현지 시각 기준 주
    return f"{y}-W{w:02d}"


def weekly(cfg: dict[str, Any], store: Store, now: int) -> dict[str, Any]:
    start, prev = now - 7 * DAY_MS, now - 14 * DAY_MS
    fills = store.fills_between(prev - 3 * DAY_MS)
    viols = store.violations_between(prev - 3 * DAY_MS)
    trades = build_trades(fills)
    link_violations(trades, viols)
    done = store.get_kv("exc_done") or {}
    this = trade_rows(cfg, [t for t in trades if t.closed and start <= t.end_ts <= now], done)
    last = trade_rows(cfg, [t for t in trades if t.closed and prev <= t.end_ts < start], done)
    g, gp = grade_summary(this), grade_summary(last)

    vs = [v for v in viols if start <= v.ts <= now]
    by_kind = Counter(kind_of(v.rule) for v in vs)
    prev_kind = Counter(kind_of(v.rule) for v in viols if prev <= v.ts < start)
    kinds = []
    for k, n in by_kind.most_common():
        rows = [r for r in this if k in r["kinds"]]
        kinds.append({"kind": k, "label": KINDS[k]["label"], "n": n, "prev": prev_kind.get(k, 0),
                      "trades": len(rows), "pnl": round(sum(r["pnl"] for r in rows), 2)})

    lucky = sorted((r for r in this if r["lucky"]), key=lambda r: -r["pnl"])
    with_mae = [r for r in this if r["mae"] and r["mae"].get("mae_eq_pct") is not None]
    scariest = max(with_mae, key=lambda r: r["mae"]["mae_eq_pct"]) if with_mae else None
    risks = [(float(m.group(1)), v) for v in vs if v.rule == "risk_per_trade" and (m := _PCT.search(v.message))]
    top_risk = max(risks, key=lambda x: x[0]) if risks else None

    pnl = round(sum(r["pnl"] for r in this), 2)
    wins = sum(1 for r in this if r["pnl"] > 0)
    clean = [r for r in this if not r["kinds"]]
    dirty = [r for r in this if r["kinds"]]
    lines = []
    if kinds:
        k = kinds[0]
        lines.append(f"가장 많은 실수는 '{k['label']}' {k['n']}건"
                     + (f" (지난주 {k['prev']}건)" if k["prev"] else ""))
    if lucky:
        lines.append(f"운 좋은 승리 {len(lucky)}건이 ${sum(r['pnl'] for r in lucky):,.0f} 수익을 냄 — "
                     "중간에 크게 밀렸던 매매라 같은 방식은 언젠가 큰 손실로 돌아옴")
    if g["gpa"] is not None and gp["gpa"] is not None:
        d = g["gpa"] - gp["gpa"]
        lines.append(f"매매 등급 평균 {gp['gpa']:.1f} → {g['gpa']:.1f} ({'좋아짐' if d > 0.05 else '나빠짐' if d < -0.05 else '비슷함'})")
    return {
        "start": start, "end": now, "week": iso_week(now),
        "trades": {"n": len(this), "pnl": pnl, "wins": wins,
                   "win_rate": round(wins / len(this) * 100, 1) if this else None,
                   "clean_n": len(clean), "clean_pnl": round(sum(r["pnl"] for r in clean), 2),
                   "dirty_n": len(dirty), "dirty_pnl": round(sum(r["pnl"] for r in dirty), 2)},
        "grades": g, "prev_grades": gp,
        "mistakes": {"n": len(vs), "penalty": sum(v.penalty for v in vs), "prev_n": sum(prev_kind.values()),
                     "kinds": kinds},
        "lucky": lucky[:3], "lucky_n": len(lucky), "lucky_pnl": round(sum(r["pnl"] for r in lucky), 2),
        "scariest": scariest,
        "top_risk": top_risk and {"pct": top_risk[0], "message": top_risk[1].message, "ts": top_risk[1].ts},
        "lines": lines,
    }
