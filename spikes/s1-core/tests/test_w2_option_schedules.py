# SPDX-License-Identifier: MPL-2.0
"""W2 예순다섯 번째 PR 기능 1(옵션을 아는 일람표·수량, baseline.md 124절).

일람표(schedule.table·takeoff·export·categories·rows·summary)가 디자인 옵션을 모르던 탓에 A안·B안의 같은 벽이 함께 세어져 물량이 부풀었다.
1. 재현: A안·B안에 같은 벽을 둔 프로젝트의 일람표 행·면적 합이 두 배로 세어지던 것(기본 = 주 모델 + 각 세트의 주 옵션)
2. 옵션 선택: 기본(main)·지정({세트: 옵션})·전체(all)·뷰(view: 뷰의 옵션 선택과 위상 필터)
3. 옵션별 비교 schedule.compare: 같은 일람표·물량표를 옵션마다 돌린 결과
4. 하위호환: 옵션을 쓰지 않은 프로젝트의 출력은 이전과 같다(키·값·해시)
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F

LV = F.LV1
SET, SET2, A, B, C3 = "로비 배치", "외벽 안", "A안", "B안", "C안"
WM, WA, WB, WB2 = (kit.mkid("1", n) for n in (901, 902, 903, 904))   # 주 모델 벽 · A안 벽 · B안 벽(A안과 같은 자리) · B안에만 있는 벽
DA, DB = kit.mkid("2", 901), kit.mkid("2", 902)
VP, VP2 = kit.mkid("4", 901), kit.mkid("4", 902)
WALL = {"level": LV, "thickness": 200, "height": 3000}


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def mk(path, with_options=True):
    """주 모델 벽 WM(6m x 3m = 18m²), A안 벽 WA·B안 벽 WB(같은 자리 4m = 12m²), B안에만 있는 벽 WB2(2m = 6m²). 세트 하나(A안이 주 옵션)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WM, "axis": [0, 0, 6000, 0], **WALL}))
    for w, ax in ((WA, [0, 5000, 4000, 5000]), (WB, [0, 5000, 4000, 5000]), (WB2, [0, 8000, 2000, 8000])):
        ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
    if with_options:
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
        ok(s.run("dopt.assign", {"ids": [WB, WB2], "set": SET, "option": B}))
    return s


def walls(s, **kw):
    a = {"category": "walls", "fields": ["name", "length", "area"], "units": "m"}
    a.update(kw)
    return ok(s.run("schedule.table", a))


def ids_of(s, **kw):
    """표에 나온 벽의 id(필드 id 를 넣어 읽는다)."""
    t = walls(s, fields=["id", "area"], **kw)
    return {r[0] for r in t["items"]}


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_같은_벽을_두_옵션에_두면_행과_면적이_두_배로_세어지지_않는다(tmp_path):
    """이전에는 A안 벽 WA 와 B안 벽 WB(같은 자리)가 모두 세어져 주 모델 + A안(30m²)이 아니라 모든 옵션 요소가 합산됐다."""
    s = mk(tmp_path / "a.dobim")
    t = walls(s)
    assert t["totals"]["count"] == 2 and t["totals"]["area"] == 30.0, t["totals"]     # WM 18 + WA 12(주 옵션 A안). 이전: 4행·48m²
    assert ids_of(s) == {WM, WA}
    s.close()


def test_1_재현_재료_물량도_옵션을_모르던_탓에_부풀었다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = ok(s.run("schedule.takeoff", {"categories": ["walls"], "units": "m"}))
    assert t["totals"]["area"] == 30.0, t["totals"]                                  # 이전: 48(WA 와 WB 가 함께)
    s.close()


