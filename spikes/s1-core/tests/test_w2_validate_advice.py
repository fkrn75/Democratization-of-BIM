# SPDX-License-Identifier: MPL-2.0
"""W2 백네 번째 PR: 바꾸는 순간에만 말하던, 모델에 남는 문제를 model.validate 가 경고로 다시 보고한다.

대상: 조인을 다듬은 벽 끝을 넘는 저작 문(door_status), 개구부가 호스트 벽 밖인 호스팅 패밀리(배치 규칙 check_fit), 끝이 열린 실 분리선(spacesep.open_ends).
errors·violations 는 바꾸지 않는다. 해당이 없는 모델의 응답은 이전과 같다. 합성 좌표만 쓴다."""
import kit
from dobim_core import fixture as F
from dobim_core import limits

WA, WB, D1, D2, FA, FB, SS1, SS2 = ("2" + "0" * 19 + x for x in ("a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8"))
CLEAN = {"errors": 0, "warnings": 0, "violations": []}


def ok(r):
    assert r["ok"], r
    return r["result"]


def validate(s, **args):
    args.setdefault("express_rules", False)
    r = s.run("model.validate", args)
    ok(r)
    return r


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


def pair_walls(s, join=False):
    """y=8000 의 벽 WA(0~6000)와 x=5800 에서 만나는 벽 WB. 조인하면 WA 의 끝이 5800 으로 다듬어진다."""
    ok(s.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 6000, 8000], "thickness": 200, "height": 3000}))
    ok(s.run("wall.create", {"id": WB, "level": F.LV1, "axis": [5800, 8000, 5800, 11000], "thickness": 200, "height": 3000}))
    if join:
        ok(s.run("join.set", {"a": WA, "b": WB}))


def test_문제가_없으면_응답은_이전과_같다(base):
    assert_clean(base)
    pair_walls(base)
    ok(base.run("door.place", {"id": D1, "host": WA, "offset": 450, "width": 900, "height": 2100}))        # 시작 끝에 딱 맞음
    ok(base.run("door.place", {"id": D2, "host": WA, "offset": 5550, "width": 900, "height": 2100}))       # 끝 끝에 딱 맞음
    ok(base.run("family.place", {"id": FA, "family": "window.fixed", "host": F.W3, "offset": 4500}))
    ok(base.run("spacesep.create", {"id": SS1, "level": F.LV1, "pts": [[3000, 0], [3000, 4000]]}))         # 양 끝이 벽에 닿는다
    assert_clean(base)
    r = validate(base, express_rules=True)
    assert r["result"] == CLEAN and r["warnings"] == []


def test_벽_끝을_넘긴_문은_고치면_사라지고_되돌리기와_재오픈에도_같다(base):
    r = base.run("door.place", {"id": D1, "host": F.W3, "offset": 5600, "width": 900, "height": 2100})     # 벽 끝을 50mm 넘는다(허용 안)
    ok(r)
    assert any("50.0mm 넘는다" in w for w in r["warnings"]), r                                             # 놓는 순간의 경고
    rev, h = base.eng.rev, base.eng.hashes()
    [line] = lines_of(base, 1)
    assert D1 in line and F.W3 in line and "50.0mm" in line and "0.0~6000.0mm" in line, line
    assert F.D1 not in line and F.D2 not in line                                                           # 문제 없는 이웃 문은 말하지 않는다
    assert base.eng.rev == rev and base.eng.hashes() == h                                                  # 조회는 아무것도 바꾸지 않는다
    s = reopen(base)
    try:
        assert lines_of(s, 1) == [line]
        ok(s.run("door.set", {"id": D1, "offset": 5000}))
        assert_clean(s)
        ok(s.run("history.undo", {}))
        assert lines_of(s, 1) == [line]
        ok(s.run("history.redo", {}))
        assert_clean(s)
    finally:
        s.close()


def test_조인이_문을_벽_밖에_두면_배치_때_경고가_없었어도_보고한다(base):
    pair_walls(base)
    r = base.run("door.place", {"id": D1, "host": WA, "offset": 5500, "width": 900, "height": 2100})       # 축선 안(5950 <= 6000)이라 경고 없음
    ok(r)
    assert r["warnings"] == []
    assert_clean(base)
    ok(base.run("join.set", {"a": WA, "b": WB}))
    [line] = lines_of(base, 1)
    assert D1 in line and "5800.0mm" in line and "150.0mm" in line, line
    assert base.run("element.get", {"id": D1})["result"]["derived"]["status"] == "outside_trimmed_host"   # 같은 판정이다
    ok(base.run("join.clear", {"a": WA, "b": WB}))
    assert_clean(base)


