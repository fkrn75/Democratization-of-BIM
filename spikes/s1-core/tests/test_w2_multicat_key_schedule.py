# SPDX-License-Identifier: MPL-2.0
"""W2 서른아홉 번째 PR(DOC-11: 다중 카테고리 일람표·키 일람표).

1. 재현(이전 동작): 범주마다 따로 표를 뽑아야 했고, 같은 마감을 쓰는 실에 값을 하나씩 넣어야 했다. 다중 범주 표도 키 일람표 명령·요소 종류도 없었다
2. 다중 범주 일람표: 공통 필드 집합의 근거(모든 범주 필드의 교집합), 단일 표와 같은 행, 범주별 필드 거절, 정렬·묶음·합계·필터·계산·쪽 나눔·내보내기, 기존 범주 표 불변
3. 키 일람표 순수 규칙: 행 검사·값 형식·대상 범주 판정(schedules.category_of 와 같음)
4. 만들기·목록·행 더하기·고치기
5. 키 지정: 요소 속성이 키 행 값으로 정해지고 직접 바꾸는 편집은 KEYSCHED_BOUND 로 거절, 키 행을 고치면 지정한 요소가 모두 같은 트랜잭션에서 바뀐다(원자적)
6. 지우기 규칙(키 행·일람표·요소)·실행 취소·복사·일람표 사이 속성 충돌
7. 저장 재열기·IFC 왕복(IFC4·IFC2X3)·정의 검사·가져오기 규칙·병합
8. 하위호환: 쓰지 않으면 훅을 부르지 않고 저장·IFC·해시가 그대로, 레지스트리·스키마
합성 데이터만 쓴다."""
import json
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import fixture as F
from dobim_core import keyscheds as KS
from dobim_core import kinds as K
from dobim_core import schedules as SC
from dobim_core import viewdefs as VD
from dobim_core.errors import DobimError

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

SP2 = "8" + "0" * 20 + "2"
SP3 = "8" + "0" * 20 + "3"
PS = "Pset_SpaceCoveringRequirements"
SCHED = "실 마감"
COLS = [{"name": "바닥", "pset": PS, "prop": "FloorCovering", "type": "text"},
        {"name": "벽", "pset": PS, "prop": "WallCovering", "type": "text"}]


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def params(s, e):
    return s.eng.st.el[e]["params"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def psets_of(s, e):
    return s.eng.ifc.get_psets(e)


def prop(s, e, p="FloorCovering", ps=PS):
    return psets_of(s, e).get(ps, {}).get(p)


@pytest.fixture
def vs(base):
    """기준 프로젝트 + 실 셋(SP1·SP2·SP3)."""
    for i, (e, nm, cat) in enumerate(((F.SP1, "R1", "사무실"), (SP2, "R2", "복도"), (SP3, "R3", "창고"))):
        ok(base.run("space.create", {"id": e, "level": F.LV1, "boundary": [[8000 * i, 0], [8000 * i + 3000, 0], [8000 * i + 3000, 2000], [8000 * i, 2000]], "name": nm, "category": cat}))
    return base


def create(s, name=SCHED, cat="rooms", cols=None, rows=None, key_field="마감 키"):
    rows = [{"key": "A", "values": {"바닥": "타일", "벽": "도장"}}, {"key": "B", "values": {"바닥": "카펫"}}] if rows is None else rows
    return ok(s.run("schedule.key.create", {"name": name, "category": cat, "key_field": key_field, "columns": cols or COLS, "rows": rows}))


def assign(s, ids, key, name=SCHED):
    return s.run("schedule.key.assign", {"name": name, "ids": ids, "key": key})


def ksched(s, name=SCHED):
    return next(i for i in ok(s.run("schedule.key.list", {"elements": True}))["items"] if i["name"] == name)


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_다중_범주_표도_키_일람표도_없었고_실마다_값을_하나씩_넣어야_했다(vs):
    from dobim_core import registry
    reg = registry.load()
    assert {"schedule.key.create", "schedule.key.delete", "schedule.key.list", "schedule.key.row.add", "schedule.key.row.set", "schedule.key.row.delete",
            "schedule.key.assign", "schedule.key.sync"} <= set(reg)                              # 이전 origin/main 의 레지스트리에는 이 명령들이 없었다
    assert "keysched" in K.ELEMENT_KINDS and SC.MULTI == "multi"                                  # 이전에는 이 요소 종류도 다중 범주 일람표도 없었다
    r = ok(vs.run("schedule.categories", {}))
    assert "multi" in r and [i["category"] for i in r["items"]] == list(SC.CATEGORIES)            # 범주 목록 자체는 이전과 같다
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "타일"}))   # 키가 없으면 실 하나를 고쳐도 다른 실은 그대로(이전 동작과 같다)
    assert prop(vs, F.SP1) == "타일" and prop(vs, SP2) is None


# ---------------------------------------------------------------- 2. 다중 범주 일람표
def test_2_공통_필드_집합은_모든_범주_필드의_교집합이다():
    inter = set.intersection(*(set(SC.fields_of(c)) for c in SC.CATEGORIES))
    assert inter == set(SC.MULTI_FIELDS) == set(SC.COMMON_FIELDS)                                  # 근거: 한 열의 뜻이 어느 범주의 행에서나 같다
    assert tuple(SC.fields_of("multi")) == SC.MULTI_FIELDS and set(SC.default_fields("multi")) <= set(SC.MULTI_FIELDS)
    assert "length" not in SC.MULTI_FIELDS and "area" not in SC.MULTI_FIELDS                       # 범주마다 있거나 없는 필드는 뺀다


def table(s, **kw):
    return ok(s.run("schedule.table", {"category": "multi", **kw}))


@pytest.fixture
def mv(vs):
    ok(vs.run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    ok(vs.run("railing.create", {"id": F.RL1, "level": F.LV1, "path": [[0, 0], [3000, 0]], "height": 1100}))
    return vs


def test_2_다중_표의_행은_범주별_단일_표의_공통_필드와_같다(mv):
    cats = ["walls", "doors", "rooms", "floors", "railings"]
    fields = list(SC.MULTI_FIELDS)
    t = table(mv, categories=cats, fields=fields, limit=1000)
    assert t["columns"] == fields and t["categories"] == sorted(cats)
    merged = sorted(t["items"], key=lambda r: r[0])
    single = []
    for c in cats:
        r = ok(mv.run("schedule.table", {"category": c, "fields": fields, "limit": 1000}))
        assert "categories" not in r                                                                # 단일 범주 응답은 이전과 같다(키가 없다)
        single += r["items"]
    assert merged == sorted(single, key=lambda r: r[0]) and len(merged) == 3 + 2 + 3 + 1 + 1
    assert t["totals"] == {"count": len(merged)}


def test_2_범주별_필드와_잘못된_범주_조합은_거절한다(mv):
    for f in ("length", "area", "volume", "width", "height", "number", "host"):
        e = err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "doors"], "fields": [f]}), "SCHEMA_INVALID")
        assert "공유하는 필드만" in e["message"] and f in e["message"]
    for key in ("filters", "sort", "group_by"):                                                   # 필터·정렬·묶음 필드도 같은 집합만
        v = {"filters": [{"field": "area", "op": "gt", "value": 0}], "sort": [{"field": "length"}], "group_by": ["height"]}[key]
        err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "doors"], key: v}), "SCHEMA_INVALID")
    err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "doors"], "fields": ["a"], "calc": [{"name": "a", "expr": "length * 2"}]}), "SCHEMA_INVALID")
    err(mv.run("schedule.table", {"category": "multi"}), "SCHEMA_INVALID")                       # categories 가 없다
    err(mv.run("schedule.table", {"category": "multi", "categories": ["walls"]}), "SCHEMA_INVALID")   # 하나만(단일 범주는 category 로)
    err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "walls"]}), "SCHEMA_INVALID")
    err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "nope"]}), "SCHEMA_INVALID")
    err(mv.run("schedule.table", {"category": "multi", "categories": ["walls", "multi"]}), "SCHEMA_INVALID")
    err(mv.run("schedule.table", {"category": "walls", "categories": ["walls", "doors"]}), "SCHEMA_INVALID")   # 단일 범주에는 categories 를 주지 않는다