# ---------------------------------------------------------------- 2. 옵션 선택
def test_2_기본은_주_모델과_세트마다_주_옵션(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert ids_of(s) == ids_of(s, options="main") == {WM, WA}
    s.close()


def test_2_지정한_옵션은_주_모델과_그_옵션만(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = walls(s, options={SET: B})
    assert ids_of(s, options={SET: B}) == {WM, WB, WB2}
    assert t["totals"]["count"] == 3 and t["totals"]["area"] == 36.0
    assert ids_of(s, options={SET: A}) == {WM, WA}
    s.close()


def test_2_전체는_이전처럼_모든_옵션_요소를_센다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    t = walls(s, options="all")
    assert t["totals"]["count"] == 4 and t["totals"]["area"] == 48.0
    assert ids_of(s, options="all") == {WM, WA, WB, WB2}
    s.close()


def test_2_지정하지_않은_세트는_주_옵션이다(tmp_path):
    """세트가 둘이면 {세트: 옵션} 에 적지 않은 세트는 그 세트의 주 옵션이 보인다(뷰의 선택과 같은 규칙)."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET2, "options": [A, C3]}))
    ok(s.run("dopt.assign", {"ids": [WM], "set": SET2, "option": C3}))                # 주 모델 벽을 다른 세트의 C안으로
    assert ids_of(s) == {WA}                                                           # WM 은 외벽 안 세트의 C안(주 옵션 아님)이라 빠진다
    assert ids_of(s, options={SET2: C3}) == {WM, WA}
    assert ids_of(s, options={SET: B, SET2: C3}) == {WM, WB, WB2}
    s.close()


def test_2_모르는_세트와_옵션은_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    e = err(s.run("schedule.table", {"category": "walls", "options": {"없는 세트": A}}), "DOPT_UNKNOWN")
    assert e["details"]["set"] == "없는 세트"
    err(s.run("schedule.table", {"category": "walls", "options": {SET: "없는 옵션"}}), "DOPT_UNKNOWN")
    err(s.run("schedule.takeoff", {"categories": ["walls"], "options": {SET: "없는 옵션"}}), "DOPT_UNKNOWN")
    s.close()


def test_2_옵션을_쓰지_않은_프로젝트에서_옵션_지정은_모르는_세트라_거절_main_all_은_그대로(tmp_path):
    s = mk(tmp_path / "a.dobim", with_options=False)
    err(s.run("schedule.table", {"category": "walls", "options": {SET: A}}), "DOPT_UNKNOWN")
    assert walls(s)["totals"]["count"] == walls(s, options="all")["totals"]["count"] == walls(s, options="main")["totals"]["count"] == 4
    s.close()


def test_2_뷰를_주면_그_뷰의_옵션_선택을_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    assert ids_of(s, view=VP) == {WM, WA}                                              # 선택이 없으면 주 옵션
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert ids_of(s, view=VP) == {WM, WB, WB2}
    assert ids_of(s) == {WM, WA}                                                       # 뷰 없이는 기본 그대로
    s.close()


def test_2_뷰를_주면_뷰_템플릿의_선택도_따르고_위상_필터도_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("phase.set", {"ids": [WA, WB, WB2], "created": "신설"}))                  # 옵션 벽은 신설, 주 모델 벽 WM 은 기존
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.phase.set", {"id": VP, "phase": "신설", "filter": "new"}))          # 신설만
    assert ids_of(s, view=VP) == {WA}                                                  # 기존 벽 WM 은 위상이, B안 벽은 옵션이 거른다
    ok(s.run("view.phase.set", {"id": VP, "phase": "신설", "filter": "existing_new"}))
    assert ids_of(s, view=VP) == {WM, WA}
    ok(s.run("view.phase.set", {"id": VP, "phase": "기존", "filter": "all"}))          # 신설 벽은 아직 짓지 않았다(미래)
    assert ids_of(s, view=VP) == {WM}
    s.close()


def test_2_응답에_어느_옵션_기준인지와_뺀_요소_수가_나온다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    d = walls(s)["design_options"]
    assert d == {"mode": "main", "choice": {SET: A}, "excluded": 2}
    d = walls(s, options={SET: B})["design_options"]
    assert d == {"mode": "select", "choice": {SET: B}, "excluded": 1}
    d = walls(s, options="all")["design_options"]
    assert d == {"mode": "all", "excluded": 0}                                            # 전체: 아무것도 빼지 않는다(세트별 선택이 없다)
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    d = walls(s, view=VP)["design_options"]
    assert d["mode"] == "view" and d["view"] == VP and d["choice"] == {SET: A} and d["excluded"] == 2 and "phase" not in d
    s.close()


def test_2_옵션과_뷰를_함께_주면_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    r = s.run("schedule.table", {"category": "walls", "options": "all", "view": VP})
    assert not r["ok"], r
    err(s.run("schedule.table", {"category": "walls", "view": WM}), "NOT_FOUND")      # 뷰가 아닌 요소
    s.close()


# ---------------------------------------------------------------- 2b. 호스트 문·창, 범주 목록, 문·벽 일람표(schedule.rows·summary)
def with_doors(s):
    """WA 에 문 DA, WB 에 문 DB. dopt.assign 의 hosted(기본)가 문을 호스트와 같은 옵션에 넣는다."""
    ok(s.run("door.place", {"id": DA, "host": WA, "offset": 1000, "width": 900, "height": 2100}))
    ok(s.run("door.place", {"id": DB, "host": WB, "offset": 1000, "width": 900, "height": 2100}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))                      # 문을 만든 뒤 다시 넣으면 호스트된 문이 따라간다
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))


def test_2b_호스트된_문은_호스트와_같은_옵션이라_함께_빠진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    with_doors(s)
    doors = lambda **kw: {r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], **kw}))["items"]}   # noqa: E731
    assert doors() == {DA} and doors(options={SET: B}) == {DB} and doors(options="all") == {DA, DB}
    t = ok(s.run("schedule.table", {"category": "multi", "categories": ["walls", "doors"], "fields": ["category", "count"], "group_by": ["category"], "itemize": False}))
    assert {tuple(r) for r in t["items"]} == {("walls", 2), ("doors", 1)}                 # 다중 범주 일람표도 같은 기준
    s.close()


def test_2b_범주_목록의_요소_수도_같은_기준이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    with_doors(s)
    cnt = lambda **kw: {i["category"]: i["count"] for i in ok(s.run("schedule.categories", kw))["items"]}   # noqa: E731
    assert cnt()["walls"] == 2 and cnt()["doors"] == 1
    assert cnt(options={SET: B})["walls"] == 3 and cnt(options="all")["walls"] == 4 and cnt(options="all")["doors"] == 2
    assert ok(s.run("schedule.categories", {}))["design_options"]["mode"] == "main"
    s.close()


def test_2b_문_벽_일람표_rows_summary_도_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    with_doors(s)
    names = lambda kind, **kw: [r[0] for r in ok(s.run("schedule.rows", {"kind": kind, **kw}))["items"]]   # noqa: E731
    assert set(names("wall")) == {WM, WA} and set(names("door")) == {DA}
    assert set(names("wall", options={SET: B})) == {WM, WB, WB2} and set(names("wall", options="all")) == {WM, WA, WB, WB2}
    e = s.run("schedule.rows", {"kind": "wall"})
    assert e["page"]["total"] == 2 and e["result"]["design_options"] == {"mode": "main", "choice": {SET: A}, "excluded": 2}
    sm = ok(s.run("schedule.summary", {"kind": "wall"}))
    assert sm["count"] == 2 and sm["total_length"] == 10000.0 and sm["design_options"]["excluded"] == 2        # 6000 + 4000
    assert ok(s.run("schedule.summary", {"kind": "wall", "options": "all"}))["count"] == 4
    assert ok(s.run("schedule.summary", {"kind": "door", "options": {SET: B}}))["count"] == 1
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert ok(s.run("schedule.summary", {"kind": "wall", "view": VP}))["count"] == 3
    s.close()


def test_2b_rows_쪽_넘김은_거른_행_기준으로_이어진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    seen, cur = [], None
    while True:
        e = s.run("schedule.rows", {"kind": "wall", "limit": 1, **({"cursor": cur} if cur else {})})
        assert e["ok"], e
        seen += [x[0] for x in e["result"]["items"]]
        cur = e["page"].get("next_cursor")
        if not cur:
            break
    assert sorted(seen) == sorted([WM, WA])                                              # B안 벽은 쪽에도 끼지 않는다
    s.close()


# ---------------------------------------------------------------- 3. 재료 물량
def test_3_재료_물량은_옵션_기준으로_센다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    tk = lambda **kw: ok(s.run("schedule.takeoff", {"categories": ["walls"], "units": "m", **kw}))   # noqa: E731
    assert tk()["totals"] == {"area": 30.0, "volume": 6.0}                                # 6m·3m·0.2m + 4m·3m·0.2m
    assert tk(options={SET: B})["totals"] == {"area": 36.0, "volume": 7.2}
    assert tk(options="all")["totals"] == {"area": 48.0, "volume": 9.6}
    assert tk()["design_options"] == {"mode": "main", "choice": {SET: A}}
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert tk(view=VP)["totals"]["area"] == 36.0
    s.close()


# ---------------------------------------------------------------- 4. 옵션별 비교
def test_4_compare_는_세트의_옵션마다_같은_일람표를_돌린다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"table": {"category": "walls", "fields": ["name", "length", "area"], "units": "m"}}))
    assert r["set"] == SET and r["main"] == A and r["kind"] == "table" and r["category"] == "walls"
    by = {o["option"]: o for o in r["options"]}
    assert [o["option"] for o in r["options"]] == [A, B] and by[A]["is_main"] and not by[B]["is_main"]
    assert by[A]["totals"] == {"count": 2, "length": 10.0, "area": 30.0} and by[B]["totals"] == {"count": 3, "length": 12.0, "area": 36.0}
    assert by[A]["matched"] == 2 and by[B]["matched"] == 3
    assert r["shared"]["totals"] == {"count": 1, "length": 6.0, "area": 18.0}              # 두 대안이 공통으로 갖는 주 모델 벽 WM
    assert by[A]["delta_vs_main"] == {"count": 0, "length": 0.0, "area": 0.0}
    assert by[B]["delta_vs_main"] == {"count": 1, "length": 2.0, "area": 6.0}
    # 옵션 하나를 지정한 일람표와 같은 숫자다
    assert by[B]["totals"] == walls(s, options={SET: B})["totals"]
    s.close()


def test_4_compare_는_그룹_소계와_물량표도_낸다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(s.run("schedule.compare", {"set": SET, "table": {"category": "walls", "fields": ["level", "area"], "group_by": ["level"], "units": "m"}}))
    by = {o["option"]: o for o in r["options"]}
    assert by[B]["groups"] == [{"key": {"level": "1F"}, "totals": {"count": 3, "area": 36.0}}]
    t = ok(s.run("schedule.compare", {"takeoff": {"categories": ["walls"], "units": "m"}}))
    assert t["kind"] == "takeoff" and t["columns"] == ["category", "level", "material", "count", "area", "volume"]
    by = {o["option"]: o for o in t["options"]}
    assert by[A]["totals"] == {"area": 30.0, "volume": 6.0} and by[B]["totals"] == {"area": 36.0, "volume": 7.2}
    assert t["shared"]["totals"] == {"area": 18.0, "volume": 3.6} and by[B]["delta_vs_main"] == {"area": 6.0, "volume": 1.2}
    assert by[B]["items"] and by[B]["items"][0][0] == "walls"
    s.close()


def test_4_compare_다른_세트는_주_옵션으로_고정한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET2, "options": [A, C3]}))
    ok(s.run("dopt.assign", {"ids": [WM], "set": SET2, "option": C3}))                   # 주 모델 벽을 외벽 안 세트의 C안(주 옵션 아님)으로
    r = ok(s.run("schedule.compare", {"set": SET, "table": {"category": "walls", "fields": ["area"], "units": "m"}}))
    by = {o["option"]: o for o in r["options"]}
    assert by[A]["totals"]["count"] == 1 and by[B]["totals"]["count"] == 2 and r["shared"]["totals"]["count"] == 0   # WM 은 외벽 안 세트의 주 옵션이 아니라 빠진다
    r2 = ok(s.run("schedule.compare", {"set": SET2, "table": {"category": "walls", "fields": ["area"], "units": "m"}}))
    by2 = {o["option"]: o for o in r2["options"]}
    assert by2[A]["totals"]["count"] == 1 and by2[C3]["totals"]["count"] == 2           # C안 = 주 모델 벽 WM + A안 벽 WA
    s.close()


def test_4_compare_거절(tmp_path):
    s = mk(tmp_path / "a.dobim", with_options=False)
    err(s.run("schedule.compare", {"table": {"category": "walls"}}), "DOPT_UNKNOWN")      # 옵션이 없으면 비교할 대안이 없다
    s.close()
    s = mk(tmp_path / "b.dobim")
    ok(s.run("dopt.set.add", {"name": SET2, "options": [A, C3]}))
    err(s.run("schedule.compare", {"table": {"category": "walls"}}), "CONSTRAINT")        # 세트가 둘이면 set 이 필요하다
    err(s.run("schedule.compare", {"set": "없는 세트", "table": {"category": "walls"}}), "DOPT_UNKNOWN")
    for bad in ({"table": {"category": "walls", "options": "all"}}, {"table": {"category": "walls"}, "takeoff": {}}, {},
                {"takeoff": {"view": VP}}):
        assert not s.run("schedule.compare", {"set": SET, **bad})["ok"], bad
    s.close()


# ---------------------------------------------------------------- 5. 내보내기
def export(s, args):
    r = s.run("schedule.export", args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return ok(s.run("schedule.export", args, confirm=r["error"]["details"]["confirm_token"]))


def csv_rows(tmp_path, name):
    raw = (tmp_path / name).read_bytes().decode("utf-8-sig")
    return [ln.split(",") for ln in raw.strip().split("\r\n")]


def test_5_내보내기는_옵션_기준을_따르고_제목에_밝힌다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = export(s, {"path": "w-main.csv", "table": {"category": "walls", "fields": ["id", "area"], "units": "m"}})
    assert r["rows"] == 2 and r["design_options"]["mode"] == "main"
    assert {x[0] for x in csv_rows(tmp_path, "w-main.csv")[1:]} == {WM, WA, "합계 (2)"}
    export(s, {"path": "w-b.csv", "table": {"category": "walls", "fields": ["id", "area"], "units": "m", "options": {SET: B}}})
    assert {x[0] for x in csv_rows(tmp_path, "w-b.csv")[1:]} == {WM, WB, WB2, "합계 (3)"}
    export(s, {"path": "t.csv", "takeoff": {"categories": ["walls"], "units": "m", "options": "all"}})
    assert csv_rows(tmp_path, "t.csv")[-1][-2:] == ["48", "9.6"]
    svg = export(s, {"path": "w.svg", "table": {"category": "walls", "units": "m", "options": {SET: B}}, "date": "2026-01-01"})
    assert svg["format"] == "svg"
    assert f"{SET}: {B}" in (tmp_path / "w.svg").read_text(encoding="utf-8")            # 시트 제목에 어느 대안인지 나온다
    assert f"{SET}: {B}" not in (tmp_path / "w.svg").read_text(encoding="utf-8").replace(f"({SET}: {B})", "")
    s.close()


# ---------------------------------------------------------------- 6. 하위호환
def test_6_옵션을_쓰지_않은_프로젝트의_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", with_options=False)
    t = walls(s)
    assert "design_options" not in t and t["totals"]["count"] == 4
    assert t == walls(s, options="all") == walls(s, options="main")                     # 인자를 줘도 같다
    for name, args in (("schedule.takeoff", {"categories": ["walls"]}), ("schedule.categories", {}), ("schedule.rows", {"kind": "wall"}), ("schedule.summary", {"kind": "wall"})):
        r = ok(s.run(name, args))
        assert "design_options" not in r, name
        assert r == ok(s.run(name, {**args, "options": "all"})), name
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    assert walls(s, view=VP)["totals"] == t["totals"]                                   # 뷰를 줘도 숨길 것이 없으면 같은 숫자
    s.close()


def test_6_옵션_세트만_있고_소속이_없으면_숫자는_같고_설명_키만_더해진다(tmp_path):
    a = mk(tmp_path / "a.dobim", with_options=False)
    b = mk(tmp_path / "b.dobim", with_options=False)
    ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ta, tb = walls(a), walls(b)
    tb = dict(tb)
    assert tb.pop("design_options") == {"mode": "main", "choice": {SET: A}, "excluded": 0}
    assert tb == ta
    a.close()
    b.close()


def test_6_켰다_끈_프로젝트도_일람표가_같다(tmp_path):
    a = mk(tmp_path / "a.dobim", with_options=False)
    b = mk(tmp_path / "b.dobim", with_options=False)
    ok(b.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(b.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    ok(b.run("dopt.unassign", {"ids": [WB]}))
    ok(b.run("dopt.set.delete", {"name": SET}))
    assert walls(a) == walls(b)
    assert ok(a.run("schedule.takeoff", {})) == ok(b.run("schedule.takeoff", {}))
    a.close()
    b.close()


def test_6_옵션_인자_스키마(tmp_path):
    """options 는 main·all 또는 {세트: 옵션}, view 는 id. 잘못된 값은 스키마가 거른다."""
    s = mk(tmp_path / "a.dobim")
    for bad in ("none", 5, ["A안"], {SET: 3}):
        assert not s.run("schedule.table", {"category": "walls", "options": bad})["ok"], bad
    assert not s.run("schedule.table", {"category": "walls", "view": "짧은 id"})["ok"]
    s.close()
