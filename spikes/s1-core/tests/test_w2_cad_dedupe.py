# SPDX-License-Identifier: MPL-2.0
"""W2 예순 번째 PR(118.x 남은 것: 겹치는 직접 CAD 링크 정리 명령 cad.dedupe, baseline.md 119절).

종속 뷰는 부모 뷰의 CAD 링크를 이어받아 그린다(115절). 같은 링크를 종속 뷰에 직접 또 두면 같은 선이 두 번 그려지고(117절 경고) 지울 방법은 하나씩 cad.unlink 뿐이었다.
1. 재현(이전 동작): 겹침을 경고만 하고 한꺼번에 정리하는 명령이 없었다. 겹침이 없는 프로젝트에서 cad.dedupe 는 아무것도 바꾸지 않는다
2. dry_run 기본 참: 지울 링크만 알리고 프로젝트를 바꾸지 않는다. 거짓이면 직접 링크만 지우고(부모 링크는 그대로) 한 번의 실행 취소로 모두 돌아온다
3. "같은 링크" 판정은 117절과 같은 CL.same_drawing(SAME_KEYS): 이름·clip 만 다르면 지우고, 배치·원본·층이 다르면 남긴다
4. view 인자(종속 뷰 하나만, 종속 뷰가 아니면 오류), 여러 종속 뷰·여러 부모 링크
5. 저장·재열기·레지스트리·예시
합성 데이터만 쓴다."""
import pytest

import kit  # noqa: F401
from dobim_core import cadlink as CL
from dobim_core import fixture as F
from dobim_core import registry
from test_w2_cad_import import LINE, MM, dxf, export, hashes, link, ok, put, reopen
from test_w2_dependent_view_links import V, mk_dep


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def wide():
    return dxf(LINE("A", (0, 500), (6000, 500)), LINE("B", (0, 900), (6000, 900)), header=MM)


def setup(vb, **kw):
    """부모 뷰의 링크 a + 종속 뷰 dep. a 와 dep 를 돌려준다."""
    return link(vb, "a.dxf", wide(), **kw)["id"], mk_dep(vb)


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


# ---------------------------------------------------------------- 1. 재현·기준
def test_1_재현_겹침은_경고뿐이고_정리하는_명령이_없었다_겹침이_없으면_아무것도_바꾸지_않는다(vb):
    h0 = hashes(vb)
    r = ok(vb.run("cad.dedupe", {}))                                                                   # 링크가 없는 프로젝트
    assert r == {"dry_run": True, "count": 0, "items": [], "deleted": []} and hashes(vb) == h0
    a, dep = setup(vb)
    h1 = hashes(vb)
    assert CL.duplicate_map(vb.eng.st) == {}
    r = ok(vb.run("cad.dedupe", {"dry_run": False}))                                                  # 겹침이 없으면 지우기 모드도 아무것도 지우지 않는다
    assert r["count"] == 0 and r["deleted"] == [] and hashes(vb) == h1 and a in vb.eng.st.el
    put(vb, "other.dxf", dxf(LINE("A", (0, 100), (6000, 100)), header=MM))
    ok(vb.run("cad.link", {"view": dep, "path": "other.dxf"}))                                         # 다른 원본의 직접 링크는 겹침이 아니다
    h2 = hashes(vb)
    assert ok(vb.run("cad.dedupe", {"dry_run": False}))["count"] == 0 and hashes(vb) == h2


# ---------------------------------------------------------------- 2. dry_run·지우기·되돌리기
def test_2_기본은_지울_링크만_알리고_프로젝트를_바꾸지_않는다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    h = hashes(vb)
    rev = vb.eng.head
    r = ok(vb.run("cad.dedupe", {}))
    assert r["dry_run"] is True and r["count"] == 1 and r["deleted"] == []
    assert r["items"] == [{"id": c, "name": vb.eng.st.el[c]["params"]["name"], "view": dep, "duplicates_inherited": [a]}]
    assert hashes(vb) == h and vb.eng.head == rev and c in vb.eng.st.el                                # 아무것도 쓰지 않았다
    assert ok(vb.run("cad.dedupe", {"dry_run": True})) == r


