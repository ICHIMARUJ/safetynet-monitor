"""같은 포지션 경고 묶음: 새 팝업 / 기존 팝업 갱신 / 알림만."""
from __future__ import annotations

from app import App
from monitor.store import Violation


class FakeWin:
    def __init__(self):
        self.js = []

    def evaluate_js(self, js):
        self.js.append(js)


def make_app():
    a = App.__new__(App)
    a.cfg = {"alerts": {"bundle_min": 10}}
    a.popup, a.popup_group, a.popup_at, a.popup_pen = None, None, 0.0, 0
    a.opened = []

    def open_popup(js):
        a.opened.append(js)
        a.popup = FakeWin()
    a.open_popup = open_popup
    return a


def V(i, rule="risk_per_trade", pen=10, coin="ZEC", exch="bybit"):
    return Violation(rule=rule, message="m", penalty=pen, ts=0, exchange=exch, coin=coin, id=i)


def test_bundle_updates_open_popup_then_notifies_after_close():
    a = make_app()
    assert a.route_popup(V(1), 0) == "open"
    assert a.route_popup(V(2, pen=0), 60) == "update" and a.popup.js[-1].endswith("SN.openPopup(2)")
    a.popup = None                                              # 사용자가 닫음
    assert a.route_popup(V(3, pen=0), 120) == "notify"          # 같은 묶음, 덜 심각 → 알림만
    assert a.route_popup(V(4, rule="stop_moved", pen=20), 180) == "open"   # 더 큰 감점 → 다시 띄움
    assert a.route_popup(V(5, rule="liquidation", pen=30), 200) == "update"


def test_other_position_or_window_expired_opens_new():
    a = make_app()
    a.route_popup(V(1), 0)
    a.popup = None
    assert a.route_popup(V(2, coin="HYPE"), 30) == "open"      # 다른 코인
    a.popup = None
    assert a.route_popup(V(3, coin="HYPE", pen=0), 30 + 601) == "open"   # 10분 지남
    a.popup = None
    assert a.route_popup(V(4, coin=None), 640) == "open"       # 코인 없는 경고는 묶지 않음
    a.popup = None
    assert a.route_popup(V(5, coin=None), 650) == "open"


def test_watch_renderer_reloads_then_recreates(monkeypatch):
    import app as appmod

    class Win:
        def __init__(self, alive):
            self.alive, self.loaded, self.hidden_calls = alive, [], 0
            self.hidden = False

        def evaluate_js(self, js):
            return 2 if self.alive else 0

        def get_current_url(self):
            return "http://127.0.0.1:1234/index.html"

        def load_url(self, u):
            self.loaded.append(u)

        def hide(self):
            self.hidden_calls += 1

    a = make_app()
    a.quitting = False
    a.main_shown = True
    a.main = Win(False)
    first = a.main
    made = []
    a._make_main = lambda hidden: made.append(hidden) or Win(True)
    a.log = lambda s: None
    ticks = {"n": 0}

    def fake_sleep(_):
        ticks["n"] += 1
        if ticks["n"] > 5:
            a.quitting = True
    monkeypatch.setattr(appmod.time, "sleep", fake_sleep)
    a.watch_renderer()
    assert first.loaded == ["http://127.0.0.1:1234/index.html"]   # 2번 실패 → 다시 불러오기
    assert made == [False] and first.hidden_calls == 1             # 또 2번 실패 → 새 창, 옛 창은 숨김
    assert a.main is not first


def test_watch_skips_hidden_window(monkeypatch):
    import app as appmod
    a = make_app()
    a.quitting, a.main_shown, a.log = False, False, lambda s: None

    def never():
        raise AssertionError("숨긴 창은 확인하지 않음")
    a.renderer_ok = never
    n = {"i": 0}

    def fake_sleep(_):
        n["i"] += 1
        a.quitting = n["i"] > 3
    monkeypatch.setattr(appmod.time, "sleep", fake_sleep)
    a.watch_renderer()
