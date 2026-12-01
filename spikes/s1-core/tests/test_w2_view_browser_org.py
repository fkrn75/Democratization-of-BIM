# SPDX-License-Identifier: MPL-2.0
"""W2 서른여섯 번째 PR(VIEW-18: 뷰 종류·브라우저 조직).

1. 재현(이전 동작): 뷰는 view.list(id 순) 하나로만 볼 수 있었고 뷰 분류 속성·브라우저 조직·트리 명령이 없었다
2. 순수 규칙: 자연 정렬·필터·조직 검사·묶음 순서·중첩(viewbrowser.py)
3. 뷰 분류(view.classify): 지정·떼기·원자성·종속 뷰는 부모를 따른다·복제·콜아웃 상속·모든 뷰 종류
4. 브라우저 조직 커맨드: 만들기·고치기·지우기·현재 조직·목록
5. 뷰 트리(view.tree): 기본 조직(= view.list 와 같은 뷰 집합, 종류 -> 이름순)·묶음·정렬·필터(시트에 없음)·쪽 나누기·결정적 순서
6. 저장·IFC 왕복·가져오기 규칙·병합·실행 취소
7. 하위호환: 쓰지 않으면 저장·도면·IFC 가 그대로
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewbrowser as VB
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

V1, V2 = F.V1, F.V2
LV10 = "3" + "0" * 19 + "10"      # 레벨 10F(자연 정렬 시험: 1F < 2F < 10F)
BO1, BO2 = F.BO1, F.BO2


def vid(n: int) -> str:
    return "6" + "0" * 18 + f"{n:03d}"


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def params(s, v):
    return s.eng.st.el[v]["params"]


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def flat(nodes):
    """트리를 비교하기 쉬운 모양으로: 묶음 = (표시 이름, [자식...]), 잎 = 뷰 이름."""
    return [(n["label"], flat(n["children"])) if "children" in n else n["name"] for n in nodes]


def leaves(nodes):
    out = []
    for n in nodes:
        out += leaves(n["children"]) if "children" in n else [n["name"]]
    return out


def tree(s, **kw):
    return ok(s.run("view.tree", kw))


def build_views(base):
    """기준 프로젝트 + 레벨 10F + 여러 종류의 뷰 9개: 평면 3(1F·2F·10F)·반사 천장 1·면적 1·단면 1·입면 1·범례 1·제도 1."""
    ok(base.run("level.create", {"id": LV10, "name": "10F", "elevation": 30000}))
    ok(base.run("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("view.create", {"id": vid(2), "name": "2F 평면", "type": "plan", "level": F.LV2, "cut_height": 1200}))
    ok(base.run("view.create", {"id": vid(3), "name": "10F 평면", "type": "plan", "level": LV10, "cut_height": 1200, "scale": 50}))
    ok(base.run("view.rcp", {"id": vid(4), "name": "1F 반사 천장 평면", "level": F.LV1}))
    ok(base.run("view.area_plan", {"id": vid(5), "name": "1F 바닥면적", "level": F.LV1, "scheme": "gross"}))
    ok(base.run("view.create", {"id": V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000], "scale": 50}))
    ok(base.run("view.create", {"id": vid(6), "name": "남측 입면", "type": "elevation", "dir": "S", "scale": 200}))
    ok(base.run("view.legend", {"id": vid(7), "name": "창호 범례", "content": "symbols"}))
    ok(base.run("view.drafting", {"id": vid(8), "name": "D-01 상세", "scale": 10}))
    return base


@pytest.fixture
def vs(base):
    return build_views(base)


ALL_NAMES = ["1F 평면", "2F 평면", "10F 평면", "1F 반사 천장 평면", "1F 바닥면적", "A-A 단면", "남측 입면", "창호 범례", "D-01 상세"]
DEFAULT_TREE = [("평면", ["1F 평면", "2F 평면", "10F 평면"]), ("반사 천장 평면", ["1F 반사 천장 평면"]), ("면적 평면", ["1F 바닥면적"]), ("단면", ["A-A 단면"]),
                ("입면", ["남측 입면"]), ("범례", ["창호 범례"]), ("제도 뷰", ["D-01 상세"])]


def org(s, name="O", **kw):
    return ok(s.run("browser.org.create", {"name": name, **kw}))["id"]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_뷰는_view_list_하나뿐이고_분류_조직_트리가_없었다(vs):
    from dobim_core import registry
    # 이전 origin/main 의 레지스트리에는 새 명령 7개가 없었다
    assert {"view.classify", "browser.org.create", "browser.org.set", "browser.org.delete", "browser.org.list", "browser.org.use", "view.tree", "sheet.tree"} <= set(registry.load())
    # 이전에는 view.set 도 분류 키를 받지 않았다(지금도 그대로다: 분류는 view.classify 로만 정한다)
    e = err(vs.run("view.set", {"id": V1, "discipline": "architectural"}), "SCHEMA_INVALID")
    assert "discipline" in json.dumps(e, ensure_ascii=False)
    # 뷰 목록은 id 순이고 분류 키가 없다(view.list 출력은 이 PR 이 바꾸지 않는다)
    items = ok(vs.run("view.list", {}))["items"]
    assert [i["id"] for i in items] == sorted(i["id"] for i in items) and len(items) == 9
    assert all(not ({"discipline", "subdiscipline", "view_group"} & set(i)) for i in items)


# ---------------------------------------------------------------- 2. 순수 규칙
def test_2_자연_정렬은_숫자_덩어리를_수로_비교한다():
    names = ["10F", "2F", "1F", "B1", "b2", "B10", "A-101", "A-9", "a-100"]
    assert sorted(names, key=VB.natural) == ["1F", "2F", "10F", "A-9", "a-100", "A-101", "B1", "b2", "B10"]
    assert VB.natural("x") != VB.natural("X")   # 대소문자만 다른 이름도 동률이 아니다(원문으로 깬다)


def test_2_조직_검사는_모양과_값을_가린다():
    good = {"name": "분야별", "group_by": ["discipline", "kind"], "sort_by": "name", "sort_dir": "asc", "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}
    assert VB.org_error(good) is None and VB.org_error({**good, "current": True}) is None
    for bad in ({**good, "name": "전체"}, {**good, "name": ""}, {**good, "group_by": ["kind"] * 2}, {**good, "group_by": ["kind", "scale", "level", "template"]},
                {**good, "group_by": ["name"]}, {**good, "sort_by": "template"}, {**good, "sort_dir": "up"}, {**good, "current": False}, {**good, "extra": 1},
                {**good, "filters": [{"field": "on_sheet", "op": "eq", "value": "maybe"}]}, {**good, "filters": [{"field": "kind", "op": "eq", "value": "wall"}]},
                {**good, "filters": [{"field": "kind", "op": "contains", "value": "pl"}]}, {**good, "filters": [{"field": "scale", "op": "eq", "value": "05"}]},
                {**good, "filters": [{"field": "discipline", "op": "has", "value": "x"}]}, {**good, "filters": [{"field": "name", "op": "eq", "value": ""}]},
                {**good, "filters": [{"field": "name", "op": "eq", "value": "a"}] * 7}, {**good, "filters": [{"field": "name", "op": "eq"}]},
                {k: v for k, v in good.items() if k != "filters"}):
        assert VB.org_error(bad) is not None, bad


def test_2_묶음은_필드마다_고정된_순서이고_값이_없으면_맨_뒤다():
    def info(i, **kw):
        base = {"id": f"{i:022d}", "name": f"v{i}", "kind": "plan", "scale": 100, "discipline": None, "subdiscipline": None, "view_group": None, "level_id": None, "level": None,
                "elevation": None, "template_id": None, "template": None, "on_sheet": False, "dependent_of": None, "parent": None}
        return {**base, **kw}
    infos = [info(1, discipline="plumbing"), info(2), info(3, discipline="architectural"), info(4, discipline="electrical"), info(5, kind="section")]
    out = VB.arrange(infos, ["discipline"], "name", "asc")
    assert [(p[0][1], i["name"]) for p, i in out] == [("건축", "v3"), ("전기", "v4"), ("배관", "v1"), ("(없음)", "v2"), ("(없음)", "v5")]
    assert [p[0][2] for p, _ in out] == [1, 1, 1, 2, 2]                                      # 묶음 전체의 뷰 수
    # 같은 이름의 레벨 둘은 다른 묶음(레벨 id 로 가른다), 묶음은 고도 순이다
    lv = [info(1, level_id="a", level="2F", elevation=3300.0), info(2, level_id="b", level="1F", elevation=0), info(3, level_id="c", level="1F", elevation=-300.0)]
    assert [(p[0][0], p[0][1]) for p, _ in VB.arrange(lv, ["level"], "name", "asc")] == [("c", "1F"), ("b", "1F"), ("a", "2F")]
    # 중첩: 부분 목록도 묶음의 count 는 전체 수다
    part = VB.arrange(infos, ["discipline", "kind"], "name", "asc")[3:]
    n = VB.nest([(p, {"name": i["name"]}) for p, i in part])
    assert n == [{"key": "", "label": "(없음)", "count": 2, "children": [{"key": "plan", "label": "평면", "count": 1, "children": [{"name": "v2"}]},
                                                                          {"key": "section", "label": "단면", "count": 1, "children": [{"name": "v5"}]}]}]


def test_2_정렬은_이름_id_로_동률을_깨고_값이_없는_뷰는_방향과_무관하게_맨_뒤다():
    def info(i, name, **kw):
        return {"id": f"{i:022d}", "name": name, "kind": "plan", "scale": 100, "discipline": None, "level": None, "elevation": None, **kw}
    xs = [info(1, "b", scale=50), info(2, "a", scale=50), info(3, "c", scale=200), info(4, "d", level="L", elevation=0, scale=100), info(5, "e", level="M", elevation=None, scale=100)]
    assert [i["name"] for i in VB.sort_views(xs, "scale", "asc")] == ["a", "b", "d", "e", "c"]
    assert [i["name"] for i in VB.sort_views(xs, "scale", "desc")] == ["c", "d", "e", "a", "b"]      # 내림차순에서도 동률은 이름 오름차순
    assert [i["name"] for i in VB.sort_views(xs, "level", "asc")] == ["d", "a", "b", "c", "e"]       # 레벨이 없거나 고도를 모르면 맨 뒤
    assert [i["name"] for i in VB.sort_views(xs, "level", "desc")] == ["d", "a", "b", "c", "e"]


# ---------------------------------------------------------------- 3. 뷰 분류
def test_3_분류를_지정하고_떼고_같은_값은_바뀌지_않는다(vs):
    h0 = hashes(vs)
    r = ok(vs.run("view.classify", {"views": [V1, vid(2)], "discipline": "architectural", "subdiscipline": "평면도", "view_group": "1단계"}))
    assert r["changed"] == [V1, vid(2)] and "synced" not in r
    assert params(vs, V1)["discipline"] == "architectural" and params(vs, V1)["subdiscipline"] == "평면도" and params(vs, vid(2))["view_group"] == "1단계"
    assert ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural"}))["changed"] == []   # 같은 값: 아무것도 바뀌지 않는다
    ok(vs.run("view.classify", {"views": [V1], "discipline": "structural", "clear": ["view_group"]}))
    assert params(vs, V1)["discipline"] == "structural" and "view_group" not in params(vs, V1) and params(vs, V1)["subdiscipline"] == "평면도"
    ok(vs.run("view.classify", {"views": [V1, vid(2)], "clear": ["discipline", "subdiscipline", "view_group"]}))
    assert not any(k in params(vs, V1) or k in params(vs, vid(2)) for k in VB.CLASS_KEYS)
    assert hashes(vs) == h0                                                       # 다 떼면 저장·파생·IFC 해시가 처음과 같다
    items = {i["id"]: i for i in ok(vs.run("view.list", {}))["items"]}
    ok(vs.run("view.classify", {"views": [V2], "discipline": "coordination"}))
    assert items[V2].get("discipline") is None and next(i for i in ok(vs.run("view.list", {}))["items"] if i["id"] == V2)["discipline"] == "coordination"


def test_3_잘못된_입력은_거절하고_하나라도_실패하면_아무것도_바꾸지_않는다(vs):
    h0 = hashes(vs)
    for bad in ({"views": [V1]}, {"views": [V1], "clear": []}, {"views": [], "discipline": "architectural"}, {"views": [V1, V1], "discipline": "architectural"},
                {"views": [V1], "discipline": "civil"}, {"views": [V1], "subdiscipline": ""}, {"views": [V1], "view_group": "x" * 65},
                {"views": [V1], "discipline": "architectural", "clear": ["discipline"]}, {"views": [V1], "clear": ["scale"]}, {"views": [V1], "clear": ["view_group", "view_group"]},
                {"views": [V1], "discipline": None}):
        err(vs.run("view.classify", bad), "SCHEMA_INVALID")
    err(vs.run("view.classify", {"views": [V1, "9" * 22], "discipline": "architectural"}), "NOT_FOUND")
    err(vs.run("view.classify", {"views": [F.W1], "discipline": "architectural"}), "NOT_FOUND")             # 뷰가 아닌 요소
    assert hashes(vs) == h0
    # 모든 뷰 종류가 분류를 받는다(범례·제도 뷰 포함)
    ids = [V1, vid(2), vid(3), vid(4), vid(5), V2, vid(6), vid(7), vid(8)]
    ok(vs.run("view.classify", {"views": ids, "discipline": "electrical", "view_group": "G"}))
    assert all(params(vs, v)["discipline"] == "electrical" for v in ids)
    assert all(K.row_params_error("view", params(vs, v)) is None for v in ids)


def test_3_종속_뷰는_부모의_분류를_따르고_직접_고치면_거절한다(vs):
    dep = ok(vs.run("view.duplicate", {"id": V1, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000]}))["id"]
    assert not any(k in params(vs, dep) for k in VB.CLASS_KEYS)
    r = ok(vs.run("view.classify", {"views": [V1], "discipline": "structural", "view_group": "A동"}))
    assert r["synced"] == [dep] and params(vs, dep)["discipline"] == "structural" and params(vs, dep)["view_group"] == "A동"   # 같은 트랜잭션에서 따라간다
    e = err(vs.run("view.classify", {"views": [V1, dep], "discipline": "mechanical"}))
    assert dep in e["message"] and V1 in e["hint"] and params(vs, V1)["discipline"] == "structural"
    err(vs.run("view.set", {"id": dep, "discipline": "mechanical"}), "SCHEMA_INVALID")
    ok(vs.run("view.classify", {"views": [V1], "clear": ["view_group"]}))
    assert "view_group" not in params(vs, dep)
    # 독립 뷰로 굳히면 분류는 그대로 남고 이제 직접 고칠 수 있다
    ok(vs.run("view.dependent.detach", {"id": dep}))
    assert params(vs, dep)["discipline"] == "structural"
    ok(vs.run("view.classify", {"views": [dep], "discipline": "mechanical"}))
    assert params(vs, V1)["discipline"] == "structural" and params(vs, dep)["discipline"] == "mechanical"


def test_3_복제와_콜아웃_뷰는_분류를_물려받는다(vs):
    ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural", "subdiscipline": "평면도", "view_group": "1단계"}))
    for mode in ("plain", "detailing"):
        c = ok(vs.run("view.duplicate", {"id": V1, "mode": mode}))["id"]
        assert {k: params(vs, c)[k] for k in VB.CLASS_KEYS} == {k: params(vs, V1)[k] for k in VB.CLASS_KEYS}
        ok(vs.run("view.classify", {"views": [c], "discipline": "plumbing"}))      # 복제본은 독립이다: 따로 고칠 수 있고 원본은 그대로
        assert params(vs, V1)["discipline"] == "architectural"
    co = ok(vs.run("view.callout", {"parent": V1, "rect": [0, 0, 3000, 2000], "name": "C1 상세", "scale": 20}))["id"]
    assert {k: params(vs, co)[k] for k in VB.CLASS_KEYS} == {k: params(vs, V1)[k] for k in VB.CLASS_KEYS}
    ok(vs.run("view.classify", {"views": [co], "clear": ["discipline"]}))
    assert "discipline" not in params(vs, co) and params(vs, V1)["discipline"] == "architectural"
    # 분류가 없는 부모의 콜아웃·복제는 키가 없다
    cp = ok(vs.run("view.duplicate", {"id": vid(2)}))["id"]
    assert not any(k in params(vs, cp) for k in VB.CLASS_KEYS)


def test_3_분류는_도면_그림을_바꾸지_않는다(vs):
    before = {v: (g_of(vs).q(D.view_lines, v), g_of(vs).q(D.view_labels, v)) for v in (V1, V2)}
    ok(vs.run("view.classify", {"views": [V1, V2], "discipline": "structural", "subdiscipline": "골조", "view_group": "A"}))
    assert before == {v: (g_of(vs).q(D.view_lines, v), g_of(vs).q(D.view_labels, v)) for v in (V1, V2)}


# ---------------------------------------------------------------- 4. 조직 커맨드
def test_4_조직을_만들고_고치고_지운다(vs):
    h0 = hashes(vs)
    r = ok(vs.run("browser.org.create", {"id": BO1, "name": "분야별", "group_by": ["discipline", "kind"], "sort_dir": "desc",
                                          "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}))
    assert r == {"id": BO1, "name": "분야별", "views": 9}
    assert params(vs, BO1) == {"name": "분야별", "group_by": ["discipline", "kind"], "sort_by": "name", "sort_dir": "desc",
                               "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}
    assert "current" not in params(vs, BO1) and ok(vs.run("browser.org.list", {}))["items"][0]["current"] is True    # 현재 조직이 없으면 내장 조직이 현재다
    err(vs.run("browser.org.create", {"name": "분야별"}))                                         # 이름은 유일하다
    err(vs.run("browser.org.create", {"name": "전체"}))                                           # 내장 조직의 이름은 예약
    err(vs.run("browser.org.create", {"id": BO1, "name": "다른 이름"}))                           # 이미 있는 id
    for bad in ({"name": "x", "group_by": ["kind", "kind"]}, {"name": "x", "group_by": ["kind", "scale", "level", "template"]}, {"name": "x", "group_by": ["name"]},
                {"name": "x", "sort_by": "template"}, {"name": "x", "filters": [{"field": "kind", "op": "eq", "value": "wall"}]},
                {"name": "x", "filters": [{"field": "on_sheet", "op": "ne", "value": "true"}]}, {"name": "x", "filters": [{"field": "name", "op": "has", "value": "x"}]},
                {"name": "x", "filters": [{"field": "name", "op": "contains", "value": "a"}] * 7}, {"name": "x", "extra": 1}):
        err(vs.run("browser.org.create", bad), "SCHEMA_INVALID")
    ok(vs.run("browser.org.set", {"id": BO1, "name": "분야·종류", "group_by": [], "filters": [], "sort_by": "scale"}))
    assert params(vs, BO1) == {"name": "분야·종류", "group_by": [], "sort_by": "scale", "sort_dir": "desc", "filters": []}
    err(vs.run("browser.org.set", {"id": BO1}), "SCHEMA_INVALID")                                  # 바꿀 필드가 없다
    err(vs.run("browser.org.set", {"id": BO1, "name": None}), "SCHEMA_INVALID")
    o2 = org(vs, "둘째")
    err(vs.run("browser.org.set", {"id": o2, "name": "분야·종류"}))
    err(vs.run("browser.org.set", {"id": V1, "name": "x"}), "NOT_FOUND")
    ok(vs.run("browser.org.set", {"id": o2, "name": "둘째"}))                                       # 자기 이름으로 다시 고치는 것은 된다
    assert ok(vs.run("browser.org.delete", {"id": o2}))["was_current"] is False
    ok(vs.run("browser.org.delete", {"id": BO1}))
    err(vs.run("browser.org.delete", {"id": BO1}), "NOT_FOUND")
    assert hashes(vs) == h0 and not vs.eng.st.by_kind.get("borg")                                    # 만들고 지우면 처음과 같다


def test_4_현재_조직은_하나이고_지우면_내장_조직으로_돌아간다(vs):
    a, b = org(vs, "A", id=BO1), org(vs, "B", id=BO2)
    assert ok(vs.run("browser.org.use", {"id": a}))["changed"] == [a]
    r = ok(vs.run("browser.org.use", {"id": b}))
    assert r["changed"] == [a, b] and r["current"] == b and r["org"]["name"] == "B"
    assert [i for i in (a, b) if params(vs, i).get("current")] == [b] and params(vs, b)["current"] is True
    assert tree(vs)["org"]["id"] == b
    assert ok(vs.run("browser.org.use", {"id": b}))["changed"] == []                                # 이미 현재
    err(vs.run("browser.org.use", {"id": V1}), "NOT_FOUND")
    assert ok(vs.run("browser.org.delete", {"id": b}))["was_current"] is True
    assert tree(vs)["org"]["builtin"] is True and VB.current_id(vs.eng.st) is None
    ok(vs.run("browser.org.use", {"id": a}))
    r = ok(vs.run("browser.org.use", {}))                                                           # id 를 생략하면 내장 조직으로
    assert r["current"] is None and r["org"]["builtin"] is True and "current" not in params(vs, a)
    # 병합이 현재 조직을 둘 만들어도 읽기는 결정적이다(id 가 가장 작은 것)
    from types import SimpleNamespace
    st = SimpleNamespace(by_kind={"borg": [BO2, BO1]}, el={BO1: {"params": {"current": True}}, BO2: {"params": {"current": True}}})
    assert VB.current_id(st) == BO1


def test_4_조직_목록은_내장_조직이_먼저고_걸러진_뷰_수를_센다(vs):
    ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural"}))
    o = ok(vs.run("browser.org.create", {"id": BO1, "name": "건축만", "filters": [{"field": "discipline", "op": "eq", "value": "architectural"}]}))
    assert o["views"] == 1
    ok(vs.run("browser.org.use", {"id": BO1}))
    items = ok(vs.run("browser.org.list", {}))["items"]
    assert [(i["id"], i["name"], i["current"], i["views"]) for i in items] == [(None, "전체", False, 9), (BO1, "건축만", True, 1)]
    assert items[0]["builtin"] is True and items[0]["group_by"] == ["kind"] and items[1]["builtin"] is False
    p1 = vs.run("browser.org.list", {"limit": 1})
    assert [i["name"] for i in ok(p1)["items"]] == ["전체"] and p1["page"]["next_cursor"] and p1["page"]["total"] == 2
    p2 = vs.run("browser.org.list", {"limit": 1, "cursor": p1["page"]["next_cursor"]})
    assert [i["name"] for i in ok(p2)["items"]] == ["건축만"] and p2["page"]["next_cursor"] is None


def test_4_조직_개수_상한(vs, monkeypatch):
    monkeypatch.setattr(VB, "ORGS_MAX", 2)
    org(vs, "A")
    org(vs, "B")
    err(vs.run("browser.org.create", {"name": "C"}))


# ---------------------------------------------------------------- 5. 뷰 트리
def test_5_기본_조직은_종류_이름순이고_view_list_와_같은_뷰_집합이다(vs):
    t = tree(vs)
    assert t["org"] == {"id": None, "name": "전체", "builtin": True, "group_by": ["kind"], "sort_by": "name", "sort_dir": "asc", "filters": []}
    assert flat(t["tree"]) == DEFAULT_TREE and t["total"] == t["all"] == 9
    assert [(n["key"], n["count"]) for n in t["tree"]] == [("plan", 3), ("rcp", 1), ("area", 1), ("section", 1), ("elevation", 1), ("legend", 1), ("drafting", 1)]
    ids = [i["id"] for i in ok(vs.run("view.list", {}))["items"]]
    tree_ids = [lf["id"] for n in t["tree"] for lf in n["children"]]
    assert sorted(tree_ids) == sorted(ids) and tree_ids != ids                                          # 같은 뷰 집합, view.list 는 id 순 그대로
    first = t["tree"][0]["children"][0]
    assert first == {"id": V1, "name": "1F 평면", "kind": "plan", "scale": 100, "on_sheet": False, "level": "1F"}


def test_5_뷰를_만든_순서와_무관하게_트리가_같다(tmp_path):
    mk = {1: ("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}),
          2: ("view.create", {"id": vid(2), "name": "2F 평면", "type": "plan", "level": F.LV2, "cut_height": 1200}),
          3: ("view.create", {"id": vid(3), "name": "10F 평면", "type": "plan", "level": LV10, "cut_height": 1200}),
          4: ("view.create", {"id": V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000]})}
    out = []
    for n, order in enumerate(([1, 2, 3, 4], [4, 3, 2, 1], [3, 1, 4, 2])):
        s = kit.Session(tmp_path / f"o{n}.dobim")
        try:
            for name, a in F.SCRIPT:
                ok(s.run(name, a))
            ok(s.run("level.create", {"id": LV10, "name": "10F", "elevation": 30000}))
            for k in order:
                ok(s.run(*mk[k]))
            ok(s.run("view.classify", {"views": [vid(3), V2], "discipline": "structural"}))
            o = org(s, "분야별", id=BO1, group_by=["discipline", "kind"])
            out.append(tree(s, org=o))
        finally:
            s.close()
    assert out[0] == out[1] == out[2]                                                                 # 응답 전체가 같다(만든 순서·실행 순서와 무관)
    assert flat(out[0]["tree"]) == [("구조", [("평면", ["10F 평면"]), ("단면", ["A-A 단면"])]), ("(없음)", [("평면", ["1F 평면", "2F 평면"])])]


def test_5_분야와_종류로_묶고_값이_없는_묶음은_맨_뒤다(vs):
    ok(vs.run("view.classify", {"views": [V1, vid(2), V2], "discipline": "architectural"}))
    ok(vs.run("view.classify", {"views": [vid(3), vid(6)], "discipline": "structural"}))
    ok(vs.run("view.classify", {"views": [vid(8)], "discipline": "coordination"}))
    o = org(vs, "분야별", group_by=["discipline", "kind"])
    t = tree(vs, org=o)
    assert flat(t["tree"]) == [("건축", [("평면", ["1F 평면", "2F 평면"]), ("단면", ["A-A 단면"])]), ("구조", [("평면", ["10F 평면"]), ("입면", ["남측 입면"])]),
                               ("조정", [("제도 뷰", ["D-01 상세"])]),
                               ("(없음)", [("반사 천장 평면", ["1F 반사 천장 평면"]), ("면적 평면", ["1F 바닥면적"]), ("범례", ["창호 범례"])])]
    assert [(n["key"], n["count"]) for n in t["tree"]] == [("architectural", 3), ("structural", 2), ("coordination", 1), ("", 3)]
    ok(vs.run("view.classify", {"views": [V1], "subdiscipline": "평면도", "view_group": "1단계"}))
    ok(vs.run("view.classify", {"views": [vid(2)], "subdiscipline": "평면도", "view_group": "2단계"}))
    o2 = org(vs, "그룹별", group_by=["view_group", "subdiscipline", "discipline"])
    t2 = tree(vs, org=o2)
    assert [n["label"] for n in t2["tree"]] == ["1단계", "2단계", "(없음)"] and t2["tree"][0]["children"][0]["label"] == "평면도"
    assert t2["tree"][0]["children"][0]["children"][0]["label"] == "건축"


def test_5_레벨_축척_템플릿으로_묶는다(vs):
    ok(vs.run("view.template.create", {"id": F.VT1, "name": "평면 기본", "scale": 100}))
    ok(vs.run("view.template.apply", {"view": V1, "template": F.VT1}))
    t = tree(vs, org=org(vs, "레벨", group_by=["level"]))
    assert [(n["label"], n["count"]) for n in t["tree"]] == [("1F", 3), ("2F", 1), ("10F", 1), ("(없음)", 4)]    # 고도 순(자연 정렬이 아니다)
    t = tree(vs, org=org(vs, "축척", group_by=["scale"]))
    assert [n["label"] for n in t["tree"]] == ["1:10", "1:50", "1:100", "1:200"] and [n["key"] for n in t["tree"]] == ["10", "50", "100", "200"]
    t = tree(vs, org=org(vs, "템플릿", group_by=["template", "kind"]))
    assert [n["label"] for n in t["tree"]] == ["평면 기본", "(없음)"] and t["tree"][0]["key"] == F.VT1
    assert next(lf for lf in t["tree"][0]["children"][0]["children"])["template"] == "평면 기본"


def test_5_정렬_필드와_방향(vs):
    flat_asc = tree(vs, org=org(vs, "평탄", sort_by="level"))
    assert leaves(flat_asc["tree"]) == ["1F 바닥면적", "1F 반사 천장 평면", "1F 평면", "2F 평면", "10F 평면", "A-A 단면", "D-01 상세", "남측 입면", "창호 범례"]   # 같은 고도는 이름순, 레벨 없는 뷰는 뒤(이름순)
    desc = tree(vs, org=org(vs, "내림", sort_by="level", sort_dir="desc"))
    assert leaves(desc["tree"]) == ["10F 평면", "2F 평면", "1F 바닥면적", "1F 반사 천장 평면", "1F 평면", "A-A 단면", "D-01 상세", "남측 입면", "창호 범례"]
    ok(vs.run("view.classify", {"views": [V2], "discipline": "structural"}))
    ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural"}))
    assert leaves(tree(vs, org=org(vs, "분야순", sort_by="discipline"))["tree"])[:2] == ["1F 평면", "A-A 단면"]
    assert leaves(tree(vs, org=org(vs, "분야역", sort_by="discipline", sort_dir="desc"))["tree"])[:2] == ["A-A 단면", "1F 평면"]
    assert leaves(tree(vs, org=org(vs, "축척", sort_by="scale", sort_dir="desc"))["tree"])[:3] == ["남측 입면", "1F 바닥면적", "1F 반사 천장 평면"]
    assert leaves(tree(vs, org=org(vs, "종류", sort_by="kind"))["tree"]) == ALL_NAMES


def test_5_필터_시트에_없는_뷰와_분류_이름_조건(vs):
    ok(vs.run("sheet.define", {"id": F.SH1, "name": "평면", "paper": "A3", "project_name": "예시", "sheet_number": "A-101", "date": "2026-01-01", "views": [V1, V2]}))
    ok(vs.run("view.classify", {"views": [V1, V2, vid(2)], "discipline": "architectural"}))
    off = org(vs, "시트 밖", filters=[{"field": "on_sheet", "op": "eq", "value": "false"}])
    t = tree(vs, org=off)
    assert t["total"] == 7 and t["all"] == 9 and "1F 평면" not in leaves(t["tree"]) and "A-A 단면" not in leaves(t["tree"]) and "2F 평면" in leaves(t["tree"])
    assert all(lf["on_sheet"] is False for lf in t["tree"])    # 묶음이 없으면 잎이 바로 최상위다
    on = tree(vs, org=org(vs, "시트 위", filters=[{"field": "on_sheet", "op": "eq", "value": "true"}]))
    assert leaves(on["tree"]) == ["1F 평면", "A-A 단면"] and all(lf["on_sheet"] for lf in on["tree"])
    ok(vs.run("sheet.delete", {"id": F.SH1}))                                                         # 시트 배치 정보에서 파생: 시트를 지우면 다시 시트 밖
    assert tree(vs, org=off)["total"] == 9
    assert leaves(tree(vs, org=org(vs, "분류 없음", filters=[{"field": "discipline", "op": "missing"}]))["tree"]) == \
        ["1F 바닥면적", "1F 반사 천장 평면", "10F 평면", "D-01 상세", "남측 입면", "창호 범례"]
    assert sorted(leaves(tree(vs, org=org(vs, "분류 있음", filters=[{"field": "discipline", "op": "has"}]))["tree"])) == ["1F 평면", "2F 평면", "A-A 단면"]
    assert leaves(tree(vs, org=org(vs, "평면만", filters=[{"field": "kind", "op": "eq", "value": "plan"}, {"field": "name", "op": "contains", "value": "F 평"}]))["tree"]) == \
        ["1F 평면", "2F 평면", "10F 평면"]
    assert tree(vs, org=org(vs, "평면 제외", filters=[{"field": "kind", "op": "ne", "value": "plan"}]))["total"] == 6
    assert leaves(tree(vs, org=org(vs, "1F 레벨", filters=[{"field": "level", "op": "eq", "value": "1F"}]))["tree"]) == ["1F 바닥면적", "1F 반사 천장 평면", "1F 평면"]
    assert leaves(tree(vs, org=org(vs, "축척 50", filters=[{"field": "scale", "op": "eq", "value": "50"}]))["tree"]) == ["10F 평면", "A-A 단면", "창호 범례"]
    assert leaves(tree(vs, org=org(vs, "건축 아님", filters=[{"field": "discipline", "op": "ne", "value": "architectural"}]))["tree"]).count("1F 평면") == 0


def test_5_종속_뷰와_콜아웃_뷰는_부모_정보를_달고_같은_종류_묶음에_든다(vs):
    dep = ok(vs.run("view.duplicate", {"id": V1, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000]}))["id"]
    co = ok(vs.run("view.callout", {"parent": V1, "rect": [0, 0, 3000, 2000], "name": "C1 상세", "scale": 20}))["id"]
    ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural"}))
    t = tree(vs)
    plans = {lf["id"]: lf for lf in t["tree"][0]["children"]}
    assert plans[dep]["dependent_of"] == V1 and plans[dep]["discipline"] == "architectural" and plans[co]["parent"] == V1 and t["tree"][0]["count"] == 5


def test_5_쪽을_나누어도_이어_읽으면_전체와_같다(vs):
    for i in range(60):
        ok(vs.run("view.drafting", {"name": f"상세 {i + 1:03d} 길이를 늘리기 위한 긴 이름 입니다", "scale": 10 + i}))
    want = [lf["name"] for _, lf in VB.build(vs.eng.st, VB.org_view(vs.eng.st, None))[0]]                 # 순수 규칙이 정한 전체 순서
    assert len(want) == 69
    # 응답 상한(6,000B)에 걸려 잘리면 page.truncated 로 알리고 이어받는다
    out, cursor, pages = [], None, 0
    while True:
        r = vs.run("view.tree", {"limit": 1000, **({"cursor": cursor} if cursor else {})})
        res = ok(r)
        assert res["total"] == 69 and res["all"] == 69 and r["page"]["total"] == 69
        out += leaves(res["tree"])
        pages += 1
        cursor = r["page"]["next_cursor"]
        if not cursor:
            break
        assert r["page"]["truncated"] is True
    assert pages > 1 and out == want
    # limit 으로 나누면 묶음의 count 는 전체 수 그대로, 같은 묶음이 쪽마다 다시 나온다
    r1 = vs.run("view.tree", {"limit": 4})
    assert len(leaves(ok(r1)["tree"])) == 4 and ok(r1)["tree"][0]["count"] == 3 and r1["page"]["next_cursor"] and r1["page"]["truncated"] is False
    r2 = vs.run("view.tree", {"limit": 4, "cursor": r1["page"]["next_cursor"]})
    assert leaves(ok(r2)["tree"])[0] == want[4]
    err(vs.run("view.tree", {"org": V1}), "NOT_FOUND")


def test_5_뷰가_없는_프로젝트와_모든_뷰가_걸러진_조직(base):
    t = tree(base)
    assert t["tree"] == [] and t["total"] == 0 and t["all"] == 0
    ok(base.run("view.drafting", {"name": "D"}))
    o = org(base, "없음", filters=[{"field": "name", "op": "eq", "value": "없는 이름"}])
    t = tree(base, org=o)
    assert t["tree"] == [] and t["total"] == 0 and t["all"] == 1


def test_5_시트_트리는_번호_접두로_묶고_시트_번호_순이다(vs):
    assert [VB.sheet_prefix(n) for n in ("A-101", "AR-A-201", "S201", "A_3", "101", "", "COVER", " B -9")] == ["A", "AR-A", "S", "A", "", "", "COVER", "B"]
    t = ok(vs.run("sheet.tree", {}))
    assert t == {"group": "prefix", "total": 0, "tree": []}                                          # 시트가 없으면 빈 트리
    for i, (num, name, views) in enumerate((("A-101", "1층 평면", [V1]), ("A-1000", "특기", [V2]), ("A-20", "단면", [V2]), ("S-201", "구조 평면", [vid(2)]), ("", "표지", [vid(3)]))):
        ok(vs.run("sheet.define", {"id": f"5{i:021d}", "name": name, "paper": "A3", "project_name": "예시", "sheet_number": num, "date": "2026-01-01", "views": views}))
    t = ok(vs.run("sheet.tree", {}))
    assert [(n["key"], n["label"], n["count"], [lf["number"] for lf in n["children"]]) for n in t["tree"]] == \
        [("A", "A", 3, ["A-20", "A-101", "A-1000"]), ("S", "S", 1, ["S-201"]), ("", "(없음)", 1, [""])]     # 번호는 자연 정렬(20 < 101 < 1000), 접두가 없는 묶음은 맨 뒤
    assert t["tree"][0]["children"][1] == {"id": "5" + "0" * 21, "number": "A-101", "name": "1층 평면", "views": 1} and t["total"] == 5
    flat_t = ok(vs.run("sheet.tree", {"group": "none"}))
    assert [lf["number"] for lf in flat_t["tree"]] == ["A-20", "A-101", "A-1000", "S-201", ""]
    r1 = vs.run("sheet.tree", {"limit": 2})
    assert len(r1["result"]["tree"][0]["children"]) == 2 and r1["result"]["tree"][0]["count"] == 3 and r1["page"]["next_cursor"]


# ---------------------------------------------------------------- 6. 저장·IFC·가져오기·병합·실행 취소
def test_6_저장하고_다시_열어도_같다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build_views(s)
        ok(s.run("view.classify", {"views": [V1, V2], "discipline": "architectural", "view_group": "1단계"}))
        ok(s.run("browser.org.create", {"id": BO1, "name": "분야별", "group_by": ["discipline", "kind"], "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}))
        ok(s.run("browser.org.use", {"id": BO1}))
        h, t = hashes(s), tree(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and tree(s) == t and VB.current_id(s.eng.st) == BO1
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def test_6_IFC_왕복은_분류와_조직을_되살리고_해시가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("view.drafting", {"id": vid(8), "name": "D-01 상세", "scale": 10}))
        ok(b.run("view.duplicate", {"id": V1, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000]}))
        ok(b.run("view.classify", {"views": [V1, vid(8)], "discipline": "architectural", "subdiscipline": "평면도", "view_group": "1단계"}))
        ok(b.run("browser.org.create", {"id": BO1, "name": "분야별", "group_by": ["discipline", "kind"], "sort_dir": "desc",
                                         "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}))
        ok(b.run("browser.org.create", {"id": BO2, "name": "그룹별", "group_by": ["view_group"]}))
        ok(b.run("browser.org.use", {"id": BO2}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("view.tree", {}, project="imp.dobim")["result"] == b.run("view.tree", {})["result"]
        assert b.run("browser.org.list", {}, project="imp.dobim")["result"] == b.run("browser.org.list", {})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _ifc_errors(ifcopenshell.open(str(out))) == []                                          # IFC4·IFC2X3 검증 오류 0
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        tok = r3["error"]["details"]["confirm_token"]
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=tok)
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []
        # 정의는 DoBIM_Defs 속성셋의 속성 하나씩이고 값에 분류·조직이 실린다(IFC 제품 클래스는 없다)
        f = ifcopenshell.open(str(out))
        props = {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.Name in (BO1, BO2, V1)}
        assert props[BO1]["family_id"] == "browser.org" and props[BO2]["params"]["current"] is True and "current" not in props[BO1]["params"]
        assert props[V1]["params"]["discipline"] == "architectural"
    finally:
        b.close()


def test_6_변조하거나_범위를_벗어난_정의는_되살리지_않는다():
    eid = "9" * 22
    good = {"name": "O", "group_by": ["kind"], "sort_by": "name", "sort_dir": "asc", "filters": [{"field": "name", "op": "contains", "value": "평면"}]}

    def parse(kind, p, fam):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse("borg", good, "browser.org")["params"] == good and parse("borg", {**good, "current": True}, "browser.org")
    for bad in ({**good, "group_by": ["kind", "kind"]}, {**good, "name": "전체"}, {**good, "current": False}, {**good, "filters": [{"field": "name", "op": "contains", "value": "\ud800"}]},
                {**good, "sort_dir": "x"}, {**good, "extra": 1}):
        with pytest.raises(ValueError):
            parse("borg", bad, "browser.org")
    with pytest.raises(ValueError):
        VD.parse_def(eid, VD.def_text(eid, {"kind": "borg", "family_id": "view.basic", "params": good}))
    v = {"name": "D1", "type": "plan", "level": F.LV1, "cut_height": 1200, "view_depth": 300, "scale": 100}
    assert parse("view", {**v, "discipline": "plumbing", "subdiscipline": "급수", "view_group": "G"}, "view.basic")
    for bad in ({"discipline": "civil"}, {"discipline": ""}, {"subdiscipline": ""}, {"view_group": "x" * 65}, {"subdiscipline": "\ud800"}, {"view_group": 3}, {"discipline": None}):
        with pytest.raises(ValueError):
            parse("view", {**v, **bad}, "view.basic")
    assert parse("view", {"name": "L", "type": "legend", "legend": "symbols", "scale": 50, "discipline": "coordination"}, "view.basic")
    assert parse("view", {"name": "R", "type": "drafting", "scale": 50, "view_group": "G"}, "view.basic")


def _rewrite_def(f, eid, edit):
    prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == eid)
    d = json.loads(prop.NominalValue.wrappedValue)
    edit(d["params"])
    d["check"] = VD.check_of(eid, d["kind"], d["params"])
    prop.NominalValue = f.createIfcText(VD.canon(d))


def test_6_가져올_때_같은_이름의_조직은_되살리지_않고_현재_조직_둘은_하나만_남긴다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("browser.org.create", {"id": BO1, "name": "A", "group_by": ["kind"]}))
        ok(b.run("browser.org.create", {"id": BO2, "name": "B"}))
        ok(b.run("browser.org.use", {"id": BO1}))
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, BO2, lambda p: p.update(current=True))                       # 현재 조직이 둘
        f.write(str(tmp_path / "t_cur.ifc"))
        r = b.import_ifc("t_cur.ifc", "cur.dobim")
        assert r["ok"] and any("현재 브라우저 조직이 둘 이상" in w for w in r["result"]["warnings"]), r
        items = {i["id"]: i for i in ok(b.run("browser.org.list", {}, project="cur.dobim"))["items"]}
        assert items[BO1]["current"] is True and items[BO2]["current"] is False
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, BO2, lambda p: p.update(name="A"))                           # 이름이 겹침
        f.write(str(tmp_path / "t_dup.ifc"))
        r = b.import_ifc("t_dup.ifc", "dup.dobim")
        assert r["ok"] and sum("같은 이름의 브라우저 조직이 더 있다" in w for w in r["result"]["warnings"]) == 2, r
        assert [i["name"] for i in ok(b.run("browser.org.list", {}, project="dup.dobim"))["items"]] == ["전체"]
    finally:
        b.close()


def test_6_병합은_같은_이름의_조직과_현재_조직_둘을_충돌로_알린다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("browser.org.create", {"id": BO1, "name": "공통"}, project="a.dobim"))
        ok(b.run("browser.org.create", {"id": BO2, "name": "공통"}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "BORG_NAME_DUPLICATE" in str(prev["result"]), prev
        ok(b.run("browser.org.set", {"id": BO2, "name": "둘째"}, project="b.dobim"))
        ok(b.run("browser.org.use", {"id": BO1}, project="a.dobim"))
        ok(b.run("browser.org.use", {"id": BO2}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "BORG_CURRENT_DUPLICATE" in str(prev["result"]) and "BORG_NAME_DUPLICATE" not in str(prev["result"]), prev
    finally:
        b.close()


def test_6_실행_취소와_다시_실행(vs):
    h0 = hashes(vs)
    ok(vs.run("view.classify", {"views": [V1], "discipline": "architectural"}))
    h1 = hashes(vs)
    o = org(vs, "분야별", group_by=["discipline"])
    ok(vs.run("browser.org.use", {"id": o}))
    h2 = hashes(vs)
    ok(vs.run("history.undo", {}))
    assert VB.current_id(vs.eng.st) is None and hashes(vs) != h2
    ok(vs.run("history.undo", {}))
    assert o not in vs.eng.st.el
    ok(vs.run("history.undo", {}))
    assert hashes(vs) == h0 and "discipline" not in params(vs, V1)
    for _ in range(3):
        ok(vs.run("history.redo", {}))
    assert hashes(vs) == h2 and VB.current_id(vs.eng.st) == o


def test_6_요소_삭제로도_조직을_지울_수_있다(vs):
    o = org(vs, "삭제 시험")
    ok(vs.run("browser.org.use", {"id": o}))
    ok(vs.run("element.delete", {"id": o}))
    assert o not in vs.eng.st.el and tree(vs)["org"]["builtin"] is True


# ---------------------------------------------------------------- 7. 하위호환
def test_7_쓰지_않으면_저장_해시_도면이_그대로다(vs):
    h0 = hashes(vs)
    keys = {v: set(params(vs, v)) for v in vs.eng.st.by_kind["view"]}
    strip = lambda r: [{k: v for k, v in i.items() if k != "cache"} for i in r["items"]]   # noqa: E731   (캐시 상태는 도면을 읽으면 바뀐다)
    items0 = strip(ok(vs.run("view.list", {})))
    lines0 = {v: g_of(vs).q(D.view_lines, v) for v in (V1, V2)}
    tree(vs)                                                                                          # 트리를 읽어도 아무것도 바뀌지 않는다
    ok(vs.run("browser.org.list", {}))
    assert hashes(vs) == h0 and not vs.eng.st.by_kind.get("borg")
    o = org(vs, "임시")
    ok(vs.run("browser.org.use", {"id": o}))
    ok(vs.run("view.classify", {"views": [V1, V2], "discipline": "structural", "subdiscipline": "x", "view_group": "y"}))
    assert hashes(vs) != h0
    ok(vs.run("browser.org.delete", {"id": o}))
    ok(vs.run("view.classify", {"views": [V1, V2], "clear": ["discipline", "subdiscipline", "view_group"]}))
    assert hashes(vs) == h0                                                                           # 의도·파생값·IFC 해시가 모두 처음과 같다
    assert {v: set(params(vs, v)) for v in vs.eng.st.by_kind["view"]} == keys
    assert strip(ok(vs.run("view.list", {}))) == items0
    assert lines0 == {v: g_of(vs).q(D.view_lines, v) for v in (V1, V2)}
    assert ok(vs.run("model.validate", {}))["errors"] == 0


def test_7_레지스트리_명령과_스키마(vs):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("view.classify", "mutation", "write"), ("browser.org.create", "mutation", "write"), ("browser.org.set", "mutation", "write"),
                          ("browser.org.delete", "mutation", "write"), ("browser.org.use", "mutation", "write"), ("browser.org.list", "query", "read"), ("view.tree", "query", "read"), ("sheet.tree", "query", "read")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "view.browser"
    for t in ("plan", "section", "elevation", "site", "legend", "drafting"):
        assert set(K.VIEW_CLASS_KEYS) <= set(K.VIEW_OPTIONAL[t])
    assert "borg" in K.ELEMENT_KINDS and "borg" in K.NON_IFC_KINDS and not K.ELEMENT_KINDS["borg"].ifc and "borg" in VD.DEF_KINDS and VD.FAMILY_ID["borg"] == "browser.org"
    assert K.row_params_error("view", {"name": "x", "type": "legend", "legend": "symbols", "scale": 50, "dependent_of": V1, "crop": [0, 0, 1, 1]}) is not None   # 이전 규칙 그대로
    assert VB.DISCIPLINES == ("architectural", "structural", "mechanical", "electrical", "plumbing", "coordination")
    assert set(VB.DISCIPLINE_LABEL) == set(VB.DISCIPLINES) and set(VB.KIND_LABEL) == set(VB.KIND_ORDER)
