"""구글 일지 기록 실패 → 실패한 날을 기억해 다음 주기에 다시 보냄."""
from __future__ import annotations

from datetime import date, timedelta

from monitor import journal as jn
from monitor.defaults import DEFAULTS, deep_merge
from monitor.store import Store
from service import Monitor


def test_failed_day_is_retried_until_ok(tmp_path, monkeypatch):
    cfg = deep_merge(DEFAULTS, {"data_dir": str(tmp_path)})
    m = Monitor(cfg, log=lambda s: None)
    m.journal.url, m.journal.enabled = "https://script.google.com/macros/s/x/exec", True
    st = Store(tmp_path / "t.db")
    sent, ok = [], {"v": False}

    def fake_post(url, payload):
        sent.append(payload["date"])
        return {"ok": True} if ok["v"] else {"ok": False, "error": "timeout"}
    monkeypatch.setattr(jn, "post", fake_post)
    old = (date.today() - timedelta(days=3)).isoformat()
    st.set_kv("journal_failed", [old, "2000-01-01"])          # 7일 넘은 날은 버림
    m._journal_sync(st, 1000.0, force=True)
    assert sorted(st.get_kv("journal_failed")) == sorted({old, (date.today() - timedelta(days=1)).isoformat(),
                                                          date.today().isoformat()})
    assert st.get_kv("journal_last_err")["error"] == "timeout" and "2000-01-01" not in sent
    ok["v"] = True
    sent.clear()
    m._journal_sync(st, 1000.0, force=True)
    assert old in sent and st.get_kv("journal_failed") == [] and st.get_kv("journal_last_ok")
    st.close()
