# SPDX-License-Identifier: MPL-2.0
"""W2 백여덟 번째 PR(baseline.md 167절): 호스트 밖에 남은 개구가 있는 판·지붕·천장에 새 개구를 낸다.

합성 좌표만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F

N = "2" + "0" * 19
SL, RF, CE = N + "p1", N + "p2", N + "p3"


def square(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


@pytest.fixture
def session(tmp_path):
    s = kit.Session(tmp_path / "p.dobim")
    for n, a in F.SCRIPT:
        assert s.run(n, a)["ok"]
    yield s
    s.close()


def ok(r):
    assert r["ok"], r
    return r["result"]


def no(r, *words):
    assert not r["ok"] and r["error"]["code"] == "CONSTRAINT", r
    assert all(w in r["error"]["message"] for w in words), r["error"]["message"]


def vertical(s, host, b):
    return s.run("opening.vertical", {"host": host, "boundary": b})


def left_outside(s, kind):
    """호스트를 만들고 개구 하나를 낸 뒤 경계를 줄여 그 개구를 밖에 남긴다. 돌려주는 것 = (호스트, 남은 개구 id)."""
    if kind == "slab":
        ok(s.run("slab.create", {"id": SL, "level": F.LV1, "boundary": square(0, 30000, 5000, 34000), "thickness": 200}))
        old = ok(vertical(s, SL, square(4000, 30500, 4800, 31500)))["id"]
        ok(s.run("slab.set", {"id": SL, "boundary": square(0, 30000, 4400, 34000)}))
        return SL, old
    if kind in ("flat", "gable"):
        ok(s.run("roof.create", {"id": RF, "level": F.LV1, "boundary": square(0, 30000, 6000, 34000), "thickness": 200, "form": kind,
                                 **({"pitch": 30} if kind == "gable" else {})}))
        old = ok(vertical(s, RF, square(4800, 30500, 5700, 31500)))["id"]
        ok(s.run("roof.set", {"id": RF, "boundary": square(0, 30000, 5200, 34000)}))
        return RF, old
    ok(s.run("solid.create", {"id": CE, "level": F.LV1, "category": "ceiling", "form": "plate", "polygon": square(0, 30000, 3000, 33000),
                              "thickness": 20, "base": [0, 30000, 2720], "pitch": 0, "dir": 0}))
    old = ok(vertical(s, CE, square(2000, 30500, 2800, 31100)))["id"]
    ok(s.run("solid.set", {"id": CE, "polygon": square(0, 30000, 2400, 33000)}))
    return CE, old


# (안쪽에 잘 낸 새 개구, 새 것이 밖, 새 것은 안이지만 남은 밖 개구와 겹침)
BOXES = {"slab": (square(1000, 32000, 2000, 33000), square(4100, 32000, 4900, 33000), square(3500, 30800, 4100, 31200)),
         "flat": (square(1000, 32000, 2000, 33000), square(4700, 32500, 5700, 33500), square(4300, 30800, 4900, 31200)),
         "gable": (square(1000, 30500, 2000, 31400), square(4700, 32500, 5700, 33500), square(4300, 30800, 4900, 31200)),
         "ceiling": (square(300, 31500, 1100, 32100), square(2100, 32000, 2900, 32600), square(1600, 30700, 2100, 30900))}


@pytest.mark.parametrize("kind", list(BOXES))
def test_밖에_남은_개구가_있어도_멀쩡한_새_개구는_받는다(session, kind):
    host, _ = left_outside(session, kind)
    inside, outside, over = BOXES[kind]
    no(vertical(session, host, outside), "안쪽에 있지 않다")
    r = vertical(session, host, over)
    no(r)
    new = ok(vertical(session, host, inside))["id"]
    assert ok(session.run("element.get", {"id": new}))["origin"] == "authored"
    no(vertical(session, host, inside))   # 뚫린 개구와 겹치면 전과 같이 거절(슬래브는 남은 개구를 먼저 말하는 기존 문장)


@pytest.mark.parametrize("kind", ["flat", "gable", "ceiling"])
def test_남은_밖_개구와_겹치는_새_개구는_그_개구를_알린다(session, kind):
    host, old = left_outside(session, kind)
    no(vertical(session, host, BOXES[kind][2]), "남은 개구", old)


def test_면_개구도_밖에_남은_개구와_무관하면_받고_겹치면_거절한다(session):
    host, old = left_outside(session, "gable")
    ok(session.run("opening.face", {"host": host, "boundary": square(1000, 32500, 2000, 33500)}))
    no(session.run("opening.face", {"host": host, "boundary": square(4300, 30800, 4900, 31200)}), old)


def test_샤프트도_밖에_남은_개구와_겹칠_때만_거절한다(session):
    left_outside(session, "slab")
    no(session.run("opening.shaft", {"level": F.LV1, "boundary": square(3500, 30600, 4200, 31000), "height": 3000}), "겹친다")
    r = ok(session.run("opening.shaft", {"level": F.LV1, "boundary": square(1000, 30500, 1800, 31000), "height": 3000}))
    assert SL in r["slabs"]