def test_2_정렬_묶음_합계_필터_계산_단위_쪽나눔은_기존_일람표_경로를_탄다(mv):
    cats = ["walls", "doors", "rooms"]
    t = table(mv, categories=cats, fields=["category", "count"], group_by=["category"], itemize=False)
    assert t["items"] == [["doors", 2], ["rooms", 3], ["walls", 3]] and t["totals"]["count"] == 8     # 묶음 행만(그룹 합계)
    assert [g["key"] for g in t["groups"]] == [{"category": "doors"}, {"category": "rooms"}, {"category": "walls"}]
    t = table(mv, categories=cats, fields=["name", "category"], filters=[{"field": "category", "op": "eq", "value": "walls"}], sort=[{"field": "name", "desc": True}])
    assert [r[0] for r in t["items"]] == ["W-000003", "W-000002", "W-000001"] and t["totals"]["count"] == 3
    t = table(mv, categories=cats, fields=["name", "elevation", "e2"], calc=[{"name": "e2", "expr": "elevation + 1"}], filters=[{"field": "category", "op": "eq", "value": "rooms"}], units="m")
    assert all(r[1] == 0 and r[2] == 1 for r in t["items"])                                         # 단위를 바꾼 뒤 계산한다(레벨 0 m + 1 m)
    r = mv.run("schedule.table", {"category": "multi", "categories": cats, "fields": ["id", "category"], "limit": 3})
    t = r["result"]
    assert len(t["items"]) == 3 and r["page"]["next_cursor"] is not None
    t2 = table(mv, categories=cats, fields=["id", "category"], limit=3, offset=3)
    assert len(t2["items"]) == 3 and not {r[0] for r in t["items"]} & {r[0] for r in t2["items"]}
    t = table(mv, categories=cats, fields=["name", "type"], filters=[{"field": "type", "op": "not_empty"}])
    assert sorted(r[0] for r in t["items"]) == ["복도", "사무실", "창고"]                                  # 실 용도가 있는 행만


