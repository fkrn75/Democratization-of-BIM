# SPDX-License-Identifier: MPL-2.0
"""W2 백다섯 번째 PR: 호스트 벽의 위·아래로 나간 문·창을 알린다(baseline.md 164절).

대상: 저작 문(윤곽 없는 벽에서는 거절하지 않고 놓을 수 있었고, 벽을 낮춰도 조용했다), level.set 으로 낮아진 벽의 호스팅 패밀리.
거절 규칙은 그대로고 경고만 더한다. 문제 없는 모델의 응답은 이전과 같다. 합성 좌표만 쓴다."""
import kit
from dobim_core import fixture as F

WA, WB, D1, D2, D3, D4, FA, FB, L2 = ("2" + "0" * 19 + x for x in ("b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8", "b9"))
CLEAN = {"errors": 0, "warnings": 0, "violations": []}


def ok(r):
    assert r["ok"], r
    return r


def validate(s):
    return ok(s.run("model.validate", {"express_rules": False}))


def assert_clean(s):
    r = validate(s)
    assert r["result"] == CLEAN and r["warnings"] == [], r


def lines_of(s, n):
    r = validate(s)
    assert r["result"]["errors"] == 0 and r["result"]["violations"] == [] and r["result"]["warnings"] == n, r
    assert len(r["warnings"]) == n
    return r["warnings"]


def reopen(s):
    path = s.path
    s.close()
    return kit.Session(path, create=False)


def wall(s, wid=WA, height=3000, **kw):
    ok(s.run("wall.create", {"id": wid, "level": F.LV1, "axis": [0, 8000, 8000, 8000], "thickness": 200, "height": height, **kw}))


def door(s, did=D1, offset=1500, **kw):
    return ok(s.run("door.place", {"id": did, "host": WA, "offset": offset, "width": 900, "height": 2100, **kw}))


def upper(s, elevation=3000):
    ok(s.run("level.create", {"id": L2, "name": "상층", "elevation": elevation}))


def test_벽보다_높은_문을_놓으면_경고하고_validate_도_말하며_낮추면_사라진다(base):
    assert_clean(base)
    wall(base, height=1800)
    r = door(base)
    [w] = r["warnings"]
    assert D1 in w and WA in w and "위로 300.0mm" in w and "0~1800mm" in w, w
    # 상태 값(derived.status)은 가로 판정 그대로다: 파생 해시를 바꾸지 않는다
    assert base.run("element.get", {"id": D1})["result"]["derived"]["status"] == "ok"
    rev, h = base.eng.rev, base.eng.hashes()
    [line] = lines_of(base, 1)
    assert D1 in line and WA in line and "위로 300.0mm" in line and F.D1 not in line, line
    assert base.eng.rev == rev and base.eng.hashes() == h
    s = reopen(base)
    try:
        assert lines_of(s, 1) == [line]
        r = ok(s.run("door.set", {"id": D1, "name": "문"}))        # 세로가 바뀌지 않는 편집은 다시 말하지 않는다
        assert r["warnings"] == [], r
        r = ok(s.run("door.set", {"id": D1, "height": 1800}))     # 문 위 끝 = 벽 위 끝: 정상
        assert r["warnings"] == [], r
        assert_clean(s)
        ok(s.run("history.undo", {}))
        assert len(lines_of(s, 1)) == 1
        ok(s.run("history.redo", {}))
        assert_clean(s)
        r = ok(s.run("door.set", {"id": D1, "sill": 200}))        # 문턱을 올려도 위로 나간다
        assert "위로 200.0mm" in r["warnings"][0], r
    finally:
        s.close()


def test_벽을_낮추는_wall_set_과_set_many_가_경고한다(base):
    wall(base)
    door(base)
    assert_clean(base)
    r = ok(base.run("wall.set", {"id": WA, "height": 2000}))
    assert len(r["warnings"]) == 1 and "위로 100.0mm" in r["warnings"][0], r
    r = ok(base.run("wall.set", {"id": WA, "thickness": 250}))     # 이미 나가 있고 길이가 같으면 다시 말하지 않는다
    assert r["warnings"] == [], r
    r = ok(base.run("wall.set", {"id": WA, "height": 1900}))       # 나간 길이가 달라지면 다시 말한다
    assert "위로 200.0mm" in r["warnings"][0], r
    r = ok(base.run("wall.set", {"id": WA, "height": 2100}))
    assert r["warnings"] == [], r
    assert_clean(base)
    r = ok(base.run("wall.set_many", {"ids": [WA], "height": 1500}))
    assert any("위로 600.0mm" in w for w in r["warnings"]), r
    ok(base.run("wall.set", {"id": WA, "height": 3000}))
    assert_clean(base)
    r = ok(base.run("wall.set", {"id": WA, "base_offset": -1500, "height": 3000}))   # 바닥을 내리면 윗면이 1500 이 된다
    assert "위로 600.0mm" in r["warnings"][0], r
    assert len(lines_of(base, 1)) == 1


def test_상단_구속_벽과_level_set_은_저작_문과_패밀리를_경고하고_고치면_사라진다(base):
    upper(base)
    wall(base)
    door(base)
    ok(base.run("family.place", {"id": FA, "family": "door.single", "host": WA, "offset": 4000}))
    ok(base.run("family.place", {"id": FB, "family": "window.fixed", "host": WA, "offset": 6500}))
    ok(base.run("wall.set", {"id": WA, "top_level": L2}))
    assert_clean(base)
    dry = ok(base.run("level.set", {"id": L2, "elevation": 1200}, dry_run=True))   # 미리 보기도 같은 경고를 낸다
    r = ok(base.run("level.set", {"id": L2, "elevation": 1200}))
    text = "\n".join(r["warnings"])
    assert dry["warnings"] == r["warnings"], dry
    assert len(r["warnings"]) == 3 and D1 in text and FA in text and FB in text and "900.0mm" in text, r
    got = lines_of(base, 3)
    assert D1 in got[0] and FA in got[1] + got[2] and FB in got[1] + got[2], got
    s = reopen(base)
    try:
        assert lines_of(s, 3) == got
        ok(s.run("history.undo", {}))
        assert_clean(s)
        ok(s.run("history.redo", {}))
        assert lines_of(s, 3) == got
        r = ok(s.run("level.set", {"id": L2, "elevation": 3000}))   # 고치는 명령은 말하지 않는다
        assert r["warnings"] == [], r
        assert_clean(s)
    finally:
        s.close()


