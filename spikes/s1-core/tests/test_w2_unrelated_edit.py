# SPDX-License-Identifier: MPL-2.0
"""W2 백여섯 번째 PR: 이미 어긋난 요소의 무관한 편집을 받는다(baseline.md 165절).

level.set·join.clear·함께 자르는 벽 편집처럼 지금 받는 명령으로 어긋난 요소는, 어긋남이 새로 생기거나 커지지 않는 편집을 받는다.
정상 요소의 거절 문장은 그대로다. 합성 좌표만 쓴다."""
import sys
from pathlib import Path

import pytest

import kit
from dobim_core import fixture as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

WA, WB, WC, D1, FA, O1, SL, L2 = ("2" + "0" * 19 + x for x in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8"))
RECT = {"shape": "rect", "offset": 4000, "sill": 1000, "width": 900, "height": 1500}
NOT_FIT = "벽이 올바르지 않다: wall.openings: 1번 개구부가 벽(판) 윤곽 밖으로 나간다"


def ok(r):
    assert r["ok"], r
    return r


def bad(r, path, message=None):
    assert not r["ok"] and r["error"]["code"] == "CONSTRAINT" and r["error"]["path"] == path, r
    if message is not None:
        assert r["error"]["message"] == message, r
    return r


def validate(s):
    r = ok(s.run("model.validate", {"express_rules": False}))
    assert r["result"]["errors"] == 0, r
    return r["warnings"]


def reopen(s):
    path = s.path
    s.close()
    return kit.Session(path, create=False)


def broken(s, openings=True, window=True):
    """재현: 상층 레벨을 1200 으로 낮춰 벽(8000x3000)의 사각 개구부와 창이 벽 위로 나간다."""
    ok(s.run("level.create", {"id": L2, "name": "U", "elevation": 3000}))
    ok(s.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "thickness": 200, "height": 3000}))
    if openings:
        ok(s.run("wall.set", {"id": WA, "openings": [RECT]}))
    if window:
        ok(s.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 6500}))
    ok(s.run("wall.set", {"id": WA, "top_level": L2}))
    ok(s.run("level.set", {"id": L2, "elevation": 1200}))


@pytest.mark.parametrize("args", [{"name": "새 이름"}, {"thickness": 250}, {"height": 2000}, {"axis": [0, 8000, 9000, 8000]},
                                  {"base_offset": 100, "height": 2000}, {"no_join": ["start"]}])
def test_어긋난_벽의_무관한_편집과_나아지는_편집을_받는다(base, args):
    broken(base)
    before = validate(base)
    dry = ok(base.run("wall.set", {"id": WA, **args}, dry_run=True))
    r = ok(base.run("wall.set", {"id": WA, **args}))
    assert dry["warnings"] == r["warnings"]
    after = validate(base)
    if args in ({"name": "새 이름"}, {"thickness": 250}, {"no_join": ["start"]}):
        assert after == before and r["warnings"] == []
    s = reopen(base)
    try:
        assert validate(s) == after
        ok(s.run("history.undo", {}))
        assert validate(s) == before
        ok(s.run("history.redo", {}))
        assert validate(s) == after
    finally:
        s.close()


def test_창의_이름과_위치_편집을_받고_나빠지면_거절한다(base):
    broken(base)
    ok(base.run("family.set", {"id": FA, "name": "창"}))
    ok(base.run("family.set", {"id": FA, "offset": 6000}))
    ok(base.run("family.set", {"id": FA, "elevation": -100}))          # 내려서 나아진다
    bad(base.run("family.set", {"id": FA, "elevation": 100}), "/elevation", "개구부가 호스트 벽의 높이 밖으로 나간다")
    bad(base.run("family.set", {"id": FA, "offset": 7700}), "/offset")   # 가로가 새로 넘친다
    ok(base.run("family.set_type", {"id": FA, "type_values": {"width": 1100}}))