def run_export(s, args):
    r = s.run("schedule.export", args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return ok(s.run("schedule.export", args, confirm=r["error"]["details"]["confirm_token"]))


def test_2_다중_표를_CSV와_시트로_내보내도_같은_일람표_경로다(mv):
    spec = {"category": "multi", "categories": ["walls", "doors", "rooms"], "fields": ["category", "name", "level", "count"], "group_by": ["category"]}
    r = run_export(mv, {"path": "m.csv", "table": spec})
    assert r["rows"] == 8 and r["columns"] == ["category", "name", "level", "count"]
    text = (mv.path.parent / "m.csv").read_bytes().decode("utf-8-sig")
    assert text.splitlines()[0] == "category,name,level,count" and "소계 doors (2)" in text and "합계 (8)" in text and "W-000001" in text
    run_export(mv, {"path": "m.svg", "table": spec, "date": "2026-01-01"})
    assert "다중 범주 일람표" in (mv.path.parent / "m.svg").read_text(encoding="utf-8")

def test_2_기존_범주_일람표의_응답_모양과_필드_의미는_그대로다(mv):
    r = ok(mv.run("schedule.table", {"category": "walls"}))
    assert sorted(r) == ["category", "columns", "groups", "items", "totals", "units"]
    assert r["columns"] == list(SC.DEFAULT_FIELDS["walls"]) and [x[0] for x in r["items"]] == ["W-000001", "W-000002", "W-000003"]
    for c in SC.CATEGORIES:                                                                         # 범주마다 쓸 수 있는 필드·기본 필드는 이전과 같다
        assert SC.fields_of(c) == SC.COMMON_FIELDS + SC.CATEGORY_FIELDS[c]
    cats = ok(mv.run("schedule.categories", {}))
    assert [i["category"] for i in cats["items"]] == list(SC.CATEGORIES) and cats["additive"] == list(SC.ADDITIVE)
    assert cats["multi"]["fields"] == list(SC.MULTI_FIELDS) and cats["multi"]["additive"] == ["count"]


# ---------------------------------------------------------------- 3. 키 일람표 순수 규칙
def good():
    return {"name": "N", "category": "rooms", "key_field": "키", "columns": [dict(c) for c in COLS], "rows": [{"key": "A", "values": ["타일", None]}]}


def test_3_행_검사는_저장_형태만_받는다():
    g = good()
    assert KS.params_error(g) is None and K.row_params_error("keysched", g) is None
    ok_assign = {**g, "assign": {"A": [F.SP1, SP2]}}
    assert KS.params_error(ok_assign) is None
    ids = sorted([F.SP1, SP2])
    bad_cases = [
        {**g, "category": "stairs"}, {**g, "name": ""}, {**g, "name": " a"}, {**g, "name": "x" * 41}, {**g, "key_field": ""}, {**g, "extra": 1},
        {**g, "columns": []}, {**g, "columns": [dict(COLS[0])] * 2}, {**g, "columns": [COLS[0], {**COLS[1], "name": "바닥"}]},        # 열 이름·속성 중복
        {**g, "columns": [{**COLS[0], "pset": "DoBIM_Intent"}]}, {**g, "columns": [{**COLS[0], "pset": "DoBIM_Defs"}]}, {**g, "columns": [{**COLS[0], "prop": "id"}]},
        {**g, "columns": [{**COLS[0], "type": "int"}]}, {**g, "columns": [{**COLS[0], "pset": "1x"}]}, {**g, "columns": [{**COLS[0], "name": "키"}]},                       # 키 열 이름과 같다
        {**g, "columns": [{"name": f"c{i}", "pset": PS, "prop": f"P{i}", "type": "text"} for i in range(7)]},
        {**g, "rows": [{"key": "B", "values": ["x", None]}, {"key": "A", "values": ["x", None]}]},                                                                       # 키 순이 아니다
        {**g, "rows": [{"key": "A", "values": ["x", None]}] * 2}, {**g, "rows": [{"key": "A", "values": ["x"]}]}, {**g, "rows": [{"key": "A", "values": ["x", 3]}]},    # 값이 열과 맞지 않는다
        {**g, "rows": [{"key": "A", "values": ["", None]}]}, {**g, "rows": [{"key": "A", "values": ["x" * 33, None]}]}, {**g, "rows": [{"key": "A"}]},
        {**g, "rows": [{"key": f"K{i:02d}", "values": ["x", None]} for i in range(25)]},
        {**g, "assign": {}}, {**g, "assign": {"Z": [F.SP1]}}, {**g, "assign": {"A": []}}, {**g, "assign": {"A": ids[::-1]}},
        {**g, "assign": {"A": ["short"]}}, {**g, "assign": {"A": [F.SP1, F.SP1]}},
        {**g, "rows": [{"key": "A", "values": ["x", None]}, {"key": "B", "values": [None, None]}], "assign": {"A": [F.SP1], "B": [F.SP1]}},                                      # 한 요소가 키 둘에
    ]
    for bad in bad_cases:
        assert KS.params_error(bad) is not None, bad
    assert KS.params_error([]) is not None and KS.params_error({"name": "N"}) is not None
    num = {**g, "columns": [{"name": "n", "pset": "P", "prop": "N", "type": "number"}, {"name": "b", "pset": "P", "prop": "B", "type": "bool"}],
           "rows": [{"key": "A", "values": [3, True]}, {"key": "B", "values": [2.5, False]}, {"key": "C", "values": [None, None]}]}
    assert KS.params_error(num) is None
    for v in ([True, True], [3.1234567, True], [float("nan"), True], [2e9, True], ["3", True], [3, 1], [3, "x"]):
        assert KS.params_error({**num, "rows": [{"key": "A", "values": v}]}) is not None, v


def test_3_값은_형식으로_바꾸고_형과_값이_모두_같아야_같다():
    assert KS.coerce("number", 3) == 3 and type(KS.coerce("number", 3)) is int and KS.coerce("number", 3.1234567) == 3.123457 and str(KS.coerce("number", -0.0)) == "0.0"
    assert KS.coerce("text", "가나") == "가나" and KS.coerce("bool", True) is True
    for t, v in (("text", ""), ("text", " a"), ("text", "x" * 33), ("text", 3), ("text", "a\x00"), ("number", True), ("number", "3"), ("number", float("inf")), ("number", 2e9),
                 ("bool", 1), ("bool", "true")):
        with pytest.raises(DobimError) as ei:
            KS.coerce(t, v)
        assert ei.value.code == "CONSTRAINT", (t, v)
    assert KS.same("a", "a") and KS.same(None, None) and not KS.same(1, True) and not KS.same(1, 1.0) and not KS.same("1", 1)


def test_3_대상_범주_판정은_일람표_범주와_같다(mv):
    ok(mv.run("slab.create", {"id": F.A1[:-1] + "9", "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "use": "roof", "fall": {"dir": 180, "pct": 2}, "drains": [[500, 2000]]}))
    ok(mv.run("pad.create", {"id": F.PD1, "level": F.LV1, "boundary": [[1000, 500], [5000, 500], [5000, 3500], [1000, 3500]], "top_offset": -300, "thickness": 300, "name": "패드"}))
    seen = {}
    for e, r in mv.eng.st.el.items():
        if r["kind"] in ("space", "wall", "door", "slab", "railing", "level"):
            seen[e] = (r["kind"], mv.eng.g.q(SC.category_of, e), {c for c in KS.CATEGORIES if KS.in_category(r, c)})
    for e, (kind, cat, ours) in seen.items():
        assert ours == ({cat} if cat in KS.CATEGORIES else set()), (e, kind, cat, ours)               # schedules.category_of 가 4개 범주로 가른 것과 같은 요소 집합
    assert {c for *_x, o in seen.values() for c in o} == set(KS.CATEGORIES)


# ---------------------------------------------------------------- 4. 만들기·목록·행
def test_4_만들고_목록으로_읽는다(vs):
    r = create(vs)
    assert r["name"] == SCHED and r["columns"] == ["바닥", "벽"] and r["rows"] == 2 and r["id"] == vs.eng.st.by_kind["keysched"].copy().pop()
    it = ksched(vs)
    assert it["category"] == "rooms" and it["key_field"] == "마감 키" and it["assigned"] == 0 and it["status"] == {"ok": 0, "differs": 0, "orphan": 0}
    assert it["columns"][0] == {"name": "바닥", "property": f"{PS}.FloorCovering", "type": "text"}
    assert [(x["key"], x["values"], x["used"]) for x in it["rows"]] == [("A", {"바닥": "타일", "벽": "도장"}, 0), ("B", {"바닥": "카펫", "벽": None}, 0)]
    assert "assign" not in params(vs, r["id"]) and "elements" in it and it["elements"] == []
    assert ok(vs.run("schedule.key.list", {"name": "없음"}))["items"] == []
    ok(vs.run("schedule.key.create", {"name": "벽 키", "category": "walls", "key_field": "K", "columns": [{"name": "방화", "pset": "Pset_WallCommon", "prop": "FireRating", "type": "text"}]}))
    assert [i["name"] for i in ok(vs.run("schedule.key.list", {}))["items"]] == [SCHED, "벽 키"] or [i["name"] for i in ok(vs.run("schedule.key.list", {}))["items"]] == ["벽 키", SCHED]


def test_4_만들기_거절_사례(vs):
    create(vs)
    h0 = hashes(vs)
    err(vs.run("schedule.key.create", {"name": SCHED, "category": "rooms", "key_field": "K", "columns": COLS}), "CONSTRAINT")                 # 이름 중복
    base = {"name": "N2", "category": "rooms", "key_field": "K", "columns": COLS}
    err(vs.run("schedule.key.create", {**base, "columns": [COLS[0], {**COLS[1], "name": "바닥"}]}), "CONSTRAINT")                           # 열 이름 중복
    err(vs.run("schedule.key.create", {**base, "columns": [COLS[0], {**COLS[1], "prop": "FloorCovering"}]}), "CONSTRAINT")                  # 속성 중복
    err(vs.run("schedule.key.create", {**base, "columns": [{**COLS[0], "pset": "DoBIM_Intent"}]}), "CONSTRAINT")                           # 예약 속성셋
    err(vs.run("schedule.key.create", {**base, "key_field": "바닥"}), "CONSTRAINT")                                                          # 키 열 이름 = 열 이름
    err(vs.run("schedule.key.create", {**base, "rows": [{"key": "A", "values": {"없는 열": "x"}}]}), "NOT_FOUND")
    err(vs.run("schedule.key.create", {**base, "rows": [{"key": "A", "values": {"바닥": 3}}]}), "CONSTRAINT")                                # 값 형식
    err(vs.run("schedule.key.create", {**base, "rows": [{"key": "A", "values": {}}, {"key": "A", "values": {}}]}), "CONSTRAINT")             # 키 중복
    err(vs.run("schedule.key.create", {**base, "category": "stairs"}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.create", {**base, "columns": []}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.create", {**base, "columns": [{**COLS[0], "prop": "id"}]}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.create", {**base, "columns": [{**COLS[0], "type": "date"}]}), "SCHEMA_INVALID")
    assert hashes(vs) == h0                                                                                                                  # 거절은 아무것도 바꾸지 않는다
    for i in range(KS.KEYSCHEDS_MAX - 1):
        ok(vs.run("schedule.key.create", {**base, "name": f"N{i}"}))
    err(vs.run("schedule.key.create", {**base, "name": "초과"}), "CONSTRAINT")                                                              # 21번째


def test_4_프로젝트_매개변수가_정의된_속성은_종류와_형식을_따른다(vs):
    ok(vs.run("param.define", {"pset": PS, "name": "FloorCovering", "type": "text", "kinds": ["wall"]}))                                     # 실에는 쓸 수 없는 정의
    err(vs.run("schedule.key.create", {"name": "N", "category": "rooms", "key_field": "K", "columns": COLS}), "CONSTRAINT")
    ok(vs.run("param.define", {"pset": PS, "name": "FloorCovering", "type": "number", "kinds": ["space"]}))                                  # 형식이 다른 정의
    err(vs.run("schedule.key.create", {"name": "N", "category": "rooms", "key_field": "K", "columns": COLS, "rows": [{"key": "A", "values": {"바닥": "타일"}}]}), "CONSTRAINT")
    ok(vs.run("schedule.key.create", {"name": "N", "category": "rooms", "key_field": "K", "columns": [{"name": "바닥", "pset": PS, "prop": "FloorCovering", "type": "number"}],
                                      "rows": [{"key": "A", "values": {"바닥": 3}}]}))


def test_4_키_행_더하기_고치기_규칙(vs):
    create(vs)
    h0 = hashes(vs)
    r = ok(vs.run("schedule.key.row.add", {"name": SCHED, "key": "0", "values": {"바닥": "석재"}}))
    assert r["rows"] == 3 and [x["key"] for x in ksched(vs)["rows"]] == ["0", "A", "B"]                                                    # 키 순으로 저장한다
    err(vs.run("schedule.key.row.add", {"name": SCHED, "key": "A"}), "CONSTRAINT")
    err(vs.run("schedule.key.row.add", {"name": "없음", "key": "Z"}), "NOT_FOUND")
    err(vs.run("schedule.key.row.add", {"name": SCHED, "key": "Z", "values": {"바닥": ""}}), "CONSTRAINT")
    err(vs.run("schedule.key.row.set", {"name": SCHED, "key": "없는 키", "values": {"바닥": "x"}}), "NOT_FOUND")
    err(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A"}), "SCHEMA_INVALID")                                                      # 바꿀 값이 없다
    err(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "x"}, "clear": ["바닥"]}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "clear": ["없는 열"]}), "NOT_FOUND")
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}, "clear": ["벽"]}))
    assert next(x for x in ksched(vs)["rows"] if x["key"] == "A")["values"] == {"바닥": "석재", "벽": None}
    ok(vs.run("schedule.key.row.delete", {"name": SCHED, "key": "0"}))
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "타일", "벽": "도장"}}))
    ok(vs.run("schedule.key.row.delete", {"name": SCHED, "key": "B"}))
    assert [x["key"] for x in ksched(vs)["rows"]] == ["A"]
    ok(vs.run("schedule.key.row.add", {"name": SCHED, "key": "B", "values": {"바닥": "카펫"}}))
    assert hashes(vs)["state"] == h0["state"]                                                                                               # 같은 내용이면 저장 상태가 같다(결정적 정렬)
    for i in range(KS.ROWS_MAX - 2):
        ok(vs.run("schedule.key.row.add", {"name": SCHED, "key": f"K{i:02d}"}))
    err(vs.run("schedule.key.row.add", {"name": SCHED, "key": "초과"}), "CONSTRAINT")                                                      # 25번째 행