def test_한_명령에서_많이_생기면_한_줄로_묶는다(base):
    upper(base)
    wall(base, height=3000)
    ids = (D1, D2, D3, D4)
    for i, d in enumerate(ids):
        door(base, d, 700 + i * 1200)
    ok(base.run("wall.set", {"id": WA, "top_level": L2}))
    r = ok(base.run("level.set", {"id": L2, "elevation": 1200}))
    [w] = r["warnings"]
    assert "4개" in w and "외 1개" in w and D1 in w and D4 not in w, w
    assert len(lines_of(base, 4)) == 4


def test_가로와_세로가_함께면_문_하나에_한_문장이다(base):
    wall(base, height=1800)
    door(base, offset=7600)         # 벽 끝(8000)을 50mm 넘고 위로 300mm
    [line] = lines_of(base, 1)
    assert D1 in line and "50.0mm 넘고" in line and "위로 300.0mm" in line, line


def test_거절하던_것은_그대로_거절한다(base):
    wall(base)
    ok(base.run("family.place", {"id": FA, "family": "door.single", "host": WA, "offset": 4000}))
    r = base.run("wall.set", {"id": WA, "height": 1500})
    assert not r["ok"] and r["error"]["code"] == "CONSTRAINT", r
    ok(base.run("wall.set", {"id": WA, "top_profile": [[0, 3000], [8000, 3000]]}))
    r = base.run("door.place", {"id": D1, "host": WA, "offset": 1500, "width": 900, "height": 3200})
    assert not r["ok"] and r["error"]["code"] == "CONSTRAINT", r
    assert_clean(base)


def test_분할과_복사는_문을_옮겨도_다시_말하지_않고_새로_생긴_복사본은_말한다(base):
    wall(base, height=1800)
    door(base)
    r = ok(base.run("wall.split", {"id": WA, "at": 4000, "new_id": WB}))
    assert not any("나간다" in w for w in r["warnings"]), r
    r = ok(base.run("element.copy", {"ids": [WA], "dx": 0, "dy": 3000}))
    assert any("위로 300.0mm" in w for w in r["warnings"]), r
    assert len(lines_of(base, 2)) == 2


def test_level_set_이_낮춘_벽의_모양_개구부와_벽_개구_객체도_알린다(base):
    upper(base)
    wall(base)
    ok(base.run("wall.set", {"id": WA, "openings": [{"shape": "rect", "offset": 4000, "sill": 1000, "width": 900, "height": 1500}]}))
    ok(base.run("opening.wall", {"id": D3, "host": WA, "offset": 6000, "sill": 1000, "width": 900, "height": 1500}))
    ok(base.run("wall.set", {"id": WA, "top_level": L2}))
    assert_clean(base)
    r = ok(base.run("level.set", {"id": L2, "elevation": 1200}))
    text = "\n".join(r["warnings"])
    assert len(r["warnings"]) == 2 and WA in text and D3 in text and "위로 1300.0mm" in text, r
    got = lines_of(base, 2)
    s = reopen(base)
    try:
        assert lines_of(s, 2) == got
        r = ok(s.run("level.set", {"id": L2, "elevation": 3000}))
        assert r["warnings"] == [], r
        assert_clean(s)
        ok(s.run("history.undo", {}))
        assert lines_of(s, 2) == got
    finally:
        s.close()


def test_wall_set_은_벽_개구_객체를_검사하지_않아_경고한다(base):
    wall(base)
    ok(base.run("opening.wall", {"id": D3, "host": WA, "offset": 6000, "sill": 1000, "width": 900, "height": 1500}))
    r = ok(base.run("wall.set", {"id": WA, "height": 2500}))     # 개구 위 끝 = 벽 위 끝: 정상
    assert r["warnings"] == [], r
    r = ok(base.run("wall.set", {"id": WA, "height": 2000}))
    [w] = r["warnings"]
    assert D3 in w and "위로 500.0mm" in w, w
    assert len(lines_of(base, 1)) == 1
    ok(base.run("opening.delete", {"ids": [D3]}))
    assert_clean(base)


def test_곡선_벽과_상단_윤곽_벽의_판정(base):
    ok(base.run("wall.arc", {"id": WA, "level": F.LV1, "points": [[0, 8000], [4000, 9000], [8000, 8000]], "thickness": 200, "height": 1800}))
    r = door(base)
    assert "위로 300.0mm" in r["warnings"][0], r
    # 윤곽 벽: 문이 윤곽 아래에 있으면 height 가 낮아도 정상이고, 윤곽을 떼면 height 로 판정한다
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [0, 12000, 8000, 12000], "thickness": 200, "height": 1000, "top_profile": [[0, 3000], [8000, 3000]]}))
    r = ok(base.run("door.place", {"id": D2, "host": WB, "offset": 1500, "width": 900, "height": 2100}))
    assert r["warnings"] == [], r
    assert len(lines_of(base, 1)) == 1
    r = ok(base.run("wall.detach_top", {"id": WB}))
    assert D2 in r["warnings"][0] and "위로 1100.0mm" in r["warnings"][0], r