def test_2_지우면_직접_링크만_없어지고_한_번의_되돌리기로_모두_돌아온다(vb):
    a, dep = setup(vb)
    c1 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    c2 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]                                  # 같은 링크를 두 번 복사: 둘 다 겹친다
    assert CL.duplicate_map(vb.eng.st) == {c1: [a], c2: [a]}
    h0 = hashes(vb)
    svg_before = export(vb, "w0.svg", dep)[1]
    r = ok(vb.run("cad.dedupe", {"dry_run": False}))
    assert r["count"] == 2 and r["deleted"] == sorted([c1, c2]) and [i["id"] for i in r["items"]] == sorted([c1, c2])
    assert a in vb.eng.st.el and c1 not in vb.eng.st.el and c2 not in vb.eng.st.el                      # 부모의 링크는 그대로다
    assert CL.duplicate_map(vb.eng.st) == {} and ok(vb.run("cad.dedupe", {"dry_run": False}))["count"] == 0
    svg_after = export(vb, "w1.svg", dep)[1]
    assert svg_after != svg_before                                                                     # 겹쳐 그려지던 선이 한 번만 그려진다
    ok(vb.run("history.undo", {}))                                                                     # 한 번의 실행 취소 단위
    assert hashes(vb) == h0 and CL.duplicate_map(vb.eng.st) == {c1: [a], c2: [a]}
    ok(vb.run("history.redo", {}))
    assert CL.duplicate_map(vb.eng.st) == {} and c1 not in vb.eng.st.el


def test_2_이어받는_링크와_같은_그림만_남는다_정리_뒤_그림은_부모_링크를_이어받은_것뿐이다(vb):
    a, dep = setup(vb)
    base_svg = export(vb, "w0.svg", dep)[1]                                                            # 직접 링크가 없을 때의 종속 뷰 그림(이어받은 선만)
    ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))
    assert export(vb, "w1.svg", dep)[1] != base_svg
    ok(vb.run("cad.dedupe", {"dry_run": False}))
    assert export(vb, "w2.svg", dep)[1] == base_svg                                                    # 정리하면 처음 그림과 바이트까지 같다


# ---------------------------------------------------------------- 3. 같은 링크 판정
@pytest.mark.parametrize("edit,removed", [
    ({"name": "이름만 다르다"}, True), ({"clip": True}, True),                                          # 이름·clip 은 그림 모양을 정하지 않는다(117절과 같다)
    ({"offset": [10, 0]}, False), ({"rotation": 30}, False), ({"unit": "m"}, False), ({"align": "center"}, False), ({"layers": ["A"]}, False),
    ({"rotation": 30, "pivot": "center"}, False)])
def test_3_같은_링크_판정은_cad_list_의_겹침과_같다(vb, edit, removed):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    ok(vb.run("cad.set", {"id": c, **edit}))
    dm = CL.duplicate_map(vb.eng.st)
    r = ok(vb.run("cad.dedupe", {}))
    assert (r["count"] == 1) is removed and ({i["id"] for i in r["items"]} == set(dm))                  # 경고·cad.list 가 겹침이라 한 것과 같은 집합이다
    ok(vb.run("cad.dedupe", {"dry_run": False}))
    assert (c not in vb.eng.st.el) is removed and a in vb.eng.st.el


def test_3_부모_링크가_바뀌어_같아졌으면_그때_지운다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    ok(vb.run("cad.set", {"id": c, "rotation": 30}))
    assert ok(vb.run("cad.dedupe", {}))["count"] == 0
    ok(vb.run("cad.set", {"id": a, "rotation": 30}))
    assert ok(vb.run("cad.dedupe", {}))["items"][0]["id"] == c