# ---------------------------------------------------------------- 5. 키 지정과 직접 편집 거절
def test_5_키를_지정하면_키_행의_값이_요소_속성으로_들어간다(vs):
    create(vs)
    r = ok(assign(vs, [F.SP1, SP2], "A"))
    assert r["assigned"] == 2 and r["updated_count"] == 4 and r["moved"] == []
    for e in (F.SP1, SP2):
        assert psets_of(vs, e)[PS] == {"FloorCovering": "타일", "WallCovering": "도장"}
    assert prop(vs, SP3) is None                                                                     # 지정하지 않은 실은 그대로
    assert params(vs, vs.eng.st.by_kind["keysched"].copy().pop())["assign"] == {"A": sorted([F.SP1, SP2])}
    it = ksched(vs)
    assert it["assigned"] == 2 and it["status"]["ok"] == 2 and [x["used"] for x in it["rows"]] == [2, 0]
    r = ok(assign(vs, [SP2], "B"))                                                                   # 다른 키로 옮기면 값이 바뀐다(벽은 빈칸이라 속성이 없어진다)
    assert r["moved"] == [SP2] and psets_of(vs, SP2)[PS] == {"FloorCovering": "카펫"} and prop(vs, F.SP1) == "타일"
    assert ok(assign(vs, [SP2], "B"))["updated_count"] == 0                                           # 같은 키를 다시 지정하면 바뀌는 것이 없다


def test_5_직접_바꾸는_편집은_KEYSCHED_BOUND_로_거절한다(vs):
    create(vs)
    ok(assign(vs, [F.SP1], "A"))
    h0 = hashes(vs)
    e = err(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}), "KEYSCHED_BOUND")
    assert e["details"]["schedule"] == SCHED and e["details"]["key"] == "A" and e["details"]["element"] == F.SP1 and e["details"]["value"] == "타일" and e["details"]["attempted"] == "마루"
    err(vs.run("pset.delete", {"id": F.SP1, "pset": PS, "prop": "FloorCovering"}), "KEYSCHED_BOUND")
    assert hashes(vs) == h0 and prop(vs, F.SP1) == "타일"                                              # 아무것도 바뀌지 않았다
    r = vs.batch([{"command": "pset.set", "args": {"id": SP2, "pset": PS, "prop": "FloorCovering", "value": "x"}},
                  {"command": "pset.set", "args": {"id": F.SP1, "pset": PS, "prop": "WallCovering", "value": "y"}}])
    assert not r["ok"] and r["error"]["code"] == "KEYSCHED_BOUND" and r["error"]["path"].startswith("/commands/1") and hashes(vs) == h0   # 배치도 전체가 되돌아간다
    assert not vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}, dry_run=True)["ok"]


def test_5_같은_값을_다시_쓰는_편집과_다른_요소_다른_속성_편집은_통과한다(vs):
    create(vs)
    ok(assign(vs, [F.SP1], "A"))
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "타일"}))      # 같은 값
    ok(vs.run("pset.set", {"id": SP2, "pset": PS, "prop": "FloorCovering", "value": "마루"}))        # 지정되지 않은 다른 실
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "CeilingCovering", "value": "텍스"}))     # 같은 실의 열이 아닌 속성
    ok(vs.run("pset.set", {"id": F.SP1, "pset": "Pset_SpaceCommon", "prop": "Reference", "value": "r1"}))
    ok(vs.run("space.set", {"id": F.SP1, "category": "회의실"}))                                      # 속성이 아닌 요소 매개변수
    ok(vs.run("space.move", {"id": F.SP1, "dx": 100, "dy": 0}))
    assert prop(vs, F.SP1) == "타일" and prop(vs, SP2) == "마루"
    ok(vs.run("pset.delete", {"id": F.SP1, "pset": PS, "prop": "CeilingCovering"}))


def test_5_빈칸_열은_지정한_요소에서_속성이_없고_그_속성을_쓰는_편집은_거절한다(vs):
    create(vs)
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "WallCovering", "value": "옛 벽"}))      # 지정 전에 직접 넣어 둔 값
    r = ok(assign(vs, [F.SP1], "B"))                                                                   # B 의 벽은 빈칸
    assert prop(vs, F.SP1, "WallCovering") is None and prop(vs, F.SP1) == "카펫" and r["updated_count"] == 2
    err(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "WallCovering", "value": "x"}), "KEYSCHED_BOUND")   # 빈칸이 키의 값이다
    ok(vs.run("pset.delete", {"id": F.SP1, "pset": PS, "prop": "WallCovering"}))                       # 이미 없는 속성을 지우는 것은 바뀌는 게 없어 통과


def test_5_키_행을_고치면_지정한_요소가_모두_같은_트랜잭션에서_바뀐다(vs):
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    ok(assign(vs, [SP3], "B"))
    r = ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))
    assert r["changed"] == ["바닥"] and r["assigned"] == 2 and r["updated_count"] == 2
    assert prop(vs, F.SP1) == "석재" and prop(vs, SP2) == "석재" and prop(vs, SP3) == "카펫"
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "clear": ["벽"]}))                    # 빈칸으로 만들면 속성이 없어진다
    assert prop(vs, F.SP1, "WallCovering") is None and prop(vs, SP2, "WallCovering") is None
    assert ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))["updated_count"] == 0   # 같은 값이면 바뀌는 것이 없다
    assert ok(vs.run("history.undo", {})) is not None
    assert ok(vs.run("history.undo", {})) is not None
    assert prop(vs, F.SP1) == "타일" and prop(vs, F.SP1, "WallCovering") == "도장"                       # 되돌리기 두 번이면 키 행·요소 속성이 함께 돌아온다
    assert next(x for x in ksched(vs)["rows"] if x["key"] == "A")["values"] == {"바닥": "타일", "벽": "도장"}


