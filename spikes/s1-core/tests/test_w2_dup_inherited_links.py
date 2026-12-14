# SPDX-License-Identifier: MPL-2.0
"""W2 쉰여덟 번째 PR(115.11 후속: 종속 뷰의 직접 링크 중복 경고).

종속 뷰는 부모 뷰의 CAD 링크를 이어받아 그린다(115절). 같은 링크를 cad.copy_to_view·cad.link 로 종속 뷰에 직접 또 두면 같은 선이 두 번 그려지는데 알 방법이 없었다.
1. 기준: 중복이 없는 프로젝트(링크 없음·종속 뷰 없음·직접 링크 없음·다른 링크)의 응답 키·경고·그림 항목·SVG·DXF 는 그대로. 중복이 있어도 그림 항목은 그대로(이중 그림 제거는 범위 밖)
2. "같은 링크" 판정: 원본 해시·단위·맞춤·층·오프셋·회전·회전 기준점이 모두 같을 때. 이름·경로·clip 은 보지 않는다. 한 값만 달라도 같지 않다
3. 알리는 곳: cad.copy_to_view(경고 + duplicates_inherited)·cad.link·cad.set(경고)·cad.list(항목 키 + 경고)·도면 내보내기(경고). 거절하지 않는다
4. 여러 링크·여러 종속 뷰·부모 쪽 보기(duplicated_by)·되돌리기·분리·저장 다시 열기
5. 레지스트리·예시
합성 데이터만 쓴다."""
import pytest

import kit  # noqa: F401
from dobim_core import cadlink as CL
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import registry
from test_w2_cad_import import LINE, MM, dxf, export, hashes, items, lines, link, ok, params, put, reopen
from test_w2_dependent_view_links import CROP, V, mk_dep


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def wide():
    return dxf(LINE("A", (0, 500), (6000, 500)), LINE("B", (0, 900), (6000, 900)), header=MM)


def setup(vb, **kw):
    """부모 뷰의 링크 a(층 A·B) + 종속 뷰 dep(자르기 CROP). a 와 dep 를 돌려준다."""
    a = link(vb, "a.dxf", wide(), **kw)["id"]
    return a, mk_dep(vb)


def warns(r):
    return [w for w in r["warnings"] if "같은 선이 두 번" in w]


def copy(vb, a, dep, **kw):
    return vb.run("cad.copy_to_view", {"id": a, "view": dep, **kw})


def dup_state(vb):
    return CL.duplicate_map(vb.eng.st)


# ---------------------------------------------------------------- 1. 기준
def test_1_링크가_없거나_종속_뷰가_없으면_응답_키와_경고가_이전과_같다(vb):
    r = vb.run("cad.list", {})
    assert r["ok"] and r["result"]["items"] == [] and warns(r) == []
    a = link(vb, "a.dxf", wide())
    assert set(a) == {"id", "name", "view", "path", "unit", "unit_source", "align", "sha256", "layers", "prims", "extents_mm"}                # 새 키가 없다
    r = vb.run("cad.list", {})
    assert set(r["result"]["items"][0]) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims"} and warns(r) == []
    assert dup_state(vb) == {} and CL.view_duplicates(vb.eng.st, V) == {}


def test_1_종속_뷰에_직접_링크가_없으면_경고가_없다(vb):
    a, dep = setup(vb)
    r = vb.run("cad.list", {})
    assert warns(r) == [] and set(r["result"]["items"][0]) == {"id", "name", "view", "path", "unit", "align", "layers", "rev", "status", "prims", "inherited_by"}
    assert warns(export(vb, "w.svg", dep)[0]) == [] and dup_state(vb) == {}


def test_1_다른_원본이나_다른_배치의_직접_링크는_중복이_아니다(vb):
    a, dep = setup(vb)
    put(vb, "other.dxf", dxf(LINE("A", (0, 100), (6000, 100)), header=MM))
    r1 = vb.run("cad.link", {"view": dep, "path": "other.dxf"})                                                    # 다른 원본(해시가 다르다)
    r2 = vb.run("cad.link", {"view": dep, "path": "a.dxf", "offset": [500, 0]})                                    # 같은 원본 다른 배치
    assert r1["ok"] and r2["ok"] and warns(r1) == [] and warns(r2) == [] and "duplicates_inherited" not in r2["result"]
    assert dup_state(vb) == {} and warns(vb.run("cad.list", {})) == [] and warns(export(vb, "w.svg", dep)[0]) == []