def test_나빠지는_편집은_main_과_같은_문장으로_거절한다(base):
    broken(base)
    bad(base.run("wall.set", {"id": WA, "height": 1000}), "/openings", NOT_FIT)
    bad(base.run("wall.set", {"id": WA, "openings": [dict(RECT, height=1600)]}), "/openings", NOT_FIT)
    bad(base.run("wall.set", {"id": WA, "openings": [RECT, dict(RECT, offset=2000)]}), "/openings")   # 새로 넘치는 개구부
    ok(base.run("wall.set", {"id": WA, "openings": [dict(RECT, height=1400)]}))
    bad(base.run("wall.set", {"id": WA, "openings": [dict(RECT, height=1500)]}), "/openings", NOT_FIT)   # 한 번 줄인 것은 다시 늘리지 못한다
    # 창만 따지면 높이를 더 낮추면 거절 문장은 main 과 같다
    ok(base.run("wall.set", {"id": WA, "openings": []}))
    r = base.run("wall.set", {"id": WA, "height": 1000})
    bad(r, "/height", f"호스팅된 패밀리 인스턴스 {FA} 의 개구부가 새 벽 높이(1000mm) 밖으로 나간다")


def test_한_방향이_줄어도_다른_방향이_커지면_거절한다(base):
    broken(base, window=False)   # 위로 1300 넘친다
    bad(base.run("wall.set", {"id": WA, "openings": [dict(RECT, sill=0, height=2600)]}), "/openings", NOT_FIT)
    # 바닥을 올리면 위 넘침은 줄지 않고 아래가 새로 생긴다
    bad(base.run("wall.set", {"id": WA, "base_offset": 1100, "height": 2000}), "/openings")


def test_정상_요소의_거절은_main_과_같다(base):
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "height": 3000}))
    ok(base.run("wall.set", {"id": WA, "openings": [RECT]}))
    ok(base.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 6500}))
    bad(base.run("wall.set", {"id": WA, "height": 2000}), "/openings", NOT_FIT)
    ok(base.run("wall.set", {"id": WA, "openings": []}))
    bad(base.run("wall.set", {"id": WA, "height": 1500}), "/height", f"호스팅된 패밀리 인스턴스 {FA} 의 개구부가 새 벽 높이(1500mm) 밖으로 나간다")
    bad(base.run("family.set", {"id": FA, "elevation": 1200}), "/elevation", "개구부가 호스트 벽의 높이 밖으로 나간다")
    bad(base.run("wall.set", {"id": WA, "openings": [RECT, dict(RECT, offset=4200)]}), "/openings", "벽이 올바르지 않다: wall.openings: 1번과 2번 개구부가 겹친다")


def test_트림으로_시작점을_당기면_새_가로_어긋남은_거절한다(base):
    """wall.extend_to 는 개구부 offset 을 먼저 당긴 뒤 wall.set 을 부른다. 그 중간 값을 커맨드 전 상태로 보면 안 된다."""
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "height": 3000}))
    ok(base.run("wall.set", {"id": WA, "openings": [RECT]}))
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [4000, 5000, 4000, 11000]}))
    bad(base.run("wall.extend_to", {"id": WA, "to": WB, "end": "start"}), "/id")


def test_원자적_묶음과_일괄에서_어긋난_것과_정상이_섞인다(base):
    broken(base)
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [0, 12000, 8000, 12000], "height": 3000}))
    ok(base.run("wall.set_many", {"ids": [WA, WB], "thickness": 250}))
    r = base.run("wall.set_many", {"ids": [WB, WA], "height": 1000})
    bad(r, "/ids/1")
    r = ok(base.batch([{"command": "wall.set", "args": {"id": WA, "name": "a"}}, {"command": "family.set", "args": {"id": FA, "name": "b"}}]))
    r = base.batch([{"command": "wall.set", "args": {"id": WA, "name": "c"}}, {"command": "wall.set", "args": {"id": WA, "height": 500}}])
    assert not r["ok"] and r["error"]["path"].startswith("/commands/1"), r
    assert ok(base.run("element.get", {"id": WA}))["result"]["params"]["name"] == "a"