def test_5_속성_갱신이_하나라도_실패하면_명령_전체가_되돌아간다(vs, monkeypatch):
    from dobim_core import commands as C
    create(vs)
    ok(assign(vs, [F.SP1, SP2, SP3], "A"))
    h0 = hashes(vs)
    real, n = C.pset_set, [0]

    def flaky(ctx, a):
        n[0] += 1
        if n[0] == 2:   # 두 번째 요소에서 실패한다
            raise DobimError("CONSTRAINT", "시험용 실패", path="/id")
        return real(ctx, a)
    monkeypatch.setattr(C, "pset_set", flaky)
    e = err(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}), "CONSTRAINT")
    assert e["details"]["schedule"] == SCHED and e["details"]["key"] == "A" and e["details"]["property"] == f"{PS}.FloorCovering" and "시험용 실패" in e["message"]
    assert hashes(vs) == h0 and prop(vs, F.SP1) == "타일" and next(x for x in ksched(vs)["rows"] if x["key"] == "A")["values"]["바닥"] == "타일"   # 앞서 갱신한 요소도 키 행도 돌아갔다
    n[0] = 0
    r = vs.batch([{"command": "schedule.key.row.set", "args": {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}}])
    assert not r["ok"] and hashes(vs) == h0
    monkeypatch.setattr(C, "pset_set", real)
    r = vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}, dry_run=True)    # 미리보기는 상태를 바꾸지 않는다
    assert r["ok"] and hashes(vs) == h0


def test_5_지정_검증_사례(vs):
    create(vs)
    h0 = hashes(vs)
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": [F.W1], "key": "A"}), "CONSTRAINT")        # 대상 범주(실)가 아니다
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": ["9" * 22], "key": "A"}), "NOT_FOUND")
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1], "key": "Z"}), "NOT_FOUND")        # 없는 키
    err(vs.run("schedule.key.assign", {"name": "없음", "ids": [F.SP1], "key": "A"}), "NOT_FOUND")
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1, F.SP1], "key": "A"}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": [], "key": "A"}), "SCHEMA_INVALID")
    err(vs.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1]}), "SCHEMA_INVALID")             # key 는 필수(null 로 해제)
    assert hashes(vs) == h0
    ok(vs.run("schedule.key.create", {"name": "벽 키", "category": "walls", "key_field": "K", "columns": [{"name": "방화", "pset": "Pset_WallCommon", "prop": "FireRating", "type": "text"}],
                                      "rows": [{"key": "W", "values": {"방화": "EI60"}}]}))
    ok(assign(vs, [F.W2], "W", "벽 키"))
    assert psets_of(vs, F.W2)["Pset_WallCommon"]["FireRating"] == "EI60"
    err(vs.run("pset.set", {"id": F.W2, "pset": "Pset_WallCommon", "prop": "FireRating", "value": "EI30"}), "KEYSCHED_BOUND")
    ok(vs.run("pset.set", {"id": F.W1, "pset": "Pset_WallCommon", "prop": "FireRating", "value": "EI30"}))
    err(vs.run("schedule.key.assign", {"name": "벽 키", "ids": [F.D1], "key": "W"}), "CONSTRAINT")        # 문은 벽 키의 대상이 아니다


def test_5_숫자와_참거짓_열도_형을_지켜_쓴다(vs):
    cols = [{"name": "수", "pset": "Pset_X", "prop": "N", "type": "number"}, {"name": "실수", "pset": "Pset_X", "prop": "F", "type": "number"}, {"name": "참", "pset": "Pset_X", "prop": "B", "type": "bool"}]
    ok(vs.run("schedule.key.create", {"name": "수치", "category": "rooms", "key_field": "K", "columns": cols,
                                      "rows": [{"key": "A", "values": {"수": 3, "실수": 2.5, "참": True}}, {"key": "B", "values": {"수": 4, "실수": 1.0, "참": False}}]}))
    ok(assign(vs, [F.SP1], "A", "수치"))
    p = psets_of(vs, F.SP1)["Pset_X"]
    assert p["N"] == 3 and type(p["N"]) is int and p["F"] == 2.5 and p["B"] is True
    ok(assign(vs, [F.SP1], "B", "수치"))
    p = psets_of(vs, F.SP1)["Pset_X"]
    assert p["F"] == 1.0 and type(p["F"]) is float and p["B"] is False and type(p["B"]) is bool
    err(vs.run("pset.set", {"id": F.SP1, "pset": "Pset_X", "prop": "F", "value": 1}), "KEYSCHED_BOUND")   # 값은 같아도 형이 다르면 다른 값이다(IFC 속성 형식이 다르다)
    err(vs.run("schedule.key.row.set", {"name": "수치", "key": "A", "values": {"수": "삼"}}), "CONSTRAINT")
    err(vs.run("schedule.key.row.set", {"name": "수치", "key": "A", "values": {"참": 1}}), "CONSTRAINT")


# ---------------------------------------------------------------- 6. 지우기 규칙·실행 취소·복사·충돌
def test_6_지정한_요소가_있는_키_행은_release_로만_지운다(vs):
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    h0 = hashes(vs)
    e = err(vs.run("schedule.key.row.delete", {"name": SCHED, "key": "A"}), "KEYSCHED_IN_USE")
    assert e["details"]["assigned"] == 2 and e["details"]["elements"] == sorted([F.SP1, SP2]) and hashes(vs) == h0
    r = ok(vs.run("schedule.key.row.delete", {"name": SCHED, "key": "A", "release": True}))
    assert r["released"] == 2 and [x["key"] for x in ksched(vs)["rows"]] == ["B"]
    assert prop(vs, F.SP1) == "타일" and prop(vs, F.SP1, "WallCovering") == "도장"                       # 요소는 지금 값을 그대로 유지한다
    assert "assign" not in params(vs, vs.eng.st.by_kind["keysched"].copy().pop()) and not vs.eng.st.ks
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}))           # 다시 직접 바꿀 수 있다


def test_6_키_일람표는_지정한_요소가_있으면_release_로만_지운다(vs):
    create(vs)
    ok(assign(vs, [F.SP1], "A"))
    sid = vs.eng.st.by_kind["keysched"].copy().pop()
    e = err(vs.run("schedule.key.delete", {"name": SCHED}), "KEYSCHED_IN_USE")
    assert e["details"]["assigned"] == 1
    err(vs.run("element.delete", {"id": sid}), "CONSTRAINT")                                            # element.delete 로는 지울 수 없다(schedule.key.delete 로만)
    r = ok(vs.run("schedule.key.delete", {"name": SCHED, "release": True}))
    assert r["released"] == 1 and sid not in vs.eng.st.el and not vs.eng.st.ks and prop(vs, F.SP1) == "타일"
    create(vs, "빈 일람표")
    assert ok(vs.run("schedule.key.delete", {"name": "빈 일람표"}))["released"] == 0                      # 지정이 없으면 그냥 지운다
    err(vs.run("schedule.key.delete", {"name": "없음"}), "NOT_FOUND")


def test_6_해제하면_값은_남고_직접_바꿀_수_있다(vs):
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    r = ok(assign(vs, [F.SP1], None))
    assert r["released"] == 1 and r["assigned"] == 1 and prop(vs, F.SP1) == "타일"
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}))
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))            # 해제한 실은 따라 바뀌지 않는다
    assert prop(vs, F.SP1) == "마루" and prop(vs, SP2) == "석재"
    assert ok(assign(vs, [SP3], None))["released"] == 0                                                  # 지정하지 않은 요소를 해제하는 것은 할 일이 없다
    assert ok(assign(vs, [F.SP1, SP2], None))["released"] == 1 and not vs.eng.st.ks


