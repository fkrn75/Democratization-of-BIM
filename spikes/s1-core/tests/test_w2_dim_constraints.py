# SPDX-License-Identifier: MPL-2.0
"""W2 서른일곱 번째 PR(ANN-05: 치수 잠금·구속).

1. 재현(이전 동작): 치수는 값을 보일 뿐 구속이 아니라 한쪽 요소를 옮겨도 다른 쪽은 그대로였고 잠금·균등 명령이 없었다
2. 순수 규칙: 잠금 값(평행선 거리·방향 부호·높이차)·균등 묶음 순서(dimcons.py)
3. 잠금 명령: 걸기·풀기·멱등·구간 번호·잠글 수 없는 참조 거절·다시 묶기 거절
4. 구속 전파: 벽·통심선·참조 평면·레벨, 호스팅 문, 연쇄, 두께 변경, 결정적 풀이
5. 거절: 과구속·평행 깨짐·순환 불일치·따라갈 수 없음·배치 원자성·미리보기·실행 취소
6. 균등(EQ): 켜기·끝을 옮기면 재분배·가운데 직접 편집 거절·도면 글·끄기·높이 묶음·거절 사례
7. 구속 목록(constraint.list)
8. 저장·IFC 왕복·변조 정의 거절
9. 하위호환: 쓰지 않으면 이동 경로·저장·도면·IFC 가 그대로
합성 데이터만 쓴다."""
import json
import sys
import types

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import dimcons as DC
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

V1, V2 = F.V1, F.V2
DL1, DC1 = F.DL1, F.DC1


def G(n: int) -> str:
    return "g" + "0" * 19 + f"{n:02d}"


def DM(n: int) -> str:
    return "5" + "0" * 18 + f"{n + 100:03d}"


LV3 = "3" + "0" * 20 + "3"


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="DIM_CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def params(s, e):
    return s.eng.st.el[e]["params"]