def test_제자리_회전과_대칭은_받고_복사본은_이전처럼_거절한다(base):
    broken(base, window=False)
    before = len(validate(base))
    ok(base.run("element.rotate", {"ids": [WA], "center": [0, 8000], "angle": 90}))
    ok(base.run("element.mirror", {"ids": [WA], "axis": [0, -1000, 6000, -1000]}))
    assert len(validate(base)) == before
    for name, args in (("element.copy", {"ids": [WA], "dy": 3000}),
                       ("element.mirror", {"ids": [WA], "axis": [0, -3000, 6000, -3000], "keep": True})):
        bad(base.run(name, args), "/ids")


def test_조인_해제로_가로가_넘친_창(base):
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 4000, 8000], "thickness": 200}))
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [4000, 8000, 4000, 12000], "thickness": 200}))
    ok(base.run("join.set", {"a": WA, "b": WB}))
    ok(base.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 3450}))
    ok(base.run("join.clear", {"a": WA, "b": WB}))
    for name, args in (("family.set", {"id": FA, "name": "창"}), ("wall.set", {"id": WA, "thickness": 250}),
                       ("wall.layers", {"id": WA, "layers": [{"material": "c", "thickness": 200}]})):
        ok(base.run(name, args))
    bad(base.run("family.set", {"id": FA, "offset": 3500}), "/offset")   # 더 나간다
    ok(base.run("family.set", {"id": FA, "offset": 3420}))


def test_함께_자르는_벽이_낮아진_창(base):
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 6000, 8000], "height": 2000}))
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [0, 8000, 6000, 8000], "height": 1500, "base_offset": 2000}))
    ok(base.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 3000, "elevation": 500, "also_cuts": [WB]}))
    ok(base.run("wall.set", {"id": WB, "height": 400}))
    ok(base.run("family.set", {"id": FA, "name": "창"}))
    ok(base.run("wall.set", {"id": WA, "thickness": 250}))
    bad(base.run("family.set", {"id": FA, "elevation": 600}), "/elevation")
    bad(base.run("wall.set", {"id": WA, "height": 1900}), "/height")


def test_벽_개구_객체와_판_개구의_이름(base):
    broken(base, window=False)
    ok(base.run("wall.set", {"id": WA, "openings": []}))
    ok(base.run("wall.set", {"id": WA, "height": 3000}))
    ok(base.run("opening.wall", {"id": O1, "host": WA, "offset": 2500, "sill": 1000, "width": 500, "height": 1500}))
    ok(base.run("wall.set", {"id": WA, "top_level": L2}))
    ok(base.run("opening.set", {"id": O1, "name": "개구"}))
    ok(base.run("opening.set", {"id": O1, "height": 100}))
    bad(base.run("opening.set", {"id": O1, "sill": 1200}), "/offset")
    ok(base.run("opening.wall", {"host": WA, "offset": 6000, "sill": 0, "width": 500, "height": 500}))   # 어긋난 벽에도 맞는 개구는 낸다
    bad(base.run("opening.wall", {"host": WA, "offset": 7000, "sill": 1000, "width": 500, "height": 500}), "/offset")
    ok(base.run("slab.create", {"id": SL, "level": F.LV1, "boundary": [[0, 20000], [6000, 20000], [6000, 24000], [0, 24000]], "thickness": 200}))
    ok(base.run("opening.vertical", {"id": WC, "host": SL, "boundary": [[4000, 21000], [5000, 21000], [5000, 22000], [4000, 22000]]}))
    ok(base.run("slab.set", {"id": SL, "boundary": [[0, 20000], [3000, 20000], [3000, 24000], [0, 24000]]}))
    ok(base.run("opening.set", {"id": WC, "name": "개구"}))
    bad(base.run("opening.move", {"ids": [WC], "dx": 100}), "/boundary")    # 더 밖으로 가는 편집은 이전과 같이 거절
    ok(base.run("opening.move", {"ids": [WC], "dx": -100}))                 # 나아지는 편집은 받는다(166절)