def test_6_지정한_요소를_지우면_지정도_빠지고_실행_취소가_함께_되살린다(vs):
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    h0 = hashes(vs)
    ok(vs.run("element.delete", {"id": F.SP1}))
    sid = vs.eng.st.by_kind["keysched"].copy().pop()
    assert params(vs, sid)["assign"] == {"A": [SP2]} and ksched(vs)["status"] == {"ok": 1, "differs": 0, "orphan": 0}
    ok(vs.run("space.delete", {"id": SP2}))
    assert "assign" not in params(vs, sid) and not vs.eng.st.ks                                          # 마지막 지정이 빠지면 assign 키 자체가 없다
    ok(vs.run("history.undo", {}))
    ok(vs.run("history.undo", {}))
    assert hashes(vs) == h0 and vs.eng.st.ks == {sid}


def test_6_지정_실행_취소_다시_실행은_상태_해시를_되돌린다(vs):
    create(vs)
    h0 = hashes(vs)
    ok(assign(vs, [F.SP1], "A"))
    h1 = hashes(vs)
    assert h1 != h0
    ok(vs.run("history.undo", {}))
    assert hashes(vs) == h0 and not vs.eng.st.ks and prop(vs, F.SP1) is None
    ok(vs.run("history.redo", {}))
    assert hashes(vs) == h1 and vs.eng.st.ks and prop(vs, F.SP1) == "타일"
    ok(vs.run("history.undo", {}))
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}))         # 되돌리면 지정이 없어 직접 바꿀 수 있다


def test_6_복사한_요소는_지정을_물려받지_않는다(vs):
    create(vs)
    ok(assign(vs, [F.SP1], "A"))
    r = ok(vs.run("element.copy", {"ids": [F.SP1], "dx": 0, "dy": 3000}))
    new = next(i for i in vs.eng.st.el if vs.eng.st.el[i]["kind"] == "space" and i not in (F.SP1, SP2, SP3))
    sid = vs.eng.st.by_kind["keysched"].copy().pop()
    assert r and params(vs, sid)["assign"] == {"A": [F.SP1]}                                              # 지정은 원본뿐
    ok(vs.run("pset.set", {"id": new, "pset": PS, "prop": "FloorCovering", "value": "복사본 값"}))        # 복사본은 직접 바꿀 수 있다
    err(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "마루"}), "KEYSCHED_BOUND")


def test_6_한_요소의_같은_속성을_정하는_키_일람표는_하나다(vs):
    create(vs)
    create(vs, "다른 마감", rows=[{"key": "X", "values": {"바닥": "마루"}}], cols=[COLS[0]])
    ok(assign(vs, [F.SP1], "A"))
    h0 = hashes(vs)
    e = err(vs.run("schedule.key.assign", {"name": "다른 마감", "ids": [F.SP1], "key": "X"}), "KEYSCHED_BOUND")
    assert e["details"]["schedule"] == SCHED and e["details"]["element"] == F.SP1 and hashes(vs) == h0
    ok(assign(vs, [SP2], "X", "다른 마감"))                                                                # 다른 실은 다른 일람표로 지정할 수 있다
    ok(vs.run("schedule.key.create", {"name": "벽 마감", "category": "rooms", "key_field": "K", "columns": [{"name": "천장", "pset": PS, "prop": "CeilingCovering", "type": "text"}], "rows": [{"key": "A", "values": {"천장": "텍스"}}]}))
    ok(assign(vs, [F.SP1], "A", "벽 마감"))                                                              # 같은 실이어도 속성이 다르면 일람표를 따로 쓸 수 있다
    assert prop(vs, F.SP1, "CeilingCovering") == "텍스"
    err(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "CeilingCovering", "value": "x"}), "KEYSCHED_BOUND")


def test_6_지정_수_상한(vs, monkeypatch):
    monkeypatch.setattr(KS, "ASSIGN_MAX", 2)
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    h0 = hashes(vs)
    err(assign(vs, [SP3], "B"), "CONSTRAINT")
    assert hashes(vs) == h0
    ok(assign(vs, [SP2], "B"))                                                                            # 옮기는 것은 수가 늘지 않는다


def test_6_키_일람표_명령은_점검을_거치고_history_merge_ifc_는_건너뛴다(vs):
    create(vs)
    ok(assign(vs, [F.SP1], "A"))
    assert KS.SKIP_PREFIX == ("history.", "merge.", "ifc.")
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))             # 키 명령 자신은 점검을 통과한다(값이 키 행과 같다)


def test_6_어긋난_요소는_list_가_알리고_sync_가_다시_맞춘다(vs):
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    sid = vs.eng.st.by_kind["keysched"].copy().pop()
    # 속성을 점검 없이 바꾼다: 병합·가져오기 뒤 어긋난 상태를 흉내
    vs.eng._apply_effect(["pset", F.SP1, PS, "FloorCovering", "타일", "몰래"], persist=True)
    vs.eng._apply_effect(["el", SP2, vs.eng.st.el[SP2], None], persist=True)                              # 요소가 사라진 것도 흉내(고아)
    it = ksched(vs)
    assert it["status"] == {"ok": 0, "differs": 1, "orphan": 1}
    assert {x["id"]: x["status"] for x in it["elements"]} == {F.SP1: "differs", SP2: "orphan"}
    assert next(x for x in it["elements"] if x["id"] == F.SP1)["differs"] == [f"{PS}.FloorCovering"]
    r = ok(vs.run("schedule.key.sync", {}))
    assert r["pruned"] == [SP2] and r["updated_count"] == 1 and prop(vs, F.SP1) == "타일"
    assert params(vs, sid)["assign"] == {"A": [F.SP1]} and ksched(vs)["status"] == {"ok": 1, "differs": 0, "orphan": 0}
    err(vs.run("schedule.key.sync", {"name": "없음"}), "NOT_FOUND")


# ---------------------------------------------------------------- 7. 저장·IFC·정의 검사·가져오기·병합
def test_7_저장하고_다시_열어도_키_일람표와_지정이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("space.create", {"id": F.SP1, "level": F.LV1, "boundary": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]], "name": "R1"}))
        create(s)
        ok(assign(s, [F.SP1], "A"))
        h = hashes(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and len(s.eng.st.ks) == 1                                                  # 색인도 다시 만들어진다
        err(s.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "x"}), "KEYSCHED_BOUND")
        ok(s.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))
        assert prop(s, F.SP1) == "석재" and ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _ks_defs(f):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == "keysched"}


def _rewrite_def(f, eid, edit):
    p = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == eid)
    d = json.loads(p.NominalValue.wrappedValue)
    edit(d["params"])
    d["check"] = VD.check_of(eid, d["kind"], d["params"])
    p.NominalValue = f.createIfcText(VD.canon(d))


def _space_props(f, gid):
    import ifcopenshell.util.element as UE
    names = {F.SP1: "R1", SP2: "R2"}   # 실의 IFC GlobalId 는 id 와 다르다(이름으로 찾는다). 벽은 id 가 그대로다
    el = next(s for s in f.by_type("IfcSpace") if s.Name == names[gid]) if gid in names else f.by_guid(gid)
    return UE.get_psets(el)


def _build(b):
    S.build_authored(b)
    for e, nm, i in ((F.SP1, "R1", 0), (SP2, "R2", 1)):
        ok(b.run("space.create", {"id": e, "level": F.LV1, "boundary": [[8000 * i, 0], [8000 * i + 3000, 0], [8000 * i + 3000, 2000], [8000 * i, 2000]], "name": nm}))