def axis(s, w):
    return params(s, w)["axis"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def draws(s, v=V1):
    s.eng.sync()
    s.eng._touch_pending()
    return {it[1]: it for it in s.eng.g.q(AN.view_annots, v)}


def build(base):
    """기준 프로젝트 + 평면 뷰 + 단면 뷰 + 세로 통심선 셋(x=-1000, 2000, 8000) + 레벨 3F(6600)."""
    ok(base.run("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": V2, "name": "B-B 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(base.run("grid.create", {"id": G(1), "name": "1", "line": [-1000, -2000, -1000, 6000]}))
    ok(base.run("grid.create", {"id": G(2), "name": "2", "line": [2000, -2000, 2000, 6000]}))
    ok(base.run("grid.create", {"id": G(3), "name": "3", "line": [8000, -2000, 8000, 6000]}))
    ok(base.run("level.create", {"id": LV3, "name": "3F", "elevation": 6600}))
    return base


@pytest.fixture
def vs(base):
    return build(base)


def wdim(s, did=DL1, a="axis", b="axis", wa=F.W1, wb=F.W3, view=V1):
    """평행한 두 벽 W1(y=0)·W3(y=4000) 선 사이의 치수."""
    return ok(s.run("annot.dim.create", {"id": did, "view": view, "a": f"wall:{wa}#{a}", "b": f"wall:{wb}#{b}"}))


def lock(s, did=DL1, **kw):
    return ok(s.run("annot.dim.lock", {"id": did, **kw}))


def chain3(s, **kw):
    """통심선 G1(x=-1000)·G2(x=2000)·벽 W2 축선(x=6000) 연속 치수(칸 둘, 첫 칸 id = DC1)."""
    return ok(s.run("annot.dim.chain", {"id": DC1, "view": V1, "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line", f"wall:{F.W2}#axis"], **kw}))


def line_x(s, gid):
    return params(s, gid)["line"][0]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_치수는_구속이_아니라_한쪽을_옮겨도_다른_쪽은_그대로였다(vs):
    from dobim_core import registry
    reg = registry.load()
    assert {"annot.dim.lock", "annot.dim.unlock", "annot.dim.eq.set", "constraint.list"} <= set(reg)   # 이전 origin/main 의 레지스트리에는 이 명령들이 없었다
    wdim(vs)
    assert ok(vs.run("annot.list", {}))["items"][0]["value"] == 4000.0
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
    assert axis(vs, F.W3) == [6000.0, 4000.0, 0.0, 4000.0]                                  # 잠금이 없으면 W3 는 그대로
    assert ok(vs.run("annot.list", {}))["items"][0]["value"] == 3500.0 and "lock" not in params(vs, DL1)


# ---------------------------------------------------------------- 2. 순수 규칙
def test_2_잠금_값은_평행선_거리와_a에서_b쪽_방향이다():
    a = ("line", 0.0, 0.0, 1.0, 0.0)
    b = ("line", 0.0, 4000.0, 1.0, 0.0)
    lk, why = DC.lock_for(a, b)
    assert why is None and lk == {"d": 4000.0, "u": [0.0, 1.0]}
    lk2, _ = DC.lock_for(b, a)                              # 순서를 바꾸면 방향 부호가 뒤집힌다(거리는 같다)
    assert lk2 == {"d": 4000.0, "u": [0.0, -1.0]}
    assert DC.lock_for(a, ("line", 0.0, 1.0, 1.0, 1.0))[0] is None                          # 평행하지 않다
    assert DC.lock_for(a, ("pt", 0.0, 0.0))[0] is None and DC.lock_for(a, ("orphan", "target_deleted"))[0] is None
    assert DC.lock_for(("z", 0.0), ("z", 3300.0))[0] == {"d": 3300.0}
    assert DC.lock_for(("z", 3300.0), ("z", 0.0))[0] == {"d": -3300.0}                      # 높이는 부호 있는 차(b - a)
    assert DC.lock_for(("z", 1.0), a)[0] is None


def test_2_구속_상태는_어긋남의_부호를_낸다():
    class Gr:
        def __init__(self, m):
            self.m = m

        def q(self, fn, ref):
            return self.m[ref]
    p = {"a": "a", "b": "b", "lock": {"d": 4000.0, "u": [0.0, 1.0]}}
    g = Gr({"a": ("line", 0.0, 0.0, 1.0, 0.0), "b": ("line", 0.0, 4500.0, 1.0, 0.0)})
    assert DC.lock_state(g, p) == ("ok", 500.0, (-0.0, 1.0))
    g = Gr({"a": ("line", 0.0, 0.0, -1.0, 0.0), "b": ("line", 0.0, 4000.0, -1.0, 0.0)})         # a 선의 방향이 반대여도 잠글 때의 쪽(u)으로 잰다
    assert DC.lock_state(g, p)[:2] == ("ok", 0.0)
    g = Gr({"a": ("line", 0.0, 0.0, 1.0, 0.0), "b": ("line", 0.0, 4000.0, 0.0, 1.0)})
    assert DC.lock_state(g, p)[0] == "skew"
    assert DC.lock_state(Gr({"a": ("orphan", "target_deleted"), "b": ("line", 0.0, 0.0, 1.0, 0.0)}), p)[0] == "orphan"
    assert DC.lock_state(Gr({"a": ("z", 0.0), "b": ("z", 3000.0)}), {"a": "a", "b": "b", "lock": {"d": 3300.0}})[:2] == ("ok", -300.0)


def test_2_균등_묶음은_이어진_순서이고_끊기거나_갈라지면_None이다():
    def st(*cells):
        return types.SimpleNamespace(el={f"c{i}": {"params": {"a": a, "b": b}} for i, (a, b) in enumerate(cells)})
    s = st(("r1", "r2"), ("r2", "r3"), ("r3", "r4"))
    assert DC.chain_order(s, ["c2", "c0", "c1"]) == ["c0", "c1", "c2"]
    assert DC.chain_order(st(("r1", "r2"), ("r3", "r4")), ["c0", "c1"]) is None             # 끊김(시작이 둘)
    assert DC.chain_order(st(("r1", "r2"), ("r1", "r3")), ["c0", "c1"]) is None             # 갈라짐
    assert DC.chain_order(st(("r1", "r2"), ("r2", "r1")), ["c0", "c1"]) is None             # 순환(시작 없음)
    assert DC.chain_order(st(("r1", "r2")), ["c0"]) is None                                 # 칸이 하나
    assert DC.owner_of("wall:" + "1" * 22 + "#axis") == ("wall", "1" * 22) and DC.owner_of("wall:" + "1" * 22 + "#trim.start") is None
    assert DC.owner_of("level:" + "3" * 22 + "#elevation") == ("level", "3" * 22) and DC.owner_of("slab:" + "6" * 22 + "#top") is None


# ---------------------------------------------------------------- 3. 잠금 명령
def test_3_잠그고_풀고_같은_상태는_바뀌지_않는다(vs):
    wdim(vs)
    h0 = hashes(vs)
    r = lock(vs)
    assert r["changed"] is True and r["lock"] == {"d": 4000.0, "u": [0.0, 1.0]} == params(vs, DL1)["lock"]
    assert hashes(vs) != h0 and ok(vs.run("annot.list", {}))["items"][0]["lock"] == r["lock"]
    assert lock(vs)["changed"] is False
    assert ok(vs.run("annot.dim.unlock", {"id": DL1}))["changed"] is True and "lock" not in params(vs, DL1)
    assert ok(vs.run("annot.dim.unlock", {"id": DL1}))["changed"] is False
    assert hashes(vs) == h0                                                                  # 잠그고 풀면 의도·IFC·파생값 해시가 처음과 같다


def test_3_높이_치수는_부호_있는_높이차로_잠근다(vs):
    ok(vs.run("annot.dim.create", {"id": DM(9), "view": V2, "a": f"level:{F.LV2}#elevation", "b": f"level:{F.LV1}#elevation", "at": [-500, 2000]}))
    assert lock(vs, DM(9))["lock"] == {"d": -3300.0}
    ok(vs.run("annot.dim.unlock", {"id": DM(9)}))


def test_3_구간_번호로_연속_치수의_칸을_고른다(vs):
    r = chain3(vs)
    cells = [d["id"] for d in r["dims"]]
    assert cells[0] == DC1 and len(cells) == 2
    assert lock(vs, DC1, segment=2)["id"] == cells[1] and "lock" in params(vs, cells[1]) and "lock" not in params(vs, cells[0])
    assert lock(vs, cells[1], segment=1)["id"] == cells[0]                                   # 어느 칸 id 든 묶음의 n 번째 칸
    assert ok(vs.run("annot.dim.unlock", {"id": DC1, "segment": 2}))["changed"] is True
    e = err(vs.run("annot.dim.lock", {"id": DC1, "segment": 3}), "CONSTRAINT")
    assert "범위" in e["message"] and e["details"]["cells"] == 2
    wdim(vs)
    assert "묶음" in err(vs.run("annot.dim.lock", {"id": DL1, "segment": 1}), "CONSTRAINT")["message"]   # 묶음이 아닌 치수에는 구간 번호를 쓰지 않는다
    # 기준선 치수는 바깥쪽(치수선) 순서로 센다
    rb = ok(vs.run("annot.dim.chain", {"view": V1, "mode": "baseline", "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line", f"grid:{G(3)}#line"], "offset": -800}))
    ids = [d["id"] for d in rb["dims"]]
    assert lock(vs, ids[0], segment=2)["id"] == ids[1]


def test_3_잠글_수_없는_참조는_명확한_오류로_거절한다(vs):
    ok(vs.run("annot.dim.create", {"id": DM(1), "view": V1, "a": f"wall:{F.W1}#trim.start", "b": f"wall:{F.W1}#trim.end"}))
    e = err(vs.run("annot.dim.lock", {"id": DM(1)}), "CONSTRAINT")
    assert "구속할 수 없다" in e["message"] and e["details"]["ref"].endswith("#trim.start")
    ok(vs.run("annot.dim.create", {"id": DM(2), "view": V1, "a": f"door:{F.D1}#jamb.start", "b": f"door:{F.D1}#jamb.end"}))
    assert "구속할 수 없다" in err(vs.run("annot.dim.lock", {"id": DM(2)}), "CONSTRAINT")["message"]
    ok(vs.run("annot.dim.create", {"id": DM(3), "view": V1, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W3}#axis"}))   # 선 참조는 되지만 같은 참조를 잰 치수는 안 된다
    ok(vs.run("annot.dim.create", {"id": DM(4), "view": V1, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W1}#axis"}))
    assert "같은 참조" in err(vs.run("annot.dim.lock", {"id": DM(4)}), "CONSTRAINT")["message"]
    ok(vs.run("annot.dim.create", {"id": DM(8), "view": V2, "a": f"wall:{F.W1}#base", "b": f"wall:{F.W1}#top", "at": [0, 0]}))   # 벽 높이 참조(top·base)
    assert "구속할 수 없다" in err(vs.run("annot.dim.lock", {"id": DM(8)}), "CONSTRAINT")["message"]
    assert not any("lock" in params(vs, d) for d in (DM(1), DM(2), DM(3), DM(4), DM(8)))   # 거절한 치수는 아무것도 바뀌지 않았다


def test_3_각도_치수와_존재하지_않는_치수는_잠글_수_없다(vs):
    ok(vs.run("grid.create", {"id": G(4), "name": "4", "line": [0, 0, 5000, 5000]}))
    ok(vs.run("annot.dim.create", {"id": DM(6), "view": V1, "a": f"grid:{G(1)}#line", "b": f"grid:{G(4)}#line", "measure": "angle"}))
    assert "거리 치수만" in err(vs.run("annot.dim.lock", {"id": DM(6)}), "CONSTRAINT")["message"]
    assert err(vs.run("annot.dim.lock", {"id": "9" * 22}), "NOT_FOUND")
    assert err(vs.run("annot.dim.lock", {"id": F.W1}), "NOT_FOUND")                          # 치수가 아닌 요소


def test_3_구속된_치수는_다시_묶거나_잠근_채_지울_수_있고_균등은_칸_삭제로_풀린다(vs):
    wdim(vs)
    lock(vs)
    e = err(vs.run("annot.rebind", {"id": DL1, "b": f"wall:{F.W3}#face.right"}))
    assert e["details"]["reason"] == "constrained"
    ok(vs.run("annot.dim.unlock", {"id": DL1}))
    ok(vs.run("annot.rebind", {"id": DL1, "b": f"wall:{F.W3}#face.right"}))                  # 풀면 다시 묶을 수 있다
    r = chain3(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    assert err(vs.run("annot.rebind", {"id": DC1, "b": f"grid:{G(3)}#line"}))["details"]["reason"] == "constrained"
    ok(vs.run("annot.delete", {"id": r["dims"][1]["id"]}))                                   # 칸 하나를 지우면 나머지 칸의 균등도 풀린다
    assert "eq" not in params(vs, DC1)


# ---------------------------------------------------------------- 4. 구속 전파
def test_4_한쪽_벽을_옮기면_잠긴_다른_벽이_같은_양만큼_따라가고_호스팅_문도_간다(vs):
    wdim(vs)
    lock(vs)
    d2 = params(vs, F.D2)["offset"]
    r = vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500})
    assert r["ok"] and axis(vs, F.W1) == [0.0, 500.0, 6000.0, 500.0] and axis(vs, F.W3) == [6000.0, 4500.0, 0.0, 4500.0]
    assert sorted(r["affected"]["modified"]) == sorted([F.W1, F.W3]) and any("치수 구속에 따라 1개" in w for w in r["warnings"])
    assert ok(vs.run("annot.list", {}))["items"][0]["value"] == 4000.0 and params(vs, F.D2)["offset"] == d2          # 거리는 그대로, 문은 호스트를 따라간다
    assert params(vs, DL1)["lock"] == {"d": 4000.0, "u": [0.0, 1.0]}                                              # 잠금 값은 바뀌지 않는다
    ok(vs.run("wall.move", {"id": F.W3, "dx": 0, "dy": -1500}))                              # 반대쪽을 옮겨도 같다(W1 이 따라온다)
    assert axis(vs, F.W3) == [6000.0, 3000.0, 0.0, 3000.0] and axis(vs, F.W1) == [0.0, -1000.0, 6000.0, -1000.0]
    ok(vs.run("wall.move", {"id": F.W1, "dx": 700, "dy": 0}))                                # 선을 따라 옮기면 거리가 그대로라 따라가지 않는다
    assert axis(vs, F.W3) == [6000.0, 3000.0, 0.0, 3000.0]


def test_4_통심선_참조_평면_레벨도_따라간다(vs):
    ok(vs.run("annot.dim.chain", {"id": DM(1), "view": V1, "refs": [f"grid:{G(1)}#line", f"grid:{G(3)}#line"]}))
    lock(vs, DM(1))
    ok(vs.run("grid.move", {"id": G(1), "dx": 250, "dy": 0}))
    assert line_x(vs, G(1)) == -750.0 and line_x(vs, G(3)) == 8250.0
    ok(vs.run("refplane.create", {"id": F.RP1, "name": "기준 A", "line": [-1000, -500, 8000, -500]}))
    ok(vs.run("refplane.create", {"id": F.RP2, "name": "기준 B", "line": [-1000, 1500, 8000, 1500]}))
    ok(vs.run("annot.dim.create", {"id": DM(2), "view": V1, "a": f"refplane:{F.RP1}#line", "b": f"refplane:{F.RP2}#line"}))
    assert lock(vs, DM(2))["lock"]["d"] == 2000.0
    ok(vs.run("refplane.move", {"id": F.RP2, "dx": 0, "dy": 300}))
    assert params(vs, F.RP1)["line"][1] == -200.0 and params(vs, F.RP2)["line"][1] == 1800.0                       # 반대쪽(RP1)이 같은 양만큼
    ok(vs.run("annot.dim.create", {"id": DM(3), "view": V2, "a": f"level:{F.LV1}#elevation", "b": f"level:{LV3}#elevation", "at": [-500, 2000]}))
    lock(vs, DM(3))
    r = ok(vs.run("level.set", {"id": F.LV1, "elevation": -200}))
    assert params(vs, LV3)["elevation"] == 6400.0 and params(vs, F.LV2)["elevation"] == 3300.0 and r["elevation"] == -200.0


def test_4_구속은_연쇄로_전파된다(vs):
    ok(vs.run("annot.dim.chain", {"id": DM(1), "view": V1, "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line"]}))
    ok(vs.run("annot.dim.chain", {"id": DM(2), "view": V1, "refs": [f"grid:{G(2)}#line", f"grid:{G(3)}#line"]}))
    lock(vs, DM(1))
    lock(vs, DM(2))
    r = vs.run("grid.move", {"id": G(1), "dx": -100, "dy": 0})
    assert r["ok"] and (line_x(vs, G(1)), line_x(vs, G(2)), line_x(vs, G(3))) == (-1100.0, 1900.0, 7900.0)
    assert "2개" in r["warnings"][0] and sorted(r["affected"]["modified"]) == sorted([G(1), G(2), G(3)])
    r = vs.run("grid.move", {"id": G(3), "dx": 40, "dy": 0})                                  # 가운데를 건너 반대쪽으로도
    assert (line_x(vs, G(1)), line_x(vs, G(2)), line_x(vs, G(3))) == (-1060.0, 1940.0, 7940.0)


def test_4_두께를_바꿔도_안쪽_면_치수가_유지된다(vs):
    wdim(vs, a="face.left", b="face.left")                                               # W1 의 왼쪽 면(y=100)과 W3 의 왼쪽 면(y=3900): 안쪽 폭
    assert lock(vs)["lock"]["d"] == 3800.0
    ok(vs.run("wall.set", {"id": F.W1, "thickness": 300}))                                   # W1 의 왼쪽 면이 50 올라오니 W3 가 50 올라가 안쪽 폭 유지
    assert axis(vs, F.W3)[1] == 4050.0 and axis(vs, F.W1) == [0.0, 0.0, 6000.0, 0.0]
    assert ok(vs.run("annot.list", {}))["items"][0]["value"] == 3800.0


def test_4_두_벽을_함께_옮기거나_뒤집어도_거리가_그대로면_따라갈_일이_없다(tmp_path):
    outs = []
    for locked in (False, True):
        s = kit.Session(tmp_path / f"n{int(locked)}.dobim")
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build(s)
        if locked:
            wdim(s)
            lock(s)
        ok(s.run("element.mirror", {"ids": [F.W1, F.W3], "axis": [3000, 0, 3000, 1]}))
        ok(s.run("element.rotate", {"ids": [F.W1, F.W3], "center": [0, 0], "angle": 90}))
        outs.append((axis(s, F.W1), axis(s, F.W3)))
        s.close()
    assert outs[0] == outs[1]                                                                # 잠금이 있어도 같은 결과(구속이 한 일은 없다)


def test_4_풀이는_결정적이고_잠그는_순서와_무관하다(tmp_path):
    res = []
    for k, order in enumerate(((1, 2, 3), (3, 1, 2))):
        s = kit.Session(tmp_path / f"d{k}.dobim")
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build(s)
        for i in (1, 2, 3):
            ok(s.run("annot.dim.chain", {"id": DM(i), "view": V1, "refs": [f"grid:{G(i)}#line", f"grid:{G(i % 3 + 1)}#line"]}))
        for i in order:
            lock(s, DM(i))
        r = s.run("grid.move", {"id": G(1), "dx": 120, "dy": 0})
        assert r["ok"], r
        res.append(([line_x(s, G(n)) for n in (1, 2, 3)], r["warnings"], r["affected"]["modified"]))
        s.close()
    assert res[0] == res[1] and res[0][0] == [-880.0, 2120.0, 8120.0]                         # 세 칸이 고리를 이뤄도(중복 구속) 같은 결과


# ---------------------------------------------------------------- 5. 거절
def test_5_양쪽_요소를_모두_바꾸는_편집은_거절하고_아무것도_바꾸지_않는다(vs):
    wdim(vs)
    lock(vs)
    h0 = hashes(vs)
    e = err(vs.run("element.mirror", {"ids": [F.W1, F.W3], "axis": [0, 1000, 1, 1000]}))     # y=1000 에 대한 대칭: 두 벽의 위아래가 뒤바뀐다
    assert e["details"]["reason"] == "overconstrained" and e["details"]["constraint"] == DL1 and "과구속" in e["message"]
    assert hashes(vs) == h0 and axis(vs, F.W1) == [0.0, 0.0, 6000.0, 0.0]
    e = err(vs.run("wall.set", {"id": F.W1, "axis": [0, 0, 6000, 1000]}))                    # 평행이 깨진다
    assert e["details"]["reason"] == "skew" and hashes(vs) == h0
    e = err(vs.run("element.rotate", {"ids": [F.W1], "center": [0, 0], "angle": 90}))
    assert e["details"]["reason"] == "skew" and hashes(vs) == h0


def test_5_같은_벽의_두_면을_잠그면_두께를_못_바꾼다(vs):
    wdim(vs, did=DM(1), a="face.left", b="face.right", wb=F.W1)
    assert lock(vs, DM(1))["lock"]["d"] == 200.0
    e = err(vs.run("wall.set", {"id": F.W1, "thickness": 250}))
    assert e["details"]["reason"] == "overconstrained" and params(vs, F.W1)["thickness"] == 200.0


def test_5_고리_구속은_일관되면_통과하고_어긋나면_거절한다(vs):
    ok(vs.run("wall.create", {"id": "1" + "0" * 20 + "5", "level": F.LV1, "axis": [0, 2000, 6000, 2000], "thickness": 200, "height": 3000}))
    wm = "1" + "0" * 20 + "5"
    wdim(vs, did=DM(1), wb=wm)                                                               # W1(y=0) - 가운데 벽(y=2000)
    wdim(vs, did=DM(2), wa=wm, wb=F.W3)                                                      # 가운데 벽 - W3(y=4000)
    wdim(vs, did=DM(3))                                                                      # W1 - W3 (중복)
    for i in (1, 2, 3):
        lock(vs, DM(i))
    ok(vs.run("wall.move", {"id": wm, "dx": 0, "dy": 100}))                                  # 가운데를 옮기면 양쪽이 따라가 모두 일관
    assert (axis(vs, F.W1)[1], axis(vs, wm)[1], axis(vs, F.W3)[1]) == (100.0, 2100.0, 4100.0)
    h0 = hashes(vs)
    e = err(vs.run("element.mirror", {"ids": [F.W1, wm], "axis": [0, 1000, 1, 1000]}))       # 두 벽을 뒤집어 W3 가 따라갈 수 없다
    assert e["details"]["reason"] == "overconstrained" and hashes(vs) == h0


def test_5_따라갈_요소를_옮길_수_없으면_편집을_거절한다(vs):
    wdim(vs)
    lock(vs)
    r = vs.eng.st.el[F.W3]                                                                   # 가져온 파일에서 분리(동결)된 벽을 흉내 낸다
    vs.eng.st.apply_el(F.W3, r, dict(r, origin="detached"))
    h0 = {k: v for k, v in vs.eng.hashes().items() if k != "rev"}
    e = err(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
    assert e["details"]["reason"] == "follower_blocked" and e["details"]["element"] == F.W3 and e["details"]["cause"] == "ELEMENT_FROZEN"
    assert axis(vs, F.W1) == [0.0, 0.0, 6000.0, 0.0] and h0 == {k: v for k, v in vs.eng.hashes().items() if k != "rev"}


def test_5_이미_어긋난_구속과_겹치면_잠금을_걸_수_없다(vs):
    wdim(vs)
    lock(vs)
    r = vs.eng.st.el[F.W1]
    vs.eng.st.apply_el(F.W1, r, dict(r, params=dict(r["params"], axis=[0.0, 300.0, 6000.0, 300.0])))   # 구속을 거치지 않은 변경(병합·가져오기 뒤처럼)
    wdim(vs, did=DM(2), wb=F.W3, a="face.left", b="face.left")
    e = err(vs.run("annot.dim.lock", {"id": DM(2)}))
    assert e["details"]["reason"] == "violated" and "이미" in e["message"] and "lock" not in params(vs, DM(2))


def test_5_배치에서_둘째_명령이_구속을_어기면_전체가_되돌아간다(vs):
    wdim(vs)
    lock(vs)
    h0 = hashes(vs)
    r = vs.batch([{"command": "wall.move", "args": {"id": F.W1, "dx": 0, "dy": 100}},
                  {"command": "element.rotate", "args": {"ids": [F.W3], "center": [0, 0], "angle": 90}}])
    e = err(r)
    assert e["path"].startswith("/commands/1") and hashes(vs) == h0 and axis(vs, F.W1) == [0.0, 0.0, 6000.0, 0.0]
    r = vs.batch([{"command": "wall.move", "args": {"id": F.W1, "dx": 0, "dy": 100}}, {"command": "wall.move", "args": {"id": F.W3, "dx": 0, "dy": 50}}])
    assert r["ok"] and axis(vs, F.W1)[1] == 150.0 and axis(vs, F.W3)[1] == 4150.0              # 명령마다 구속을 푼다


def test_5_미리보기는_따라가는_요소를_보이고_바꾸지_않는다(vs):
    wdim(vs)
    lock(vs)
    h0 = hashes(vs)
    r = vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}, dry_run=True)
    assert r["ok"] and r["dry_run"] and sorted(r["affected"]["modified"]) == sorted([F.W1, F.W3]) and r["warnings"]
    assert hashes(vs) == h0 and axis(vs, F.W3) == [6000.0, 4000.0, 0.0, 4000.0]


def test_5_실행_취소와_다시_실행은_따라간_요소까지_함께_되돌린다(vs):
    wdim(vs)
    lock(vs)
    h0 = hashes(vs)
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
    h1 = hashes(vs)
    ok(vs.run("history.undo", {}))
    assert hashes(vs) == h0 and axis(vs, F.W3) == [6000.0, 4000.0, 0.0, 4000.0]
    ok(vs.run("history.redo", {}))
    assert hashes(vs) == h1 and axis(vs, F.W3)[1] == 4500.0


def test_5_옮긴_뒤에도_전체_재생_새로_열기가_같다(tmp_path):
    s = kit.Session(tmp_path / "f.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build(s)
        wdim(s)
        lock(s)
        chain3(s)
        ok(s.run("annot.dim.eq.set", {"id": DC1}))
        ok(s.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
        ok(s.run("grid.move", {"id": G(1), "dx": -400, "dy": 0}))
        ok(s.run("level.set", {"id": F.LV2, "elevation": 3400}))
        c = kit.full_check(s, tmp_path, validate=True)
        assert c["ok"], c["diffs"]                                                           # 증분 = 기준 그래프·전체 재생(구속 풀이도 같은 결과)·새로 열기·IFC 유효
    finally:
        s.close()


# ---------------------------------------------------------------- 6. 균등(EQ)
def test_6_균등을_켜면_가운데_참조를_양_끝_사이_같은_간격으로_옮긴다(vs):
    chain3(vs)
    assert (line_x(vs, G(1)), line_x(vs, G(2)), params(vs, F.W2)["axis"][0]) == (-1000.0, 2000.0, 6000.0)
    r = ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    assert r["on"] is True and r["moved"] == [G(2)] and r["show"] == "eq" and len(r["cells"]) == 2
    assert line_x(vs, G(2)) == 2500.0 and all(params(vs, c)["eq"] == "eq" for c in r["cells"])
    vals = [i["value"] for i in ok(vs.run("annot.list", {}))["items"]]
    assert vals == [3500.0, 3500.0]
    assert ok(vs.run("annot.dim.eq.set", {"id": DC1}))["moved"] == []                         # 이미 같은 간격이면 옮길 것이 없다(멱등)


def test_6_끝_참조를_옮기면_가운데가_다시_같은_간격이_된다(vs):
    chain3(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    r = vs.run("grid.move", {"id": G(1), "dx": -600, "dy": 0})
    assert r["ok"] and line_x(vs, G(2)) == 2200.0 and r["warnings"] and G(2) in r["affected"]["modified"]
    r = vs.run("wall.move", {"id": F.W2, "dx": 900, "dy": 0})                                  # 반대쪽 끝
    assert r["ok"] and line_x(vs, G(2)) == (-1600.0 + 6900.0) / 2.0
    ok(vs.run("annot.dim.eq.set", {"id": DC1, "on": False}))                                  # 끄면 다시 자유롭다
    ok(vs.run("grid.move", {"id": G(1), "dx": 100, "dy": 0}))
    assert line_x(vs, G(2)) == 2650.0


def test_6_가운데_참조를_직접_옮기는_편집은_거절한다(vs):
    chain3(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    h0 = hashes(vs)
    e = err(vs.run("grid.move", {"id": G(2), "dx": 100, "dy": 0}))
    assert e["details"]["reason"] == "overconstrained" and e["details"]["kind"] == "eq" and e["details"]["element"] == G(2)
    assert hashes(vs) == h0


def test_6_도면_글은_EQ이고_show가_value면_값이며_자물쇠는_그리지_않는다(vs):
    r = chain3(vs)
    before = draws(vs)
    assert [before[d["id"]][5] for d in r["dims"]] == ["3000", "4000"]
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    after = draws(vs)
    assert [after[d["id"]][5] for d in r["dims"]] == ["EQ", "EQ"]
    assert all(len(after[d["id"]]) == len(before[d["id"]]) == 8 for d in r["dims"])
    ok(vs.run("annot.dim.eq.set", {"id": DC1, "show": "value"}))
    assert [draws(vs)[d["id"]][5] for d in r["dims"]] == ["3500", "3500"]
    ok(vs.run("annot.dim.eq.set", {"id": DC1, "on": False}))
    wdim(vs)
    d0 = draws(vs)[DL1]
    lock(vs)
    assert draws(vs)[DL1] == d0                                                              # 잠금 표시는 도면 항목에 없다(Revit 도 인쇄하지 않는다)


def test_6_칸_하나를_지우면_나머지_균등도_풀린다(vs):
    r = chain3(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    ok(vs.run("annot.delete", {"id": r["dims"][0]["id"]}))
    assert "eq" not in params(vs, r["dims"][1]["id"])
    ok(vs.run("grid.move", {"id": G(2), "dx": 100, "dy": 0}))                                  # 풀렸으니 자유롭다
    assert ok(vs.run("constraint.list", {}))["items"] == []


def test_6_균등은_레벨_높이_연속_치수에도_된다(vs):
    r = ok(vs.run("annot.dim.chain", {"id": DM(1), "view": V2, "at": [-500, 2000], "refs": [f"level:{F.LV1}#elevation", f"level:{F.LV2}#elevation", f"level:{LV3}#elevation"]}))
    assert [d["value"] for d in r["dims"]] == [3300.0, 3300.0]
    ok(vs.run("level.set", {"id": LV3, "elevation": 7000}))
    out = ok(vs.run("annot.dim.eq.set", {"id": DM(1)}))
    assert out["moved"] == [F.LV2] and params(vs, F.LV2)["elevation"] == 3500.0
    ok(vs.run("level.set", {"id": F.LV1, "elevation": -500}))
    assert params(vs, F.LV2)["elevation"] == 3250.0
    assert [draws(vs, V2)[d["id"]][5] for d in r["dims"]] == ["EQ", "EQ"]


def test_6_균등과_잠금이_함께_있으면_끝을_옮기는_편집이_두_구속의_충돌로_거절된다(vs):
    chain3(vs)
    ok(vs.run("grid.move", {"id": G(2), "dx": 500, "dy": 0}))                                  # 간격을 3500·3500 으로 먼저 맞춘다
    lock(vs, DC1, segment=1)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    assert line_x(vs, G(2)) == 2500.0
    h0 = hashes(vs)
    e = err(vs.run("grid.move", {"id": G(1), "dx": -100, "dy": 0}))                           # 잠금은 G2 를 같이 옮기고 균등은 G2 를 가운데에 두려 한다: 풀이가 모순을 알린다
    assert e["details"]["reason"] == "overconstrained" and hashes(vs) == h0
    ok(vs.run("annot.dim.unlock", {"id": DC1, "segment": 1}))
    ok(vs.run("grid.move", {"id": G(1), "dx": -100, "dy": 0}))                                # 잠금을 풀면 균등만 남아 통과
    assert line_x(vs, G(2)) == 2450.0


def test_6_균등으로_묶을_수_없는_묶음은_거절한다(vs):
    wdim(vs)
    assert "연속(chain)" in err(vs.run("annot.dim.eq.set", {"id": DL1}), "CONSTRAINT")["message"]        # 연속 치수 묶음이 아닌 치수
    rb = ok(vs.run("annot.dim.chain", {"view": V1, "mode": "baseline", "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line", f"grid:{G(3)}#line"]}))
    assert "연속(chain)" in err(vs.run("annot.dim.eq.set", {"id": rb["dims"][0]["id"]}), "CONSTRAINT")["message"]
    ok(vs.run("annot.dim.chain", {"id": DM(1), "view": V1, "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line"]}))
    assert "둘 이상" in err(vs.run("annot.dim.eq.set", {"id": DM(1)}), "CONSTRAINT")["message"]      # 칸이 하나
    r = ok(vs.run("annot.dim.chain", {"id": DM(2), "view": V1, "refs": [f"wall:{F.W1}#trim.start", f"door:{F.D1}#center", f"wall:{F.W1}#trim.end"]}))
    e = err(vs.run("annot.dim.eq.set", {"id": DM(2)}), "CONSTRAINT")
    assert "점 참조" in e["hint"] and all("eq" not in params(vs, d["id"]) for d in r["dims"])  # 점 참조(문 중심)는 지원하지 않는다
    ok(vs.run("annot.dim.chain", {"id": DM(3), "view": V1, "refs": [f"wall:{F.W1}#axis", f"wall:{F.W1}#face.left", f"wall:{F.W3}#axis"]}))
    assert "두 번" in err(vs.run("annot.dim.eq.set", {"id": DM(3)}), "CONSTRAINT")["message"]           # 같은 벽이 두 번


# ---------------------------------------------------------------- 7. 구속 목록
def test_7_구속_목록은_상태와_어긋남을_낸다(vs):
    assert ok(vs.run("constraint.list", {}))["items"] == []
    wdim(vs)
    lock(vs)
    chain3(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1}))
    items = ok(vs.run("constraint.list", {}))["items"]
    assert [(i["kind"], i["status"]) for i in items] == [("lock", "ok"), ("eq", "ok")] and items[0]["locked"] == 4000.0 and items[0]["error_mm"] == 0.0
    assert items[1]["id"] == DC1 and items[1]["show"] == "eq" and len(items[1]["cells"]) == 2
    r = vs.eng.st.el[F.W1]                                                                   # 구속을 거치지 않은 변경: 어긋남
    vs.eng.st.apply_el(F.W1, r, dict(r, params=dict(r["params"], axis=[0.0, 300.0, 6000.0, 300.0])))
    it = ok(vs.run("constraint.list", {"kind": "lock"}))["items"][0]
    assert it["status"] == "violated" and it["error_mm"] == -300.0
    assert [i["id"] for i in ok(vs.run("constraint.list", {"status": "violated"}))["items"]] == [DL1]
    ok(vs.run("element.delete", {"id": F.W3}))
    assert ok(vs.run("constraint.list", {"kind": "lock"}))["items"][0]["status"] == "orphan"
    assert ok(vs.run("constraint.list", {"view": V2}))["items"] == []


def test_7_구속_목록은_쪽을_나눠_이어_읽을_수_있다(vs):
    for i in (1, 2, 3):
        ok(vs.run("annot.dim.chain", {"id": DM(i), "view": V1, "refs": [f"grid:{G(i)}#line", f"grid:{G(i % 3 + 1)}#line"]}))
        lock(vs, DM(i))
    got, cur = [], None
    for _ in range(5):
        r = vs.run("constraint.list", {"limit": 1, **({"cursor": cur} if cur else {})})
        got += [i["id"] for i in ok(r)["items"]]
        cur = r["page"]["next_cursor"]
        if not cur:
            break
    assert got == [DM(1), DM(2), DM(3)] and [i["id"] for i in ok(vs.run("constraint.list", {"limit": 10}))["items"]] == got
    assert err(vs.run("constraint.list", {"cursor": "###"}), "SCHEMA_INVALID")


# ---------------------------------------------------------------- 8. 저장·IFC·정의 검사
def test_8_저장하고_다시_열어도_구속이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build(s)
        wdim(s)
        lock(s)
        chain3(s)
        ok(s.run("annot.dim.eq.set", {"id": DC1}))
        h = hashes(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and s.eng.st.cons                                              # 색인도 다시 만들어진다
        ok(s.run("wall.move", {"id": F.W1, "dx": 0, "dy": 200}))
        assert axis(s, F.W3)[1] == 4200.0
        ok(s.run("grid.move", {"id": G(1), "dx": -300, "dy": 0}))
        assert line_x(s, G(2)) == 2350.0
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def test_8_IFC_왕복은_구속을_되살리고_해시가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        build(types.SimpleNamespace(run=b.run))
        ok(b.run("annot.dim.create", {"id": DL1, "view": V1, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W3}#axis"}))
        ok(b.run("annot.dim.lock", {"id": DL1}))
        ok(b.run("annot.dim.chain", {"id": DC1, "view": V1, "refs": [f"grid:{G(1)}#line", f"grid:{G(2)}#line", f"wall:{F.W2}#axis"]}))
        ok(b.run("annot.dim.eq.set", {"id": DC1, "show": "value"}))
        ok(b.run("annot.dim.chain", {"id": DM(9), "view": V2, "at": [-500, 2000], "refs": [f"level:{F.LV1}#elevation", f"level:{F.LV2}#elevation", f"level:{LV3}#elevation"]}))
        ok(b.run("annot.dim.lock", {"id": DM(9), "segment": 2}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("constraint.list", {}, project="imp.dobim")["result"] == b.run("constraint.list", {})["result"] and len(b.run("constraint.list", {})["result"]["items"]) == 3
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _ifc_errors(ifcopenshell.open(str(out))) == []                                 # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []   # IFC2X3 검증 오류 0
        f = ifcopenshell.open(str(out))                                                       # 구속은 DoBIM_Defs 의 치수 정의 JSON 안에 있다(IFC 표준 표현 없음)
        props = {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.Name in (DL1, DC1)}
        assert props[DL1]["params"]["lock"] == {"d": 4000.0, "u": [0.0, 1.0]} and props[DC1]["params"]["eq"] == "value"
        # 가져온 프로젝트에서도 구속이 그대로 동작한다
        ok(b.run("wall.move", {"id": F.W1, "dx": 0, "dy": 300}, project="imp.dobim"))
        assert b.env.engine("imp.dobim").st.el[F.W3]["params"]["axis"][1] == 4300.0
    finally:
        b.close()


def test_8_변조하거나_범위를_벗어난_구속_정의는_되살리지_않는다():
    eid = "9" * 22
    base = {"name": "D", "view": V1, "a": f"wall:{F.W1}#axis", "b": f"wall:{F.W3}#axis", "off": 600.0, "home": [3000.0, 2000.0], "dirs": {"a": [1.0, 0.0], "b": [-1.0, 0.0]}}

    def parse(extra, **over):
        p = {**base, **extra}
        p.update(over)
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "dim", "family_id": "annot.dim", "params": p}))
    assert parse({"lock": {"d": 4000.0, "u": [0.0, 1.0]}})["params"]["lock"]["d"] == 4000.0
    assert parse({"lock": {"d": 3300.0}, "at": [0.0, 0.0]}, a=f"level:{F.LV1}#elevation", b=f"level:{F.LV2}#elevation")                  # 높이 잠금
    for bad in ({"lock": {"d": -1.0, "u": [0.0, 1.0]}}, {"lock": {"d": 1.0, "u": [0.0, 2.0]}}, {"lock": {"d": 1.0, "x": 1}}, {"lock": {"d": float("1e12"), "u": [0.0, 1.0]}},
                {"lock": {"u": [0.0, 1.0]}}, {"lock": 3}, {"lock": {"d": 4000.0}}, {"lock": {"d": 1.0, "u": [0.0, 1.0]}, "measure": "angle"}, {"eq": "x"}, {"eq": 1},
                {"eq": "eq"}):                                                              # 마지막: 연속(chain) 묶음이 아닌 치수에 균등
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):                                                         # 구속할 수 없는 참조(점)에 잠금
        parse({"lock": {"d": 1.0, "u": [0.0, 1.0]}}, a=f"wall:{F.W1}#trim.start")
    with pytest.raises(ValueError):                                                         # 높이 참조인데 평면 방향(u)
        parse({"lock": {"d": 3300.0, "u": [0.0, 1.0]}, "at": [0.0, 0.0]}, a=f"level:{F.LV1}#elevation", b=f"level:{F.LV2}#elevation")
    assert K.row_params_error("dim", {**base, "group": eid, "gk": "chain", "along": [1.0, 0.0], "dl": [0.0, 0.0], "eq": "eq"}) is None
    assert K.row_params_error("dim", {**base, "group": eid, "gk": "baseline", "along": [1.0, 0.0], "dl": [0.0, 0.0], "eq": "eq"}) is not None


# ---------------------------------------------------------------- 9. 하위호환
def test_9_구속이_없으면_구속_해석을_부르지_않고_이동_결과가_이전과_같다(vs, monkeypatch):
    called = []
    monkeypatch.setattr(DC, "enforce", lambda ctx, name: called.append(name))
    wdim(vs)                                                                                 # 잠그지 않은 치수는 구속이 아니다
    chain3(vs)
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
    ok(vs.run("grid.move", {"id": G(1), "dx": 100, "dy": 0}))
    ok(vs.run("level.set", {"id": F.LV1, "elevation": -100}))
    ok(vs.run("element.mirror", {"ids": [F.W1], "axis": [0, 1000, 1, 1000]}))
    assert called == [] and not vs.eng.st.cons
    assert axis(vs, F.W3) == [6000.0, 4000.0, 0.0, 4000.0] and line_x(vs, G(2)) == 2000.0 and params(vs, F.LV2)["elevation"] == 3300.0
    assert "lock" not in params(vs, DL1) and "eq" not in params(vs, DC1)


def test_9_잠금을_걸었다_풀면_의도_IFC_파생값_해시가_처음과_같다(vs):
    wdim(vs)
    chain3(vs)
    h0 = hashes(vs)
    lock(vs)
    ok(vs.run("annot.dim.eq.set", {"id": DC1, "show": "value"}))
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))
    assert hashes(vs) != h0
    ok(vs.run("history.undo", {}))
    ok(vs.run("annot.dim.eq.set", {"id": DC1, "on": False}))
    ok(vs.run("annot.dim.unlock", {"id": DL1}))
    assert line_x(vs, G(2)) == 2500.0 and hashes(vs) != h0                                    # 균등을 켜며 옮긴 통심선은 되돌아가지 않는다(의도한 편집)
    ok(vs.run("grid.move", {"id": G(2), "dx": -500, "dy": 0}))
    assert hashes(vs) == h0 and not vs.eng.st.cons


def test_9_구속을_쓰지_않은_치수_행의_키와_도면은_그대로다(vs):
    r = chain3(vs)
    wdim(vs)
    before = {d: dict(params(vs, d)) for d in [DL1] + [x["id"] for x in r["dims"]]}
    assert all(not ({"lock", "eq"} & set(p)) for p in before.values())
    d0 = draws(vs)
    ok(vs.run("annot.dim.unlock", {"id": DL1}))                                               # 풀 것이 없으면 아무것도 바뀌지 않는다
    assert {d: dict(params(vs, d)) for d in before} == before and draws(vs) == d0
    assert ok(vs.run("annot.check", {}))["problems"] == 0


def test_9_레지스트리_명령과_스키마(vs):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    for n, kind, risk in (("annot.dim.lock", "mutation", "write"), ("annot.dim.unlock", "mutation", "write"), ("annot.dim.eq.set", "mutation", "write"), ("constraint.list", "query", "read")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "annot.dim"
    assert "id" in reg["annot.dim.chain"].args_model.model_fields and EXIT_CODES["DIM_CONSTRAINT"] == 1
    assert DC.EQ_SHOWS == K.DIM_EQ_SHOWS == ("eq", "value")
    assert err(vs.run("annot.dim.lock", {"id": DL1, "extra": 1}), "SCHEMA_INVALID") and err(vs.run("annot.dim.eq.set", {"id": DC1, "show": "x"}), "SCHEMA_INVALID")


def test_9_뷰_복제는_구속도_복사하고_복사본도_같은_구속이다(vs):
    wdim(vs)
    lock(vs)
    r = ok(vs.run("view.duplicate", {"id": V1, "mode": "detailing"}))
    items = ok(vs.run("constraint.list", {}))["items"]
    assert len(items) == 2 and {i["status"] for i in items} == {"ok"}
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 500}))                                  # 같은 구속이 둘이어도 결과는 같다(양쪽 모두 만족)
    assert axis(vs, F.W3)[1] == 4500.0 and {i["status"] for i in ok(vs.run("constraint.list", {}))["items"]} == {"ok"} and r