def test_조인을_풀어_개구부가_벽_밖이_된_패밀리_창을_보고한다(base):
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 8000, 3000, 8000], "thickness": 200, "height": 3000}))
    ok(base.run("wall.create", {"id": WB, "level": F.LV1, "axis": [3400, 8000, 3400, 11000], "thickness": 200, "height": 3000}))
    ok(base.run("join.set", {"a": WA, "b": WB}))
    ok(base.run("family.place", {"id": FA, "family": "window.fixed", "host": WA, "offset": 2800, "type_values": {"width": 1000}}))   # 2300~3300: 조인이 늘린 범위 안
    ok(base.run("family.place", {"id": FB, "family": "window.fixed", "host": WA, "offset": 800, "type_values": {"width": 1000}}))    # 이웃 창: 축선 안
    assert_clean(base)
    ok(base.run("join.clear", {"a": WA, "b": WB}))
    [line] = lines_of(base, 1)
    assert FA in line and WA in line and FB not in line and "밖으로" in line, line
    ok(base.run("history.undo", {}))
    assert_clean(base)
    ok(base.run("history.redo", {}))
    assert lines_of(base, 1) == [line]
    s = reopen(base)
    try:
        assert lines_of(s, 1) == [line]
        ok(s.run("family.set", {"id": FA, "offset": 1900}))
        assert_clean(s)
    finally:
        s.close()


def test_끝이_열린_실_분리선을_보고한다(base):
    ok(base.run("spacesep.create", {"id": SS1, "level": F.LV1, "pts": [[3000, 0], [3000, 2000]]}))          # 위 끝이 열려 있다
    ok(base.run("spacesep.create", {"id": SS2, "level": F.LV1, "pts": [[4500, 0], [4500, 4000]]}))          # 양 끝이 닿는 이웃
    [line] = lines_of(base, 1)
    assert SS1 in line and SS2 not in line and "1곳" in line and "(3000, 2000)" in line, line
    s = reopen(base)
    try:
        assert lines_of(s, 1) == [line]
        ok(s.run("spacesep.set", {"id": SS1, "op": "move", "at": 1, "to": [3000, 4000]}))
        assert_clean(s)
        ok(s.run("history.undo", {}))
        assert lines_of(s, 1) == [line]
        ok(s.run("element.delete", {"id": SS1}))
        assert_clean(s)
    finally:
        s.close()


def test_호스트_권장_벗어남과_벽_밖_문이_함께_나오고_각자_한_번씩_센다(base):
    ok(base.run("family.place", {"id": FA, "family": "door.single", "host": F.W3, "offset": 1500}))
    ok(base.run("door.place", {"id": D1, "host": F.W3, "offset": 5600, "width": 900, "height": 2100}))
    ok(base.run("wall.set", {"id": F.W3, "thickness": 50}))                           # 패밀리 문은 호스트 권장을 벗어나고, 저작 문은 벽 끝을 넘는다
    hosted, door = lines_of(base, 2)                                                  # 호스트 권장 문장이 앞이다(이전 순서 그대로)
    assert FA in hosted and "레시피 권장" in hosted and D1 in door and "넘는다" in door


def test_문_경고가_많으면_남은_개수를_일반_문구로_적는다(base):
    n = 40
    ok(base.run("wall.create", {"id": WA, "level": F.LV1, "axis": [0, 9000, 1000, 9000], "thickness": 100, "height": 3000}))
    for i in range(n):
        ok(base.run("door.place", {"id": f"2{'0' * 17}n{i:03d}", "host": WA, "offset": 500, "width": 1100, "height": 2100}))   # 양 끝을 50mm 씩 넘는 문
    r = validate(base)
    assert r["result"]["errors"] == 0 and r["result"]["warnings"] == n, r
    assert limits.jsize(r) <= limits.RESPONSE_CAP_BYTES and limits.est_tokens(r) <= limits.RESPONSE_CAP_TOKENS
    lines = r["warnings"]
    shown = len(lines) - 1
    assert 1 <= shown < n and lines[-1].startswith(f"경고가 {n - shown}개 더 있다(모두 {n}개)"), lines[-2:]
    assert all(len(x) <= limits.MAX_WARNING_CHARS for x in lines[:-1])
    assert validate(base)["warnings"] == lines