def test_7_IFC_왕복은_키_일람표와_지정을_되살리고_해시와_바이트가_같다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        _build(b)
        out0 = b.export("t0.ifc")
        assert _ks_defs(ifcopenshell.open(str(out0))) == {}                                              # 키 일람표가 없으면 IFC 에 정의가 없다
        ok(b.run("schedule.key.create", {"name": SCHED, "category": "rooms", "key_field": "마감 \"키\"", "columns": COLS + [{"name": "수", "pset": "Pset_X", "prop": "N", "type": "number"}],
                                         "rows": [{"key": "A", "values": {"바닥": "타일", "벽": "도장 \"흰색\"", "수": 3}}, {"key": "B", "values": {"바닥": "카펫", "수": 2.5}}]}))
        ok(b.run("schedule.key.create", {"name": "벽 키", "category": "walls", "key_field": "K", "columns": [{"name": "방화", "pset": "Pset_WallCommon", "prop": "FireRating", "type": "text"}],
                                         "rows": [{"key": "W", "values": {"방화": "EI60"}}]}))
        ok(b.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1], "key": "A"}))
        ok(b.run("schedule.key.assign", {"name": SCHED, "ids": [SP2], "key": "B"}))
        ok(b.run("schedule.key.assign", {"name": "벽 키", "ids": [F.W1, F.W3], "key": "W"}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("schedule.key.list", {"elements": True}, project="imp.dobim")["result"] == b.run("schedule.key.list", {"elements": True})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _ifc_errors(ifcopenshell.open(str(out))) == []                                            # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                # IFC2X3 검증 오류 0
        defs = _ks_defs(ifcopenshell.open(str(out)))                                                     # 정의는 DoBIM_Defs 의 정의 JSON 으로 왕복한다(IFC 표준 표현 없음)
        assert sorted(d["params"]["name"] for d in defs.values()) == sorted([SCHED, "벽 키"]) and {d["family_id"] for d in defs.values()} == {"key.schedule"}
        for path in (out, tmp_path / "t3.ifc"):                                                          # 키가 정한 값은 일반 IFC 속성으로 나간다(두 스키마 모두)
            f = ifcopenshell.open(str(path))
            assert _space_props(f, F.SP1)[PS]["FloorCovering"] == "타일" and _space_props(f, F.SP1)[PS]["WallCovering"] == "도장 \"흰색\""
            assert _space_props(f, F.SP1)["Pset_X"]["N"] == 3 and _space_props(f, SP2)[PS]["FloorCovering"] == "카펫" and "WallCovering" not in _space_props(f, SP2)[PS]
            assert _space_props(f, F.W1)["Pset_WallCommon"]["FireRating"] == "EI60" and _space_props(f, F.W3)["Pset_WallCommon"]["FireRating"] == "EI60"
        # 가져온 프로젝트에서도 지정이 그대로 동작한다
        err(b.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "x"}, project="imp.dobim"), "KEYSCHED_BOUND")
        ok(b.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}, project="imp.dobim"))
        assert b.env.engine("imp.dobim").ifc.get_psets(F.SP1)[PS]["FloorCovering"] == "석재"
    finally:
        b.close()


def test_7_변조하거나_범위를_벗어난_정의는_되살리지_않는다():
    eid = "9" * 22
    g = good()

    def parse(p, fam="key.schedule"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "keysched", "family_id": fam, "params": p}))
    assert parse(g)["params"] == g and parse({**g, "assign": {"A": [F.SP1]}})
    for bad in ({**g, "category": "x"}, {**g, "rows": [{"key": "A", "values": ["x"]}]}, {**g, "extra": 1}, {**g, "name": "\ud800"}, {**g, "assign": {"Z": [F.SP1]}},
                {**g, "columns": [{**COLS[0], "pset": "DoBIM_Defs"}]}, {**g, "rows": [{"key": "A", "values": [3, None]}]}, {**g, "assign": {"A": ["x"]}}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(g, "global.param")
    t = VD.def_text(eid, {"kind": "keysched", "family_id": "key.schedule", "params": g})
    d = json.loads(t)
    d["params"]["rows"][0]["values"][0] = "타일2"
    with pytest.raises(ValueError):                                                                     # 변조(check 불일치)
        VD.parse_def(eid, VD.canon(d))


def test_7_가장_큰_정의도_정의_텍스트_상한_안에_들고_넘으면_거절한다():
    eid = "9" * 22
    ids = [f"{i:022d}" for i in range(KS.ASSIGN_MAX)]

    def build(nrows, vlen, nids, ch, ascii_cols):
        cols = [{"name": f"{i}" + ("c" if ascii_cols else "가") * (KS.KEY_MAX - 1), "pset": "P" + "a" * 39, "prop": f"Q{i}" + "b" * 38, "type": "text"} for i in range(KS.COLS_MAX)]
        rows = [{"key": f"{i:02d}" + ("k" if ascii_cols else "나") * (KS.KEY_MAX - 2), "values": [ch * vlen] * KS.COLS_MAX} for i in range(nrows)]
        asg = {r["key"]: sorted(ids[i:nids:nrows]) for i, r in enumerate(rows) if ids[i:nids:nrows]}
        return {"name": "라" * KS.NAME_MAX, "category": "rooms", "key_field": "마" * KS.KEY_MAX, "columns": cols, "rows": rows, **({"assign": asg} if asg else {})}
    # 한글을 가득 채운 가장 큰 정의: 총 크기 상한 안에 들면 IFC 정의 텍스트 상한 안에 든다(왕복한다)
    p = build(4, KS.TEXT_MAX, 100, "다", False)
    assert K.row_params_error("keysched", p) is None
    t = VD.def_text(eid, {"kind": "keysched", "family_id": "key.schedule", "params": p})
    assert len(t) <= VD.MAX_DEF_CHARS and VD.parse_def(eid, t)["params"] == p
    p = build(KS.ROWS_MAX, 16, KS.ASSIGN_MAX, "d", True)                                                # 영문이면 행·열 수와 지정 요소 수가 모두 상한이어도 든다
    assert K.row_params_error("keysched", p) is None
    assert len(VD.def_text(eid, {"kind": "keysched", "family_id": "key.schedule", "params": p})) <= VD.MAX_DEF_CHARS
    big = build(KS.ROWS_MAX, KS.TEXT_MAX, KS.ASSIGN_MAX, "다", False)                                    # 한글을 모두 채우면 총 크기 상한이 거절한다
    assert "너무 크다" in K.row_params_error("keysched", big)

def test_7_가져올_때_지정을_되살리지_못하는_요소는_뺀다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        _build(b)
        ok(b.run("schedule.key.create", {"name": SCHED, "category": "rooms", "key_field": "K", "columns": COLS, "rows": [{"key": "A", "values": {"바닥": "타일"}}]}))
        ok(b.run("schedule.key.create", {"name": "다른", "category": "rooms", "key_field": "K", "columns": [COLS[0]], "rows": [{"key": "X", "values": {"바닥": "마루"}}]}))
        ok(b.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1], "key": "A"}))
        b.export("t.ifc")
        ids = {v["params"]["name"]: k for k, v in b.env.engine("p.dobim").st.el.items() if v["kind"] == "keysched"}
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        ghost = "9" * 22
        _rewrite_def(f, ids[SCHED], lambda p: p.update(assign={"A": sorted([F.SP1, ghost, F.W1])}))              # 없는 요소·범주가 다른 요소(벽)
        _rewrite_def(f, ids["다른"], lambda p: p.update(assign={"X": [F.SP1]}))                                    # 이름이 앞선 일람표(다른)가 같은 속성을 먼저 갖는다
        f.write(str(tmp_path / "t_bad.ifc"))
        r = b.import_ifc("t_bad.ifc", "bad.dobim")
        assert r["ok"], r
        w = r["result"]["warnings"]
        assert len(w) == 1 and "요소 3개를 되살리지 못해" in w[0], w                                               # 이름이 앞선 일람표(다른)가 먼저 정해 둔 같은 속성의 지정 + 없는 요소 + 벽 = 3개
        items = {i["name"]: i for i in ok(b.run("schedule.key.list", {"elements": True}, project="bad.dobim"))["items"]}
        assert [x["id"] for x in items["다른"]["elements"]] == [F.SP1] and items[SCHED]["assigned"] == 0                # 앞선 이름이 이긴다
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, ids["다른"], lambda p: p.update(name=SCHED))                                              # 이름이 겹친다
        f.write(str(tmp_path / "t_dup.ifc"))
        r = b.import_ifc("t_dup.ifc", "dup.dobim")
        assert r["ok"] and sum("같은 이름의 키 일람표가 더 있다" in x for x in r["result"]["warnings"]) == 2, r
        assert ok(b.run("schedule.key.list", {}, project="dup.dobim"))["items"] == []
    finally:
        b.close()