# ---------------------------------------------------------------- 4. view 인자·여러 종속 뷰
def test_4_view_는_그_종속_뷰의_직접_링크만_보고_종속_뷰가_아니면_오류다(vb):
    a, dep = setup(vb)
    ok(vb.run("view.create", {"id": F.V2, "name": "2F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    dep2 = mk_dep(vb, view=F.V2)
    b = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))["id"]                                  # 부모 V2 의 링크
    c1 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    c2 = ok(vb.run("cad.copy_to_view", {"id": b, "view": dep2}))["id"]
    assert CL.duplicate_map(vb.eng.st) == {c1: [a], c2: [b]}
    r = ok(vb.run("cad.dedupe", {"view": dep}))
    assert [i["id"] for i in r["items"]] == [c1] and r["count"] == 1
    r = ok(vb.run("cad.dedupe", {"view": dep2, "dry_run": False}))
    assert r["deleted"] == [c2] and c1 in vb.eng.st.el and c2 not in vb.eng.st.el                      # 다른 종속 뷰의 겹침은 그대로
    assert ok(vb.run("cad.dedupe", {"dry_run": False}))["deleted"] == [c1]                              # 생략하면 모든 종속 뷰
    assert {a, b} <= set(vb.eng.st.el)
    err(vb.run("cad.dedupe", {"view": V}))                                                             # 일반 뷰
    err(vb.run("cad.dedupe", {"view": "9" * 22}), "NOT_FOUND")
    err(vb.run("cad.dedupe", {"view": a}), "NOT_FOUND")                                                # 뷰가 아닌 요소


def test_4_부모에_링크가_여럿이면_각각_짝을_찾아_지운다(vb):
    a = link(vb, "a.dxf", wide())["id"]
    b = link(vb, "b.dxf", dxf(LINE("C", (0, 200), (6000, 200)), header=MM))["id"]
    dep = mk_dep(vb)
    ca = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    cb = ok(vb.run("cad.copy_to_view", {"id": b, "view": dep}))["id"]
    r = ok(vb.run("cad.dedupe", {}))
    assert {i["id"]: i["duplicates_inherited"] for i in r["items"]} == {ca: [a], cb: [b]}
    ok(vb.run("cad.dedupe", {"dry_run": False}))
    assert {a, b} <= set(vb.eng.st.el) and not ({ca, cb} & set(vb.eng.st.el))


def test_4_부모_뷰에_직접_둔_링크와_종속_뷰가_아닌_뷰의_링크는_건드리지_않는다(vb):
    a, dep = setup(vb)
    ok(vb.run("view.create", {"id": F.V2, "name": "2F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    other = ok(vb.run("cad.copy_to_view", {"id": a, "view": F.V2}))["id"]                              # 일반 뷰의 같은 링크: 이어받는 관계가 아니다
    twin = link(vb, "twin.dxf", wide(), view=V)["id"]                                                  # 같은 부모 뷰의 같은 내용 링크 둘: 종속 뷰 직접 링크가 아니다
    h = hashes(vb)
    assert ok(vb.run("cad.dedupe", {"dry_run": False}))["count"] == 0 and hashes(vb) == h
    assert {a, other, twin} <= set(vb.eng.st.el)


# ---------------------------------------------------------------- 5. 저장·레지스트리·예시
def test_5_저장하고_다시_열어도_정리_결과가_이어진다(vb):
    a, dep = setup(vb)
    c = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    ok(vb.run("cad.dedupe", {"dry_run": False}))
    h = hashes(vb)
    vb = reopen(vb)
    assert hashes(vb) == h and c not in vb.eng.st.el and ok(vb.run("cad.dedupe", {}))["count"] == 0


def test_5_레지스트리와_예시(vb):
    reg = registry.load()
    c = reg["cad.dedupe"]
    assert c.kind == "mutation" and c.risk == "write" and c.group == "cad" and c.since == "0.60" and c.examples == ({}, {"view": F.VX1, "dry_run": False})
    props = c.args_model.model_json_schema()["properties"]
    assert props["dry_run"]["default"] is True and props["view"]["anyOf"][1] == {"type": "null"}
    a = link(vb, "cad-a.dxf", wide())["id"]                                                            # 패리티 예시의 준비와 같다: 종속 뷰(VX1)에 같은 링크를 복사해 둔다
    dep = mk_dep(vb, new_id=F.VX1)
    c1 = ok(vb.run("cad.copy_to_view", {"id": a, "view": dep}))["id"]
    r0 = ok(vb.run("cad.dedupe", reg["cad.dedupe"].examples[0]))
    assert r0["count"] == 1 and c1 in vb.eng.st.el
    r1 = ok(vb.run("cad.dedupe", reg["cad.dedupe"].examples[1]))
    assert r1["deleted"] == [c1] and c1 not in vb.eng.st.el
    assert ok(vb.run("commands.describe", {"name": "cad.dedupe"}))["name"] == "cad.dedupe"