def test_1_일반_뷰로_복사하면_경고가_없다(vb):
    a, _ = setup(vb)
    ok(vb.run("view.create", {"id": F.V2, "name": "2F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    r = copy(vb, a, F.V2)
    assert r["ok"] and warns(r) == [] and set(r["result"]) == {"id", "source", "view", "name"}


def test_1_부모에_같은_링크가_없는_종속_뷰는_중복이_아니다(vb):
    a, dep = setup(vb)
    ok(vb.run("view.create", {"id": F.V2, "name": "2F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    dep2 = mk_dep(vb, view=F.V2)
    r = copy(vb, a, dep2)                                                                                          # a 는 V 의 링크다: dep2 의 부모(F.V2)에는 이어받는 링크가 없다
    assert r["ok"] and warns(r) == [] and "duplicates_inherited" not in r["result"] and dup_state(vb) == {}
    b = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))["id"]                                              # 부모(F.V2)에 같은 링크가 생기면 그때부터 dep2 의 직접 링크가 겹친다
    assert dup_state(vb) == {r["result"]["id"]: [b]}


def test_1_복사본이_부모의_링크와_같은_그림이면_원본이_어느_뷰의_것이든_알린다(vb):
    a, dep = setup(vb)
    ok(vb.run("view.create", {"id": F.V2, "name": "2F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    b = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))["id"]                                              # 다른 뷰의 같은 링크
    r = copy(vb, b, dep)
    assert r["ok"] and r["result"]["duplicates_inherited"] == [a] and len(warns(r)) == 1                            # 비교 대상은 복사한 링크의 그림과 종속 뷰가 이어받는 링크다


def test_1_중복이_있어도_그림_항목은_그대로다_이중_그림_제거는_범위_밖(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    assert dup_state(vb) == {c: [a]}
    vb.eng.sync()
    drawn = [it for it in vb.eng.g.q(DR.view_drafts, dep) if it[2].startswith("CAD-")]
    inh = list(vb.eng.g.q(DR.cad_items_in, dep, a))
    own = items(vb, c)
    assert inh and own and [it for it in drawn if it[1] == a] == inh and [it for it in drawn if it[1] == c] == own      # 상속(자른 선)과 직접(자르지 않은 선)이 모두 그려진다
    assert len(lines(drawn)) == len(lines(inh)) + len(lines(own))
    s0 = export(vb, "w.svg", dep)[1]
    ok(vb.run("cad.set", {"id": c, "name": "다른 이름"}))
    assert export(vb, "w2.svg", dep)[1] == s0                                                                      # 경고는 그림을 바꾸지 않는다(이름은 그림이 아니다)


def test_1_부모_뷰_출력은_중복이_생겨도_같다(vb):
    a, dep = setup(vb)
    r0, svg0 = export(vb, "p0.svg", V)
    ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    r1, svg1 = export(vb, "p1.svg", V)
    assert svg1 == svg0 and warns(r0) == [] and warns(r1) == []                                                    # 부모 뷰를 내보낼 때는 경고하지 않는다(경고는 중복이 그려지는 종속 뷰에서)


# ---------------------------------------------------------------- 2. "같은 링크" 판정
def test_2_복사본은_같은_링크이고_경고와_duplicates_inherited_를_싣는다(vb):
    a, dep = setup(vb)
    r = copy(vb, a, dep)
    assert r["ok"] and r["result"]["duplicates_inherited"] == [a] and len(warns(r)) == 1
    c = r["result"]["id"]
    assert a in warns(r)[0] and c in warns(r)[0] and "cad.unlink" in warns(r)[0] and "종속 뷰의 CAD 링크" in warns(r)[0]
    assert dup_state(vb) == {c: [a]}


@pytest.mark.parametrize("edit,same", [
    ({"name": "이름만 다르다"}, True), ({"clip": True}, True),                                                      # 이름·clip 은 그림 모양을 정하지 않는다
    ({"offset": [10, 0]}, False), ({"offset": [0, -5]}, False), ({"rotation": 30}, False), ({"unit": "m"}, False), ({"unit": "cm"}, False),
    ({"align": "center"}, False), ({"layers": ["A"]}, False), ({"layers": ["B"]}, False), ({"layers": ["A", "B"]}, False),        # 층 키가 없는 것과 모든 층을 고른 것은 같다고 보지 않는다
    ({"rotation": 30, "pivot": "center"}, False)])
def test_2_한_값만_달라도_같은_링크가_아니다(vb, edit, same):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    r = vb.run("cad.set", {"id": c, **edit})
    assert r["ok"] and (len(warns(r)) == 1) is same, (edit, r["warnings"])
    assert (dup_state(vb) == {c: [a]}) is same
    row = [x for x in ok(vb.run("cad.list", {"view": dep}))["items"] if x["id"] == c][0]
    assert ("duplicates_inherited" in row) is same


def test_2_같은_배치를_부모에도_주면_다시_같아진다_부모를_고쳐도_알린다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    ok(vb.run("cad.set", {"id": c, "rotation": 30}))
    assert dup_state(vb) == {}
    r = vb.run("cad.set", {"id": a, "rotation": 30})                                                               # 부모 쪽을 고쳐 같아지면 상대(직접 링크)를 알린다
    assert r["ok"] and len(warns(r)) == 1 and c in warns(r)[0] and a in warns(r)[0] and dup_state(vb) == {c: [a]}
    r = vb.run("cad.set", {"id": a, "rotation": 40})
    assert warns(r) == [] and dup_state(vb) == {}


def test_2_회전_기준점이_다르면_다르고_같으면_같다(vb):
    a, dep = setup(vb, rotation=30, pivot="center")
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    assert dup_state(vb) == {c: [a]}
    ok(vb.run("cad.set", {"id": c, "pivot": "origin"}))
    assert dup_state(vb) == {}
    ok(vb.run("cad.set", {"id": c, "pivot": [100, 0]}))
    ok(vb.run("cad.set", {"id": a, "pivot": [100, 0]}))
    assert dup_state(vb) == {c: [a]}


def test_2_경로가_달라도_내용이_같으면_같은_링크다_내용이_다르면_아니다(vb):
    a, dep = setup(vb)
    put(vb, "copy.dxf", wide())                                                                                    # 같은 바이트의 다른 파일
    r = vb.run("cad.link", {"view": dep, "path": "copy.dxf"})
    assert r["ok"] and len(warns(r)) == 1 and params(vb, a)["sha256"] == params(vb, r["result"]["id"])["sha256"]
    put(vb, "diff.dxf", dxf(LINE("A", (0, 500), (6000, 500)), header=MM))
    r2 = vb.run("cad.link", {"view": dep, "path": "diff.dxf"})
    assert r2["ok"] and warns(r2) == []


def test_2_판정_함수는_SAME_KEYS_만_본다():
    base = {"name": "a", "view": "v", "path": "a.dxf", "sha256": "0" * 64, "bytes": 10, "unit": "mm", "align": "internal", "rev": 1}
    assert CL.SAME_KEYS == ("sha256", "unit", "align", "layers", "offset", "rotation", "pivot")
    assert CL.same_drawing(base, {**base, "name": "b", "view": "w", "path": "z.dxf", "bytes": 99, "rev": 7, "clip": True})
    for k, v in (("sha256", "1" * 64), ("unit", "m"), ("align", "center"), ("layers", ["A"]), ("offset", [1, 0]), ("rotation", 5.0), ("pivot", "origin")):
        assert not CL.same_drawing(base, {**base, k: v}), k
    assert CL.same_drawing({**base, "layers": ["A"]}, {**base, "layers": ["A"]}) and not CL.same_drawing({**base, "layers": ["A"]}, base)


# ---------------------------------------------------------------- 3. 알리는 곳
def test_3_cad_link_가_종속_뷰에_같은_링크를_직접_두면_경고한다_거절하지_않는다(vb):
    a, dep = setup(vb)
    r = vb.run("cad.link", {"view": dep, "path": "a.dxf"})
    assert r["ok"] and len(warns(r)) == 1 and r["result"]["id"] in warns(r)[0]
    assert dup_state(vb) == {r["result"]["id"]: [a]}


def test_3_cad_list_는_항목_키와_경고로_알린다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    r = vb.run("cad.list", {})
    by = {x["id"]: x for x in r["result"]["items"]}
    assert by[c]["duplicates_inherited"] == [a] and by[a]["duplicated_by"] == [c] and "duplicated_by" not in by[c] and "duplicates_inherited" not in by[a]
    assert len(warns(r)) == 1 and c in warns(r)[0]
    rd = vb.run("cad.list", {"view": dep})
    assert rd["result"]["inherited"] == [a] and rd["result"]["items"][0]["duplicates_inherited"] == [a] and len(warns(rd)) == 1
    rp = vb.run("cad.list", {"view": V})
    assert rp["result"]["items"][0]["duplicated_by"] == [c] and len(warns(rp)) == 1                                 # 부모 뷰만 봐도 알린다


def test_3_도면_내보내기는_종속_뷰만_경고한다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    r, _ = export(vb, "w.svg", dep)
    assert len(warns(r)) == 1 and c in warns(r)[0]
    for ext in ("dxf", "pdf", "png"):                                                                              # 어느 형식이든 같은 경고 경로
        r2, _ = export(vb, f"w.{ext}", dep)
        assert len(warns(r2)) == 1
    assert warns(export(vb, "p.svg", V)[0]) == []


def test_3_복사는_거절하지_않고_링크를_만든다_되돌리면_사라진다(vb):
    a, dep = setup(vb)
    n = len(vb.eng.st.by_kind["cadlink"])
    r = copy(vb, a, dep)
    assert r["ok"] and len(vb.eng.st.by_kind["cadlink"]) == n + 1
    ok(vb.run("history.undo", {}))
    assert dup_state(vb) == {} and len(vb.eng.st.by_kind["cadlink"]) == n
    ok(vb.run("history.redo", {}))
    assert dup_state(vb) == {r["result"]["id"]: [a]}


def test_3_dry_run_도_경고하고_프로젝트를_바꾸지_않는다(vb):
    a, dep = setup(vb)
    h = hashes(vb)
    r = vb.run("cad.copy_to_view", {"id": a, "view": dep}, dry_run=True)
    assert r["ok"] and len(warns(r)) == 1 and hashes(vb) == h and dup_state(vb) == {}


def test_3_경고_문장은_링크_이름을_30자로_자르고_부모_링크가_많으면_외로_줄인다(vb):
    put(vb, "a.dxf", wide())
    a = ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "name": "가" * 60}))["id"]
    dep = mk_dep(vb)
    r = vb.run("cad.link", {"view": dep, "path": "a.dxf", "name": "긴" * 40})
    w = warns(r)[0]
    assert "가" * 31 not in w and "긴" * 31 not in w and "가" * 30 in w and "긴" * 30 in w and a in w and " 외" not in w
    more = [ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["id"] for _ in range(3)]                          # 부모에 같은 링크가 4개: 이름은 3개까지만 싣고 외 로 줄인다
    r2 = vb.run("cad.link", {"view": dep, "path": "a.dxf", "name": "새"})
    assert len(warns(r2)) == 1
    w2 = warns(r2)[0]
    assert " 외" in w2 and all(x in w2 for x in sorted([a, *more])[:3]) and sorted([a, *more])[3] not in w2


# ---------------------------------------------------------------- 4. 여러 링크·여러 종속 뷰·분리·저장
def test_4_부모에_링크가_둘이면_각각_짝을_찾고_같은_링크를_두_번_복사하면_둘_다_알린다(vb):
    a = link(vb, "a.dxf", wide())["id"]
    b = link(vb, "b.dxf", dxf(LINE("C", (0, 200), (6000, 200)), header=MM))["id"]
    dep = mk_dep(vb)
    c1 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    c2 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    c3 = ok(vb.run("cad.copy_to_view", {"id": b, "view": dep}))["id"]
    assert dup_state(vb) == {c1: [a], c2: [a], c3: [b]}
    r = vb.run("cad.list", {"view": V})
    by = {x["id"]: x for x in r["result"]["items"]}
    assert by[a]["duplicated_by"] == sorted([c1, c2]) and by[b]["duplicated_by"] == [c3]
    assert len(warns(vb.run("cad.list", {}))) == 1                                                                 # 목록 경고는 한 문장으로 묶는다
    assert len(warns(export(vb, "w.svg", dep)[0])) == 3                                                            # 도면 내보내기는 직접 링크마다 한 문장


def test_4_부모의_같은_링크가_둘이면_직접_링크는_둘_다_짝으로_알린다(vb):
    a1 = link(vb, "a.dxf", wide())["id"]
    a2 = ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]                                                # 부모에 같은 링크가 둘(이 PR 이전부터 있을 수 있는 이중 배치)
    dep = mk_dep(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a1, "view": dep}))["id"]
    assert dup_state(vb) == {c: sorted([a1, a2])}
    assert copy(vb, a1, dep)["result"]["duplicates_inherited"] == sorted([a1, a2])


def test_4_종속_뷰_여러_개는_각자_본다(vb):
    a = link(vb, "a.dxf", wide())["id"]
    d1, d2 = mk_dep(vb), mk_dep(vb, [-500, -500, 500, 500])
    c1 = ok(vb.run("cad.copy_to_view", {"id": a, "view": d1}))["id"]
    assert dup_state(vb) == {c1: [a]} and CL.view_duplicates(vb.eng.st, d2) == {} and warns(export(vb, "w.svg", d2)[0]) == []
    assert warns(export(vb, "w1.svg", d1)[0]) != []
    r = vb.run("cad.list", {"view": d2})
    assert warns(r) == [] and r["result"]["items"] == [] and r["result"]["inherited"] == [a]                         # d2 에는 직접 링크가 없다


def test_4_부모_링크를_지우면_종속_뷰의_직접_링크는_더_이상_중복이_아니다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    r = vb.run("cad.unlink", {"id": a})
    assert r["ok"] and dup_state(vb) == {} and warns(vb.run("cad.list", {})) == [] and c in vb.eng.st.el


def test_4_종속_뷰를_분리하면_더_이상_이어받지_않아_중복이_아니다(vb):
    a, dep = setup(vb)
    ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    assert dup_state(vb) != {}
    ok(vb.run("view.dependent.detach", {"id": dep}))
    assert dup_state(vb) == {} and warns(vb.run("cad.list", {})) == []


def test_4_부모를_지우며_종속_뷰를_분리해도_경고가_없다(vb):
    a, dep = setup(vb)
    ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    ok(vb.run("view.delete", {"id": V, "dependents": "detach"}))
    assert dup_state(vb) == {}


def test_4_자르기가_없는_종속_뷰는_이어받지_않는다_판정도_같은_조건이다(vb):
    a, dep = setup(vb)
    ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    assert CL.parent_view_of(vb.eng.st, dep) == V and CL.parent_view_of(vb.eng.st, V) is None and CL.parent_view_of(vb.eng.st, "x" * 22) is None
    row = vb.eng.st.el[dep]
    st2 = type("S", (), {"el": {**vb.eng.st.el, dep: dict(row, params={k: v for k, v in row["params"].items() if k != "crop"})}, "by_kind": vb.eng.st.by_kind})
    assert CL.parent_view_of(st2, dep) is None and CL.duplicate_map(st2) == {}


def test_4_저장하고_다시_열어도_같다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    before = vb.run("cad.list", {})
    s2 = reopen(vb)
    try:
        after = s2.run("cad.list", {})
        assert after["result"] == before["result"] and warns(after) == warns(before) and CL.duplicate_map(s2.eng.st) == {c: [a]}
    finally:
        s2.close()


def test_4_중복이_아닌_링크_수정으로_해시가_달라지지_않는다_경고는_상태를_쓰지_않는다(vb):
    a, dep = setup(vb)
    h0 = hashes(vb)
    ok(vb.run("cad.list", {}))
    r = copy(vb, a, dep)
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and r["ok"]


# ---------------------------------------------------------------- 5. 레지스트리·예시
def test_5_새_명령이_없고_예시가_성공한다(tmp_path):
    reg = registry.load()
    assert len(reg) == 448   # 명령 9개를 더한 W2 예순 번째 PR 이 기대 개수를 417 -> 426 으로 고쳤고, 명령 12개를 더한 W2 예순두 번째 PR 이 426 -> 438 로, 명령 1개(dopt.work.set)를 더한 W2 예순세 번째 PR 이 438 -> 439 로 고쳤다, 명령 1개(dopt.copy)를 더한 W2 예순네 번째 PR 이 439 -> 440 으로 고쳤다, 명령 1개(schedule.compare)를 더한 W2 예순다섯 번째 PR 이 440 -> 441 로 고쳤다, 명령 1개(phase.follow_host)를 더한 W2 일흔 번째 PR 이 441 -> 442 로 고쳤다, 명령 2개(phase.filter.set·phase.graphic.set)를 더한 W2 일흔두 번째 PR 이 442 -> 444 로 고쳤다, 명령 1개(space.rebound)를 더한 W2 일흔네 번째 PR 이 444 -> 445 로 고쳤다, 명령 1개(phase.move)를 더한 W2 일흔여섯 번째 PR 이 445 -> 446 으로 고쳤다, 명령 2개(spacesep.create·spacesep.set)를 더한 W2 여든한 번째 PR 이 446 -> 448 로 고쳤다
    assert "duplicates_inherited" in (reg["cad.copy_to_view"].func.__doc__ or "") and "duplicated_by" in reg["cad.list"].summary
    for n in ("cad.copy_to_view", "cad.list", "cad.link", "cad.set"):
        for ex in reg[n].examples:
            reg[n].args_model.model_validate(ex)