def test_7_병합_참조_옮기기는_지정_요소의_id_를_바꾼다():
    p = {**good(), "assign": {"A": sorted([F.SP1, SP2])}}
    q = K.remap_params("keysched", p, {F.SP1: "7" * 22})
    assert q["assign"] == {"A": sorted(["7" * 22, SP2])} and q["name"] == "N" and q["rows"] == p["rows"]
    assert K.remap_params("keysched", p, {"x" * 22: "y" * 22}) is p and K.remap_params("keysched", good(), {F.SP1: "7" * 22}) == good()


def test_7_병합은_같은_속성을_정하는_일람표가_둘이면_충돌로_알린다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        _build(b)
    finally:
        b.close()
    b = S.Bench(tmp_path)
    try:
        for n in ("a.dobim", "b.dobim"):
            shutil.copy(tmp_path / "p.dobim", tmp_path / n)
        ok(b.run("schedule.key.create", {"name": "A안", "category": "rooms", "key_field": "K", "columns": [COLS[0]], "rows": [{"key": "A", "values": {"바닥": "타일"}}]}, project="a.dobim"))
        ok(b.run("schedule.key.assign", {"name": "A안", "ids": [F.SP1], "key": "A"}, project="a.dobim"))
        ok(b.run("schedule.key.create", {"name": "B안", "category": "rooms", "key_field": "K", "columns": [COLS[0]], "rows": [{"key": "B", "values": {"바닥": "타일"}}]}, project="b.dobim"))
        ok(b.run("schedule.key.assign", {"name": "B안", "ids": [F.SP1], "key": "B"}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "KEYSCHED_PROP_DUPLICATE" in str(prev["result"]), prev
    finally:
        b.close()


# ---------------------------------------------------------------- 8. 하위호환
def test_8_지정이_없으면_키_점검을_부르지_않고_편집_결과가_이전과_같다(vs, monkeypatch):
    called = []
    monkeypatch.setattr(KS, "enforce", lambda ctx, name: called.append(name))
    ok(vs.run("pset.set", {"id": F.D1, "pset": "Pset_DoorCommon", "prop": "FireRating", "value": "EI60"}))
    ok(vs.run("wall.set", {"id": F.W1, "height": 2800}))
    ok(vs.run("wall.move", {"id": F.W1, "dx": 0, "dy": 100}))
    ok(vs.run("element.delete", {"id": F.D2}))
    create(vs)                                                                                         # 일람표만 있고 지정이 없어도 점검을 부르지 않는다
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))
    ok(vs.run("pset.set", {"id": F.SP1, "pset": PS, "prop": "FloorCovering", "value": "x"}))
    assert called == [] and not vs.eng.st.ks
    ok(assign(vs, [F.SP1], "A"))                                                                       # 지정이 생기면 부른다
    called.clear()
    ok(vs.run("pset.set", {"id": SP2, "pset": PS, "prop": "FloorCovering", "value": "y"}))
    assert called and called[-1] == "pset.set"


def test_8_일람표를_만들고_지정했다_풀고_지우면_의도_IFC_파생값_해시와_IFC_바이트가_처음과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        _build(b)
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("schedule.key.create", {"name": SCHED, "category": "rooms", "key_field": "K", "columns": COLS, "rows": [{"key": "A", "values": {"바닥": "타일"}}]}))
        assert b.hashes() != h0
        ok(b.run("schedule.key.row.add", {"name": SCHED, "key": "B"}))
        ok(b.run("schedule.key.row.delete", {"name": SCHED, "key": "B"}))
        ok(b.run("schedule.key.delete", {"name": SCHED}))                                              # 지정 없이 만들고 지우면 흔적이 없다
        h1 = b.hashes()
        assert {k: v for k, v in h1.items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0
        ok(b.run("schedule.key.create", {"name": SCHED, "category": "rooms", "key_field": "K", "columns": COLS, "rows": [{"key": "A", "values": {"바닥": "타일"}}]}))
        ok(b.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1], "key": "A"}))
        ok(b.run("schedule.key.assign", {"name": SCHED, "ids": [F.SP1], "key": None}))
        ok(b.run("pset.delete", {"id": F.SP1, "pset": PS, "prop": "FloorCovering"}))
        ok(b.run("schedule.key.delete", {"name": SCHED}))
        assert b.export("t2.ifc").read_bytes() == out0                                                 # 값까지 지우면 IFC 바이트도 처음과 같다(키로 정한 값은 일반 속성이었다)
    finally:
        b.close()


def test_8_지정한_요소_행에는_지정_키가_없고_다른_요소_행은_그대로다(vs):
    before = {e: json.dumps(vs.eng.st.el[e], sort_keys=True) for e in vs.eng.st.el}
    create(vs)
    ok(assign(vs, [F.SP1, SP2], "A"))
    ok(vs.run("schedule.key.row.set", {"name": SCHED, "key": "A", "values": {"바닥": "석재"}}))
    after = {e: json.dumps(vs.eng.st.el[e], sort_keys=True) for e in vs.eng.st.el if e in before}
    assert after == before                                                                              # 요소 행은 바이트까지 같다(지정은 키 일람표 행에만 있다)
    assert [e for e in vs.eng.st.el if e not in before] == [vs.eng.st.by_kind["keysched"].copy().pop()]


def test_8_다중_범주_표는_모델_상태를_바꾸지_않는다(mv):
    h0 = hashes(mv)
    table(mv, categories=["walls", "doors", "rooms"])
    assert hashes(mv) == h0


def test_8_레지스트리_명령과_스키마_오류_코드(vs):
    from dobim_core import registry
    from dobim_core.errors import EXIT_CODES
    reg = registry.load()
    for n, kind, risk in (("schedule.key.create", "mutation", "write"), ("schedule.key.delete", "mutation", "write"), ("schedule.key.row.add", "mutation", "write"),
                          ("schedule.key.row.set", "mutation", "write"), ("schedule.key.row.delete", "mutation", "write"), ("schedule.key.assign", "mutation", "write"),
                          ("schedule.key.sync", "mutation", "write"), ("schedule.key.list", "query", "read")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "model.keysched"
    for c in ("KEYSCHED_BOUND", "KEYSCHED_IN_USE"):
        assert EXIT_CODES[c] == 1
    assert "keysched" in K.NON_IFC_KINDS and "keysched" in VD.DEF_KINDS and VD.FAMILY_ID["keysched"] == "key.schedule" and not K.ELEMENT_KINDS["keysched"].ifc
    assert err(vs.run("schedule.key.create", {"name": "N", "category": "rooms", "key_field": "K", "columns": COLS, "extra": 1}), "SCHEMA_INVALID")
    assert err(vs.run("schedule.key.assign", {"name": "N", "ids": [F.SP1], "key": "A", "x": 1}), "SCHEMA_INVALID")
    assert err(vs.run("schedule.key.delete", {"name": "N", "release": "maybe"}), "SCHEMA_INVALID")
    assert not ok(vs.run("schedule.key.list", {}))["items"]
    assert ok(vs.run("commands.describe", {"name": "schedule.key.assign"}))["name"] == "schedule.key.assign"
    assert ok(vs.run("commands.describe", {"name": "schedule.table"}))["name"] == "schedule.table"