def test_스택_벽_부분에_높은_문이_있어도_이름을_바꾼다(base):
    ok(base.run("walltype.create", {"id": WB, "name": "T", "thickness": 200}))
    ok(base.run("stackwall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "height": 3000,
                                     "segments": [{"type": WB, "height": 1000}, {"type": WB}]}))
    part = ok(base.run("element.get", {"id": WA}))["result"]["params"]["parts"][0]
    ok(base.run("door.place", {"id": D1, "host": part, "offset": 1500, "width": 900, "height": 2100}))
    ok(base.run("stackwall.set", {"id": WA, "name": "바꿈"}))
    bad(base.run("stackwall.set", {"id": WA, "segments": [{"type": WB, "height": 900}, {"type": WB}]}), "/segments")


def test_곡선_벽의_어긋난_개구부(base):
    ok(base.run("level.create", {"id": L2, "name": "U", "elevation": 3000}))
    ok(base.run("wall.arc", {"id": WA, "level": F.LV1, "points": [[0, 8000], [4000, 9000], [8000, 8000]], "top_level": L2}))
    ok(base.run("wall.set", {"id": WA, "openings": [RECT]}))
    ok(base.run("level.set", {"id": L2, "elevation": 1200}))
    ok(base.run("wall.set", {"id": WA, "name": "곡선"}))
    ok(base.run("wall.arc_set", {"id": WA, "points": [[0, 8000], [4000, 9100], [8000, 8000]]}))
    bad(base.run("wall.set", {"id": WA, "height": 1000}), "/openings")


@pytest.mark.parametrize("openings", [True, False])
def test_편집_뒤_IFC_는_level_set_직후와_같고_검증_오류가_없으며_왕복한다(tmp_path, openings):
    import ifcopenshell
    import ifcopenshell.validate as IV
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("level.create", {"id": L2, "name": "U", "elevation": 3000}))
        ok(b.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, -8000, 8000, -8000], "height": 3000, "name": "벽"}))
        if openings:
            ok(b.run("wall.set", {"id": WA, "openings": [RECT]}))
        ok(b.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 6500, "name": "창"}))
        ok(b.run("wall.set", {"id": WA, "top_level": L2}))
        ok(b.run("level.set", {"id": L2, "elevation": 1200}))
        first = b.hashes()
        ok(b.run("wall.set", {"id": WA, "name": "바꿈"}))
        ok(b.run("wall.set", {"id": WA, "name": "벽"}))       # 이름을 되돌리면 의미 해시는 level.set 직후와 같다
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in first.items() if k != "rev"}
        ok(b.run("wall.set", {"id": WA, "thickness": 250}))
        h = b.hashes()
        out = b.export("t.ifc")
        assert b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})["ok"]
        for path in (out, tmp_path / "t3.ifc"):   # IFC4·IFC2X3 검증 오류 0
            lg = IV.json_logger()
            IV.validate(ifcopenshell.open(str(path)), lg, express_rules=True)
            assert [x for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
                    and "IfcSurfaceStyle" not in x["message"]] == [], path
        r = ok(b.import_ifc("t.ifc", "imp.dobim"))
        got = {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"}
        want = {k: v for k, v in h.items() if k != "rev"}
        if openings:   # 윤곽 밖 모양 개구부가 있는 벽은 level.set 직후의 내보내기도 가져오면 외래가 된다(main 과 같은 기존 한계)
            assert got["ifc"] == want["ifc"] and any("외래로 둔다" in w for w in r["result"]["warnings"]), r
        else:
            assert got == want
    finally:
        b.close()
