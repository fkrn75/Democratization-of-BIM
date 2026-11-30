# SPDX-License-Identifier: MPL-2.0
"""W2 서른 번째 PR(VIEW-19: 뷰 복제·상세 복제·종속 뷰·맞춤선).

1. 재현(이전 동작): 같은 설정으로 만든 두 뷰는 서로 따라가지 않았고, 뷰의 치수·태그는 다른 뷰로 복사할 수 없었다(2D 작도 draft.copy 만 가능)
2. 뷰 복제: plain(설정만)·detailing(주석까지·콜아웃 뷰)·dependent(종속 뷰). 이름 자동 규칙, 뷰 종류별 허용표
3. 종속 뷰: 부모의 설정을 따른다(가시성·필터·축척·뷰 범위·템플릿·맞춤선), 고치면 거절, 부모 주석이 자르기 안에서 보인다, 부모 삭제(reject·delete·detach), 독립 뷰로 굳히기
4. 맞춤선: 부모 평면에 긋고 종속 뷰마다 그린다, 이웃 뷰 참조(시트)
5. 출력: 도면(증분 = 전체)·GUI 장면·시트·내보내기·IFC 정의 왕복·병합
합성 데이터만 쓴다(재현 입력은 일반화한 좌표)."""
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import drafting as DRF
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import scene as SC
from dobim_core import viewdep as VDP
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V = F.V1
SEC = F.V2
SH2 = "9" + "0" * 19 + "77"
LEFT = [-1000, -2000, 3000, 5000]      # 평면의 왼쪽 절반(x <= 3000)
RIGHT = [3000, -2000, 7000, 5000]      # 오른쪽 절반(x >= 3000)
FAR = [8000, 6000, 12000, 9000]        # 모델 밖(아무 주석도 걸리지 않는다)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def same_as_full(s, views):
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for v in views:
        assert g.q(D.view_lines, v) == full.q(D.view_lines, v)
        assert g.q(D.view_fills, v) == full.q(D.view_fills, v)
        assert g.q(AN.view_annots, v) == full.q(AN.view_annots, v)
        assert g.q(DRF.view_drafts, v) == full.q(DRF.view_drafts, v)
        assert g.q(D.view_labels, v) == full.q(D.view_labels, v)


def lines(s, v):
    return g_of(s).q(D.view_lines, v)


def annot_ids(s, v):
    return [it[1] for it in g_of(s).q(AN.view_annots, v)]


def draft_ids(s, v):
    return sorted({it[1] for it in g_of(s).q(DRF.view_drafts, v)})


def params(s, v):
    return s.eng.st.el[v]["params"]


def ids_of(s, kind, view):
    return sorted(i for i in s.eng.st.by_kind.get(kind, ()) if s.eng.st.el[i]["params"].get("view") == view)


D1T, D2T = "7" + "0" * 19 + "d1", "7" + "0" * 19 + "d2"   # 뷰 안 왼쪽·오른쪽에만 있는 2D 작도
DL, DRr = "7" + "0" * 19 + "d3", "7" + "0" * 19 + "d4"


def build_vs(base):
    """기준 프로젝트 + 평면 뷰 V(치수 A1·태그 TG1·2D 작도 3개: 둘은 뷰 왼쪽·오른쪽 끝에만 걸린다)."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("annot.dim.create", {"id": F.A1, "view": V, "a": f"wall:{F.W1}#trim.start", "b": f"wall:{F.W1}#trim.end"}))
    ok(base.run("annot.tag.create", {"id": F.TG1, "view": V, "target": F.W1, "fields": ["name"]}))
    ok(base.run("draft.create", {"id": F.DR1, "view": V, "shape": "line", "pts": [[0, -1500], [6000, -1500]]}))
    ok(base.run("draft.create", {"id": DL, "view": V, "shape": "line", "pts": [[400, 4400], [800, 4400]]}))
    ok(base.run("draft.create", {"id": DRr, "view": V, "shape": "line", "pts": [[5400, 4400], [5800, 4400]]}))
    return base


@pytest.fixture
def vs(base):
    return build_vs(base)


def dup(s, mode="plain", src=V, **kw):
    a = {"id": src, "mode": mode}
    a.update(kw)
    return ok(s.run("view.duplicate", a))


def dep(s, crop, src=V, **kw):
    return dup(s, "dependent", src, crop=crop, **kw)["id"]


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_뷰_복제_명령이_없었고_주석은_다른_뷰로_복사할_수_없었다(vs):
    from dobim_core import registry
    # 새 명령은 등록돼 있다(이전 origin/main 의 레지스트리 305개에는 뷰 복제·종속·맞춤선 명령이 없었다)
    assert {"view.duplicate", "view.dependent.detach", "view.matchline.create", "view.matchline.delete"} <= set(registry.load())
    # 같은 설정으로 따로 만든 두 뷰는 서로 따라가지 않는다(종속이 아니라 독립 뷰)
    ok(vs.run("view.create", {"id": F.V2, "name": "1F 평면 B", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(vs.run("view.vg.set", {"id": V, "category": "wall", "color": "#c00000"}))
    assert "vg" not in params(vs, F.V2) and "dependent_of" not in params(vs, F.V2)
    # 2D 작도는 draft.copy 로 옮길 수 있었지만 치수·태그는 옮길 방법이 없었다
    ok(vs.run("draft.copy", {"ids": [F.DR1], "to_view": F.V2}))
    assert len(ids_of(vs, "draft", F.V2)) == 1 and not ids_of(vs, "dim", F.V2) and not ids_of(vs, "tag", F.V2)


# ---------------------------------------------------------------- 2. 복제: 설정만
def test_2_plain_복제는_설정을_복사하고_주석은_복사하지_않는다(vs):
    ok(vs.run("view.set", {"id": V, "crop": [-500, -500, 6500, 4500], "dims": True, "scale": 50}))
    ok(vs.run("view.filter.set", {"id": V, "name": "두꺼운 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "200"}], "color": "#0050c0"}))
    r = dup(vs)
    assert r["name"] == "1F 평면 사본 1" and r["mode"] == "plain" and r["source"] == V and "copied" not in r
    p, q = params(vs, V), params(vs, r["id"])
    assert {k: v for k, v in p.items() if k != "name"} == {k: v for k, v in q.items() if k != "name"}
    assert q is not p and q["filters"] is not p["filters"]   # 깊은 복사: 한쪽을 고쳐도 다른 쪽이 안 변한다
    assert not ids_of(vs, "dim", r["id"]) and not ids_of(vs, "tag", r["id"]) and not ids_of(vs, "draft", r["id"])
    assert lines(vs, r["id"]) == lines(vs, V) and annot_ids(vs, r["id"]) == []
    ok(vs.run("view.filter.delete", {"id": r["id"], "name": "두꺼운 벽"}))
    assert "filters" in params(vs, V) and "filters" not in params(vs, r["id"])
    same_as_full(vs, [V, r["id"]])


def test_2_이름_자동_규칙과_지정_id(vs):
    a = dup(vs)["name"]
    b = dup(vs)["name"]
    assert (a, b) == ("1F 평면 사본 1", "1F 평면 사본 2")
    first = next(v for v in vs.eng.st.by_kind["view"] if params(vs, v)["name"] == a)
    assert dup(vs, src=first)["name"] == "1F 평면 사본 3"           # 사본을 복제해도 '사본 사본'이 되지 않는다
    r = dup(vs, name="내가 정한 이름", new_id="4" + "0" * 19 + "ab")
    assert r["id"] == "4" + "0" * 19 + "ab" and params(vs, r["id"])["name"] == "내가 정한 이름"
    err(vs.run("view.duplicate", {"id": V, "name": "내가 정한 이름"}))                       # 이름 겹침
    err(vs.run("view.duplicate", {"id": V, "new_id": r["id"]}))                              # id 겹침
    err(vs.run("view.duplicate", {"id": "9" * 22}), "NOT_FOUND")
    long = "가" * 64
    ok(vs.run("view.set", {"id": V, "name": long}))
    assert len(dup(vs)["name"]) <= 64                                                        # 이름이 길어도 64자 안
    ok(vs.run("history.undo", {}))
    ok(vs.run("history.undo", {}))
    assert params(vs, V)["name"] == "1F 평면"


# ---------------------------------------------------------------- 2. 복제: 상세 복제
def test_2_detailing_복제는_주석을_새_id로_복사한다(vs):
    ok(vs.run("annot.dim.chain", {"view": V, "refs": [f"wall:{F.W1}#trim.start", f"door:{F.D1}#jamb.start", f"door:{F.D1}#jamb.end", f"wall:{F.W1}#trim.end"]}))
    before = {k: len(vs.eng.st.by_kind.get(k, ())) for k in ("dim", "tag", "draft")}
    r = dup(vs, "detailing")
    assert r["copied"] == {"dim": before["dim"], "tag": 1, "draft": 3}
    n = r["id"]
    for kind in ("dim", "tag", "draft"):
        mine, src = ids_of(vs, kind, n), ids_of(vs, kind, V)
        assert len(mine) == len(src) == before[kind] and not set(mine) & set(src)       # 새 id, 원본은 그대로
    for kind in ("dim", "tag"):                                                         # 참조는 그대로 모델 요소를 가리킨다
        assert sorted(sorted((p["a"], p["b"]) if kind == "dim" else (p["target"],)) for p in (params(vs, i) for i in ids_of(vs, kind, n))) == \
               sorted(sorted((p["a"], p["b"]) if kind == "dim" else (p["target"],)) for p in (params(vs, i) for i in ids_of(vs, kind, V)))
    # 자동 이름은 새 id 끝 6자, 연속 치수 묶음은 복사본끼리 새 묶음이 된다
    for i in ids_of(vs, "dim", n):
        p = params(vs, i)
        assert p["name"] == f"DIM-{i[-6:]}" or p["name"].startswith("DIM-")
        if "group" in p:
            assert p["group"] in ids_of(vs, "dim", n) and p["group"] not in ids_of(vs, "dim", V)
    assert [i for i in ids_of(vs, "dim", n) if "group" in params(vs, i)] and {params(vs, i)["gk"] for i in ids_of(vs, "dim", n) if "gk" in params(vs, i)} == {"chain"}
    assert len(annot_ids(vs, n)) == len(annot_ids(vs, V)) and set(annot_ids(vs, n)).isdisjoint(annot_ids(vs, V))
    assert lines(vs, n) == lines(vs, V)
    same_as_full(vs, [V, n])
    # 모델을 고치면 두 뷰의 치수가 함께 따라간다(연관 치수 그대로)
    ok(vs.run("wall.move", {"id": F.W2, "dx": 300, "dy": 0}))
    assert [it[2:5] for it in g_of(vs).q(AN.view_annots, n) if it[0] == "dim"] != []
    # 복사본을 지워도 원본 주석은 그대로
    ok(vs.run("view.delete", {"id": n}))
    assert len(ids_of(vs, "dim", V)) == before["dim"] and not ids_of(vs, "dim", n)
    ok(vs.run("history.undo", {}))
    assert len(ids_of(vs, "dim", n)) == before["dim"]


def test_2_콜아웃_뷰도_함께_복제한다(vs):
    c = ok(vs.run("view.callout", {"id": F.VC1, "parent": V, "rect": [-500, -800, 2500, 800], "name": "C1 벽 상세", "scale": 20}))["id"]
    ok(vs.run("draft.create", {"id": F.DR2, "view": c, "shape": "line", "pts": [[0, 0], [500, 0]]}))
    err(vs.run("view.duplicate", {"id": V, "with_callouts": True}), "SCHEMA_INVALID")      # plain 에는 못 쓴다
    r = dup(vs, "detailing", with_callouts=True)
    assert r["copied"]["callout"] == 1
    cc = [v for v in vs.eng.st.by_kind["view"] if params(vs, v).get("parent") == r["id"]]
    assert len(cc) == 1 and params(vs, cc[0])["name"] == "C1 벽 상세 사본 1" and params(vs, cc[0])["crop"] == [-500, -800, 2500, 800]
    assert len(ids_of(vs, "draft", cc[0])) == 1
    assert VDP.dependents(vs.eng.st, V) == [] and [v for v in vs.eng.st.by_kind["view"] if params(vs, v).get("parent") == V] == [c]   # 원본 콜아웃은 그대로
    # with_callouts 없이는 콜아웃 뷰를 복제하지 않는다
    r2 = dup(vs, "detailing")
    assert "callout" not in r2["copied"] and not [v for v in vs.eng.st.by_kind["view"] if params(vs, v).get("parent") == r2["id"]]


# ---------------------------------------------------------------- 2. 허용표
def _types(s):
    out = {"plan": V}
    out["rcp"] = ok(s.run("view.rcp", {"name": "1F RCP", "level": F.LV1}))["id"]
    out["area"] = ok(s.run("view.area_plan", {"name": "1F 면적", "level": F.LV1, "scheme": "gross"}))["id"]
    out["section"] = ok(s.run("view.create", {"id": SEC, "name": "A-A 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))["id"]
    out["elevation"] = ok(s.run("view.create", {"name": "S 입면", "type": "elevation", "dir": "S"}))["id"]
    out["site"] = ok(s.run("view.create", {"name": "배치", "type": "site"}))["id"]
    out["legend"] = ok(s.run("view.legend", {"name": "범례", "content": "symbols"}))["id"]
    out["drafting"] = ok(s.run("view.drafting", {"name": "상세 D-01"}))["id"]
    out["callout"] = ok(s.run("view.callout", {"id": F.VC1, "parent": V, "rect": [-500, -800, 2500, 800], "name": "C1 벽 상세"}))["id"]
    return out


NO_DEP = {"legend", "drafting", "callout"}


def test_2_뷰_종류별_허용표(vs):
    t = _types(vs)
    for cls, v in t.items():
        assert VDP.view_class(params(vs, v)) == cls
        for mode in ("plain", "detailing"):
            r = dup(vs, mode, v)
            assert VDP.view_class(params(vs, r["id"])) == cls and params(vs, r["id"])["type"] == params(vs, v)["type"]
            assert {k: x for k, x in params(vs, r["id"]).items() if k != "name"} == {k: x for k, x in params(vs, v).items() if k != "name"}
            assert lines(vs, r["id"]) == lines(vs, v)                                            # 설정이 같으니 같은 도면
        if cls in NO_DEP:
            e = err(vs.run("view.duplicate", {"id": v, "mode": "dependent", "crop": LEFT}))
            assert VDP.duplicate_error(params(vs, v), "dependent") == e["message"]
        else:
            d = dep(vs, LEFT, v)
            assert VDP.view_class(params(vs, d)) == "dependent" and params(vs, d)["type"] == params(vs, v)["type"]
            same_as_full(vs, [d])
    # 종속 뷰는 어떤 모드로도 복제하지 않는다
    d = dep(vs, LEFT)
    for mode in ("plain", "detailing"):
        err(vs.run("view.duplicate", {"id": d, "mode": mode}))
    err(vs.run("view.duplicate", {"id": d, "mode": "dependent", "crop": RIGHT}))
    assert VDP.duplicate_error(params(vs, d), "plain") is not None
    # 스키마: 종속에는 crop 이 필요하고 다른 모드는 crop 을 못 쓴다
    assert not vs.run("view.duplicate", {"id": V, "mode": "dependent"})["ok"]
    assert not vs.run("view.duplicate", {"id": V, "mode": "plain", "crop": LEFT})["ok"]
    assert not vs.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [5, 0, 1, 1]})["ok"]


# ---------------------------------------------------------------- 3. 종속 뷰
def test_3_종속_뷰는_부모_설정에_자기_자르기만_가진다(vs):
    ok(vs.run("view.set", {"id": V, "scale": 50, "dims": True}))
    ok(vs.run("view.vg.set", {"id": V, "category": "wall", "color": "#c00000"}))
    ok(vs.run("view.template.create", {"id": F.VT1, "name": "T1", "scale": 50}))
    ok(vs.run("view.template.apply", {"view": V, "template": F.VT1}))
    d = dep(vs, LEFT)
    p, q = params(vs, V), params(vs, d)
    assert q["dependent_of"] == V and q["crop"] == LEFT and "parent" not in q and q["name"] == "1F 평면 종속 1"
    assert {k: v for k, v in q.items() if k not in ("name", "crop", "dependent_of")} == {k: v for k, v in p.items() if k != "name"}        # 부모 설정 그대로(템플릿 포함)
    assert q["template"] == F.VT1 and q["scale"] == 50 and q["level"] == F.LV1
    assert lines(vs, d) == D._crop_lines(lines(vs, V), tuple(float(c) for c in LEFT))           # 도면 = 부모 도면의 자르기 안
    assert dep(vs, RIGHT)
    assert VDP.dependents(vs.eng.st, V) == sorted([d, next(x for x in vs.eng.st.by_kind["view"] if params(vs, x).get("crop") == RIGHT)])
    # 부모를 고치는 모든 길이 종속 뷰를 같은 트랜잭션에서 따라 고친다
    rev = vs.eng.rev
    for name, args in (("view.set", {"id": V, "cut_height": 1500}), ("view.set", {"id": V, "scale": 100}),
                       ("view.template.set", {"id": F.VT1, "scale": 25}),
                       ("view.template.apply", {"view": V, "template": None}),
                       ("view.vg.set", {"id": V, "category": "door", "hidden": True}),
                       ("view.filter.set", {"id": V, "name": "f", "cats": ["wall"], "rules": [], "color": "#0050c0"}), ("view.filter.delete", {"id": V, "name": "f"}),
                       ("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000]})):
        ok(vs.run(name, args))
        for x in VDP.dependents(vs.eng.st, V):
            assert VDP.dependent_params(params(vs, V), params(vs, x)["name"], params(vs, x)["crop"], V) == params(vs, x), name
    assert params(vs, d)["scale"] == 25 and params(vs, d)["cut_height"] == 1500 and "template" not in params(vs, d)
    assert vs.eng.rev > rev
    # 실행 취소는 부모와 종속 뷰를 함께 되돌린다
    for _ in range(8):
        ok(vs.run("history.undo", {}))
    assert params(vs, d)["scale"] == 50 and params(vs, d)["template"] == F.VT1 and "cut_height" in params(vs, d) and params(vs, d)["cut_height"] == 1200
    same_as_full(vs, [V, d])


def test_3_종속_뷰에서_부모_설정을_고치면_거절한다(vs):
    d = dep(vs, LEFT)
    for name, args in (("view.set", {"id": d, "scale": 20}), ("view.set", {"id": d, "cut_height": 900}), ("view.set", {"id": d, "dims": True}),
                       ("view.set", {"id": d, "clear_crop": True}),
                       ("view.vg.set", {"id": d, "category": "wall", "hidden": True}),
                       ("view.filter.set", {"id": d, "name": "f", "cats": ["wall"], "rules": [], "hidden": True}),
                       ("view.filter.delete", {"id": d, "name": "f"}),
                       ("view.template.apply", {"view": d, "template": None}),
                       ("view.matchline.create", {"view": d, "p1": [0, 0], "p2": [10, 0]})):
        e = err(vs.run(name, args))
        assert "부모 뷰" in e["message"], (name, e)
    ok(vs.run("view.template.create", {"id": F.VT1, "name": "T1", "scale": 100}))
    err(vs.run("view.template.apply", {"view": d, "template": F.VT1}))
    # 이름과 자르기는 종속 뷰 자신의 값이다
    ok(vs.run("view.set", {"id": d, "name": "왼쪽 시트용", "crop": [-1000, -2000, 2000, 5000]}))
    assert params(vs, d)["name"] == "왼쪽 시트용" and params(vs, d)["crop"] == [-1000, -2000, 2000, 5000]
    ok(vs.run("view.set", {"id": V, "scale": 75}))
    assert params(vs, d)["name"] == "왼쪽 시트용" and params(vs, d)["crop"] == [-1000, -2000, 2000, 5000] and params(vs, d)["scale"] == 75   # 부모를 고쳐도 이름·자르기는 그대로
    # 템플릿 id 로 같은 커맨드는 부모와 무관(템플릿을 고치면 종속 뷰도 따라간다)
    ok(vs.run("view.template.apply", {"view": V, "template": F.VT1}))
    ok(vs.run("view.vg.set", {"id": F.VT1, "category": "wall", "color": "#00aa00"}))
    assert g_of(vs).q(__import__("dobim_core.viewvg", fromlist=["x"]).view_settings, d) == g_of(vs).q(__import__("dobim_core.viewvg", fromlist=["x"]).view_settings, V)
    ok(vs.run("view.template.delete", {"id": F.VT1}))
    assert "template" not in params(vs, d) and params(vs, d)["vg"] == params(vs, V)["vg"]


def test_3_부모_주석이_종속_뷰_자르기_안에서_보인다(vs):
    left, right, far = dep(vs, LEFT), dep(vs, RIGHT), dep(vs, FAR)
    assert annot_ids(vs, V) == [F.A1, F.TG1] and draft_ids(vs, V) == sorted([F.DR1, DL, DRr])
    assert set(annot_ids(vs, left)) == {F.A1, F.TG1} and set(annot_ids(vs, right)) == {F.A1, F.TG1}   # 걸치는 주석은 양쪽에서 보인다
    assert draft_ids(vs, left) == sorted([F.DR1, DL]) and draft_ids(vs, right) == sorted([F.DR1, DRr])   # 한쪽 끝에만 있는 작도는 그쪽에서만
    assert annot_ids(vs, far) == [] and draft_ids(vs, far) == []
    # 종속 뷰 자신의 주석은 그 뷰에만 있다
    mine = ok(vs.run("draft.create", {"id": F.DR3, "view": left, "shape": "line", "pts": [[0, 0], [100, 0]]}))["id"]
    assert mine in draft_ids(vs, left) and mine not in draft_ids(vs, V) and mine not in draft_ids(vs, right)
    d2 = ok(vs.run("annot.dim.create", {"id": "5" + "0" * 19 + "d9", "view": left, "a": f"wall:{F.W3}#trim.start", "b": f"wall:{F.W3}#trim.end"}))["id"]
    assert d2 in annot_ids(vs, left) and d2 not in annot_ids(vs, V)
    # 부모 주석을 모델을 따라 옮기면 보이는 곳이 바뀐다 / 부모 주석을 지우면 종속 뷰에서도 사라진다
    ok(vs.run("draft.move", {"ids": [DL], "dx": 8000, "dy": 0}))
    assert DL not in draft_ids(vs, left) and DL in draft_ids(vs, V)                      # 옮기면 종속 뷰 자르기 밖으로 나가 거기서는 안 보인다
    ok(vs.run("draft.delete", {"ids": [DRr]}))
    assert DRr not in draft_ids(vs, right)
    ok(vs.run("element.delete", {"id": F.TG1}))
    assert F.TG1 not in annot_ids(vs, left)
    # 증분 = 전체, GUI 장면에도 같은 주석이 있다
    same_as_full(vs, [V, left, right, far])
    scene = g_of(vs).q(SC.view_scene, left)                                              # GUI 장면에도 부모의 주석이 같은 id 로 있다
    assert any(t[0] == "dim" and t[1] == F.A1 for t in scene) and not any(t[1] == F.TG1 for t in scene)
    assert ok(vs.run("view.scene", {"id": left}))


def test_3_종속_뷰_도면_그림은_내보내기에서도_보통_뷰와_같다(vs, tmp_path):
    left = dep(vs, LEFT)
    ok(vs.run("view.vg.set", {"id": V, "category": "wall", "color": "#c00000", "cut_weight": 0.7}))
    for ext in ("svg", "pdf", "dxf", "png"):
        r = ok(destructive(vs, "view.export", {"id": left, "path": f"d.{ext}", "overwrite": True}))
        assert r["bytes"] > 100 and r["annotations"] >= 2
    svg = (vs.path.parent / "d.svg").read_text(encoding="utf-8")
    assert "#c00000" in svg                                                              # 부모의 그래픽 재정의가 종속 뷰에도 걸린다
    r = ok(destructive(vs, "view.export", {"id": V, "path": "p.svg", "overwrite": True}))
    r2 = ok(destructive(vs, "view.export", {"id": left, "path": "p2.svg", "overwrite": True}))
    assert r2["segments"] < r["segments"] and r["annotations"] == r2["annotations"]
    # 시트: 종속 뷰도 보통 뷰처럼 올리고 뷰포트·번호를 준다
    right = dep(vs, RIGHT)
    ok(vs.run("sheet.define", {"id": F.SH1, "name": "평면 왼쪽", "views": [left], "paper": "A3", "sheet_number": "A-101", "date": "2026-01-01"}))
    ok(vs.run("sheet.define", {"id": SH2, "name": "평면 오른쪽", "views": [right], "paper": "A3", "sheet_number": "A-102", "date": "2026-01-01"}))
    ok(vs.run("sheet.viewport.set", {"id": F.SH1, "view": left, "at": [30, 30], "number": "1", "title": "1층 평면(왼쪽)"}))
    out = ok(destructive(vs, "sheet.render", {"id": F.SH1, "path": "s.svg", "overwrite": True}))
    assert out["views"][0]["number"] == "1"
    assert ok(vs.run("view.refs", {"id": left}))["items"][0]["ref"] == {"number": "1", "sheet_number": "A-101", "sheet": F.SH1}


# ---------------------------------------------------------------- 3. 부모 삭제·독립 뷰
def test_3_부모를_지울_때_종속_뷰_처리(vs):
    left, right = dep(vs, LEFT), dep(vs, RIGHT)
    e = err(vs.run("view.delete", {"id": V}))
    assert left in e["message"] and "dependents" in e["hint"]
    # delete: Revit 처럼 종속 뷰도 함께 지운다(자기 주석 포함)
    mine = ok(vs.run("draft.create", {"id": F.DR3, "view": left, "shape": "line", "pts": [[0, 0], [100, 0]]}))["id"]
    h0 = {k: v for k, v in vs.eng.hashes().items() if k != "rev"}
    r = ok(vs.run("view.delete", {"id": V, "dependents": "delete"}))
    assert r["deleted"][0] == V and {left, right, mine, F.A1, F.TG1, F.DR1} <= set(r["deleted"]) and "detached" not in r
    assert not [v for v in vs.eng.st.by_kind.get("view", ())]
    ok(vs.run("history.undo", {}))
    assert VDP.dependents(vs.eng.st, V) == sorted([left, right]) and mine in vs.eng.st.el
    assert {k: v for k, v in vs.eng.hashes().items() if k != "rev"} == h0                  # 되돌리면 부모·종속 뷰·주석이 모두 처음 그대로
    # detach: 종속 뷰를 독립 뷰로 굳히고 보이던 부모 주석을 복사한다
    r = ok(vs.run("view.delete", {"id": V, "dependents": "detach"}))
    assert r["detached"] == sorted([left, right]) and V in r["deleted"]
    for v in (left, right):
        assert "dependent_of" not in params(vs, v) and params(vs, v)["crop"] in (LEFT, RIGHT) and params(vs, v)["level"] == F.LV1
    assert len(annot_ids(vs, left)) == 2 and len(annot_ids(vs, right)) == 2 and set(annot_ids(vs, left)).isdisjoint({F.A1, F.TG1})   # 복사본
    assert len(draft_ids(vs, left)) == 3 and mine in draft_ids(vs, left)                                                        # DR1·DL + 자기 작도
    ok(vs.run("history.undo", {}))
    assert {k: v for k, v in vs.eng.hashes().items() if k != "rev"} == h0
    # 종속 뷰가 시트에 올라 있으면 함께 지우기를 거절한다(시트를 조용히 고치지 않는다)
    ok(vs.run("sheet.define", {"id": F.SH1, "name": "S", "views": [left], "paper": "A3", "sheet_number": "A-101", "date": "2026-01-01"}))
    err(vs.run("view.delete", {"id": V, "dependents": "delete"}))
    err(vs.run("view.delete", {"id": left}))
    ok(vs.run("view.delete", {"id": right}))                                    # 시트에 없는 종속 뷰는 그냥 지운다
    assert VDP.dependents(vs.eng.st, V) == [left]
    # 콜아웃 뷰가 종속 뷰를 부모로 쓰면 함께 지우기도 거절한다
    cv = ok(vs.run("view.callout", {"id": F.VC1, "parent": left, "rect": [0, 0, 500, 500], "name": "C1"}))["id"]
    ok(vs.run("sheet.delete", {"id": F.SH1}))
    err(vs.run("view.delete", {"id": V, "dependents": "delete"}))
    assert "dependent_of" not in params(vs, cv)                                 # 콜아웃 뷰는 종속 뷰가 아니다


def test_3_독립_뷰로_굳히기(vs):
    d = dep(vs, LEFT)
    ok(vs.run("view.set", {"id": V, "scale": 50}))
    before_lines, before_annots, before_drafts = lines(vs, d), annot_ids(vs, d), draft_ids(vs, d)
    r = ok(vs.run("view.dependent.detach", {"id": d}))
    assert r["detached_from"] == V and r["copied"] == {"dim": 1, "tag": 1, "draft": 2}
    assert "dependent_of" not in params(vs, d) and params(vs, d)["scale"] == 50
    assert lines(vs, d) == before_lines and len(annot_ids(vs, d)) == len(before_annots) and len(draft_ids(vs, d)) == len(before_drafts)   # 도면이 갑자기 바뀌지 않는다
    assert set(annot_ids(vs, d)).isdisjoint(before_annots)
    ok(vs.run("view.set", {"id": V, "scale": 100}))                                # 이제 부모를 따라가지 않는다
    assert params(vs, d)["scale"] == 50
    ok(vs.run("view.vg.set", {"id": d, "category": "wall", "hidden": True}))       # 독립 뷰는 자기 설정을 고칠 수 있다
    err(vs.run("view.dependent.detach", {"id": d}))                                   # 종속 뷰가 아니다
    err(vs.run("view.dependent.detach", {"id": V}))
    # 주석 없이 굳히기: 부모 주석은 보이지 않게 된다
    d2 = dep(vs, RIGHT)
    r2 = ok(vs.run("view.dependent.detach", {"id": d2, "with_annots": False}))
    assert r2["copied"] == {"dim": 0, "tag": 0, "draft": 0} and annot_ids(vs, d2) == []
    ok(vs.run("history.undo", {}))
    assert params(vs, d2)["dependent_of"] == V and len(annot_ids(vs, d2)) == 2


def test_3_뷰_목록과_뷰_참조에_부모_종속_관계가_나온다(vs):
    items0 = {i["id"]: i for i in ok(vs.run("view.list", {}))["items"]}
    assert "dependents" not in items0[V] and "dependent_of" not in items0[V]          # 종속 뷰가 없으면 항목은 이전과 같다
    left, right = dep(vs, LEFT), dep(vs, RIGHT)
    items = {i["id"]: i for i in ok(vs.run("view.list", {}))["items"]}
    assert items[V]["dependents"] == sorted([left, right]) and items[left]["dependent_of"] == V and "dependents" not in items[left]
    assert items[left]["crop"] == LEFT
    rf = {i["id"]: i for i in ok(vs.run("view.refs", {}))["items"]}
    assert rf[V]["dependents"] == sorted([left, right]) and rf[left]["dependent_of"] == V and rf[left]["rect"] == LEFT
    assert "dependents" not in rf[left] and "dependent_of" not in rf[V]


def test_3_뷰_개수_상한과_종속_뷰_이름(vs):
    for i in range(VDP.DEPENDENTS_MAX):
        dep(vs, [0 + i, 0, 100 + i, 100])
    err(vs.run("view.duplicate", {"id": V, "mode": "dependent", "crop": LEFT}))
    names = {params(vs, v)["name"] for v in VDP.dependents(vs.eng.st, V)}
    assert len(names) == VDP.DEPENDENTS_MAX and "1F 평면 종속 1" in names and f"1F 평면 종속 {VDP.DEPENDENTS_MAX}" in names


# ---------------------------------------------------------------- 4. 맞춤선
def test_4_맞춤선을_긋고_지운다(vs):
    plain_lines = lines(vs, V)
    r = ok(vs.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000]}))
    assert r == {"view": V, "label": "M1", "count": 1}
    assert ok(vs.run("view.matchline.create", {"view": V, "p1": [0, 2000], "p2": [6000, 2000]}))["label"] == "M2"
    assert params(vs, V)["matchlines"][0] == {"label": "M1", "p1": [3000.0, -1000.0], "p2": [3000.0, 5000.0]}
    err(vs.run("view.matchline.create", {"view": V, "p1": [0, 0], "p2": [5, 0], "label": "M1"}))        # 이름 겹침
    assert not vs.run("view.matchline.create", {"view": V, "p1": [0, 0], "p2": [0.1, 0]})["ok"]         # 너무 짧다
    err(vs.run("view.matchline.create", {"view": SEC, "p1": [0, 0], "p2": [5, 0]}), "NOT_FOUND")
    ok(vs.run("view.create", {"id": SEC, "name": "A-A 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    err(vs.run("view.matchline.create", {"view": SEC, "p1": [0, 0], "p2": [5, 0]}))                      # 평면만
    c = ok(vs.run("view.callout", {"id": F.VC1, "parent": V, "rect": [0, 0, 100, 100], "name": "C1"}))["id"]
    err(vs.run("view.matchline.create", {"view": c, "p1": [0, 0], "p2": [5, 0]}))                        # 콜아웃 뷰에는 못 긋는다
    ok(vs.run("view.matchline.delete", {"view": V, "label": "M1"}))
    err(vs.run("view.matchline.delete", {"view": V, "label": "M1"}), "NOT_FOUND")
    ok(vs.run("view.matchline.delete", {"view": V, "label": "M2"}))
    assert "matchlines" not in params(vs, V) and lines(vs, V) == plain_lines                                                             # 없으면 키 자체가 없다


def test_4_맞춤선_그림은_양쪽_종속_뷰에_자르기_안만_그려진다(vs):
    left, right = dep(vs, LEFT), dep(vs, RIGHT)
    plain = lines(vs, V)
    ok(vs.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"}))
    for v in (V, left, right):
        ml = [ln for ln in lines(vs, v) if ln[0] == "symbol" and abs(ln[1] - 3000) < 1e-6 and abs(ln[3] - 3000) < 1e-6]
        assert len(ml) >= 4, (v, len(ml))                                                              # 1점쇄선: 마디 여러 개(축척 1:100 에서 마디 한 쌍 = 900mm)
        lab = [t for t in g_of(vs).q(D.view_labels, v) if "맞춤선 M1" in t[2]]
        assert len(lab) == 1 and LEFT[0] <= lab[0][0] <= RIGHT[2]
    assert len(lines(vs, V)) > len(plain)
    # 자르기 밖은 그리지 않는다: 오른쪽 절반으로 자르면 선이 x=3000 에서 만난다 / FAR 뷰에는 선도 이름도 없다
    far = dep(vs, FAR)
    assert not [ln for ln in lines(vs, far) if ln[0] == "symbol" and ln[1] == 3000] and not [t for t in g_of(vs).q(D.view_labels, far) if "맞춤선" in t[2]]
    # GUI 장면에도 있다(뷰 단위 그림)
    sc = g_of(vs).q(SC.view_scene, left)
    assert any(t[0] == "view" and any(abs(ln[1] - 3000) < 1e-6 for ln in t[2]) and any("맞춤선" in x[2] for x in t[4]) for t in sc)
    same_as_full(vs, [V, left, right, far])
    # 맞춤선을 지우면 종속 뷰의 선도 사라진다 / 되돌리면 돌아온다
    ok(vs.run("view.matchline.delete", {"view": V, "label": "M1"}))
    assert lines(vs, V) == plain and "matchlines" not in params(vs, left)
    ok(vs.run("history.undo", {}))
    assert params(vs, left)["matchlines"] == params(vs, V)["matchlines"]
    # 크기가 과하면 실선 하나로(마디 수 상한), 선분 수는 상한 안
    ok(vs.run("view.matchline.create", {"view": V, "p1": [0, -9_000_000], "p2": [0, 9_000_000], "label": "L"}))
    assert len([ln for ln in lines(vs, V) if ln[0] == "symbol" and ln[1] == 0.0 and ln[3] == 0.0]) < 6000


def test_4_이웃_뷰는_맞춤선_건너편_종속_뷰다(vs):
    left, right, far = dep(vs, LEFT), dep(vs, RIGHT), dep(vs, FAR)
    ok(vs.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"}))
    st = vs.eng.st
    m = params(vs, V)["matchlines"][0]
    assert VDP.neighbors(st, left, m) == [right] and VDP.neighbors(st, right, m) == [left]
    assert VDP.neighbors(st, V, m) == [] and VDP.neighbors(st, far, m) == []                           # 부모·선에 닿지 않는 뷰는 이웃이 없다
    ok(vs.run("view.set", {"id": right, "crop": [4500, -2000, 7000, 5000]}))                          # 선에 닿지 않게 옮기면 이웃이 아니다
    assert VDP.neighbors(vs.eng.st, left, m) == []
    rf = {i["id"]: i for i in ok(vs.run("view.refs", {}))["items"]}
    assert rf[left]["matchlines"] == [{"label": "M1", "neighbors": []}]
    ok(vs.run("view.set", {"id": right, "crop": RIGHT}))
    rf = {i["id"]: i for i in ok(vs.run("view.refs", {}))["items"]}
    assert rf[left]["matchlines"] == [{"label": "M1", "neighbors": [right]}] and rf[right]["matchlines"] == [{"label": "M1", "neighbors": [left]}]


def test_4_시트에_이웃_뷰_참조가_나온다(vs):
    left, right = dep(vs, LEFT), dep(vs, RIGHT)
    ok(vs.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"}))
    ok(vs.run("sheet.define", {"id": F.SH1, "name": "왼쪽", "views": [left], "paper": "A3", "sheet_number": "A-101", "date": "2026-01-01", "marks": True,
                               "viewports": [{"view": left, "number": "1"}]}))
    ok(vs.run("sheet.define", {"id": SH2, "name": "오른쪽", "views": [right], "paper": "A3", "sheet_number": "A-102", "date": "2026-01-01", "marks": True,
                               "viewports": [{"view": right, "number": "2"}]}))

    def render(sid, name):
        ok(destructive(vs, "sheet.render", {"id": sid, "path": name, "overwrite": True}))
        return (vs.path.parent / name).read_text(encoding="utf-8")

    def group(svg, gid):
        i = svg.index(f'id="{gid}')
        return svg[i:svg.index("</g>", i)]
    a, b = render(F.SH1, "a.svg"), render(SH2, "b.svg")
    ga, gb = group(a, "matchline-refs"), group(b, "matchline-refs")
    assert ">2<" in ga and ">A-102<" in ga and ">1<" not in ga                       # 왼쪽 시트에는 오른쪽 이웃(상세 번호 2 / A-102)
    assert ">1<" in gb and ">A-101<" in gb and ">A-102<" not in gb
    # 번호가 없으면 참조가 없다 / marks 가 꺼져 있으면 그리지 않는다
    ok(vs.run("sheet.viewport.set", {"id": SH2, "view": right, "clear": True}))
    assert "matchline-refs" not in render(F.SH1, "a2.svg")
    ok(vs.run("history.undo", {}))
    ok(vs.run("sheet.define", {"id": F.SH1, "name": "왼쪽", "views": [left], "paper": "A3", "sheet_number": "A-101", "date": "2026-01-01",
                               "viewports": [{"view": left, "number": "1"}]}))
    assert "matchline-refs" not in render(F.SH1, "a3.svg")
    # 이웃이 시트에 같이 올라가 있으면 그 시트의 번호로 참조한다
    ok(destructive(vs, "sheet.export", {"views": [left, right], "path": "e.svg", "paper": "A1", "sheet_number": "A-900", "marks": True, "overwrite": True,
                                      "viewports": [{"view": left, "number": "7"}, {"view": right, "number": "8"}]}))
    e = (vs.path.parent / "e.svg").read_text(encoding="utf-8")
    assert ">8<" in group(e, "matchline-refs") and ">A-900<" in group(e, "matchline-refs")


def test_4_단면_입면_종속_뷰는_평면에_절단선_기호를_겹쳐_그리지_않는다(vs):
    from dobim_core import sheet_model as SM
    ok(vs.run("view.create", {"id": SEC, "name": "A-A 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(vs.run("view.create", {"id": F.VR1, "name": "N 입면", "type": "elevation", "dir": "N"}))
    secs0, elevs0 = SM.view_marks(g_of(vs))
    ds, de = dep(vs, [0, 0, 3000, 4000], SEC), dep(vs, [0, 0, 3000, 4000], F.VR1)
    secs, elevs = SM.view_marks(g_of(vs))
    assert secs == secs0 and elevs == elevs0 and ds not in {s["id"] for s in secs} and de not in {e["id"] for e in elevs}
    # 종속 단면은 부모 절단선을 따라간다
    ok(vs.run("view.set", {"id": SEC, "p1": [-1000, 2500], "p2": [7000, 2500]}))
    assert params(vs, ds)["p1"] == [-1000, 2500]


# ---------------------------------------------------------------- 5. 저장·IFC·병합
def test_5_저장하고_다시_열어도_같다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build_vs(s)
        left, right = dep(s, LEFT), dep(s, RIGHT)
        ok(s.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000]}))
        r = dup(s, "detailing")
        h = s.eng.hashes()
        snap = {v: dict(params(s, v)) for v in s.eng.st.by_kind["view"]}
        dims = ids_of(s, "dim", r["id"])
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert {v: dict(params(s, v)) for v in s.eng.st.by_kind["view"]} == snap
        assert {k: x for k, x in s.eng.hashes().items() if k != "rev"} == {k: x for k, x in h.items() if k != "rev"}
        assert VDP.dependents(s.eng.st, V) == sorted([left, right])
        assert set(annot_ids(s, left)) == {F.A1, F.TG1}
        assert ids_of(s, "dim", r["id"]) == dims                                      # 복제한 주석 id 도 같다
        ok(s.run("view.set", {"id": V, "scale": 50}))                                 # 다시 열어도 종속 뷰가 따라간다
        assert params(s, left)["scale"] == 50 and params(s, right)["scale"] == 50
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def test_5_IFC_왕복은_종속_뷰와_맞춤선을_되살리고_해시가_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("annot.dim.create", {"id": F.A1, "view": V, "a": f"wall:{F.W1}#trim.start", "b": f"wall:{F.W1}#trim.end"}))
        ok(b.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"}))
        ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": LEFT}))
        ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": RIGHT}))
        ok(b.run("view.duplicate", {"id": V, "mode": "detailing"}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        strip = lambda r: [{k: v for k, v in i.items() if k != "cache"} for i in r["result"]["items"]]   # noqa: E731
        assert strip(b.run("view.list", {}, project="imp.dobim")) == strip(b.run("view.list", {}))
        assert b.run("view.refs", {}, project="imp.dobim")["result"] == b.run("view.refs", {})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        # IFC4·IFC2X3 검증 오류 0(뷰 정의는 속성셋에 실린다)
        import ifcopenshell
        import ifcopenshell.validate

        def errors(f):
            lg = ifcopenshell.validate.json_logger()
            ifcopenshell.validate.validate(f, lg, express_rules=True)
            return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]
        assert errors(ifcopenshell.open(str(out))) == []
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"] and errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []
        # 가져온 프로젝트에서 부모를 고치면 종속 뷰가 따라간다
        ok(b.run("view.set", {"id": V, "scale": 50}, project="imp.dobim"))
        assert all(i["scale"] == 50 for i in ok(b.run("view.list", {}, project="imp.dobim"))["items"] if i["id"] == V or i.get("dependent_of") == V)
    finally:
        b.close()


def test_5_변조하거나_어긋난_종속_정의는_되살리지_않는다():
    eid = "9" * 22
    base_v = {"name": "D1", "type": "plan", "level": F.LV1, "cut_height": 1200, "view_depth": 300, "scale": 100}

    def parse(extra):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": "view", "family_id": "view.basic", "params": {**base_v, **extra}}))
    parse({"crop": [0, 0, 1, 1], "dependent_of": V})
    parse({"matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [10.0, 0.0]}]})
    for bad in ({"dependent_of": V},                                               # crop 없음
                {"crop": [0, 0, 1, 1], "dependent_of": V, "parent": V},            # 콜아웃과 겹침
                {"crop": [0, 0, 1, 1], "dependent_of": "x"},                       # id 형식
                {"matchlines": []}, {"matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [0.0, 0.0]}]},
                {"matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [1.0, 0.0]}] * 2},
                {"matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [1e9, 0.0]}]},
                {"matchlines": [{"label": "", "p1": [0.0, 0.0], "p2": [1.0, 0.0]}]},
                {"matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [1.0, 0.0], "x": 1}]}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):                                                # 구간(단면) 종속 뷰에는 맞춤선이 없다
        VD.parse_def(eid, VD.def_text(eid, {"kind": "view", "family_id": "view.basic", "params": {"name": "S", "type": "section", "p1": [0.0, 0.0], "p2": [10.0, 0.0],
                                                                                              "depth": 100.0, "flip": False, "scale": 100, "matchlines": [{"label": "M1", "p1": [0.0, 0.0], "p2": [1.0, 0.0]}]}}))


def test_5_가져올_때_부모를_잃은_종속_뷰는_독립_뷰가_되고_상속_설정은_부모에_맞춘다(tmp_path):
    from dobim_core import foreign as FO
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        left = ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": LEFT}))["id"]
        b.export("t.ifc")
        import ifcopenshell
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        # 파일 안의 정의를 직접 고쳐 어긋나게 한다: 종속 뷰의 축척만 부모와 다르게
        from dobim_core import viewdefs as VDX
        import json
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == left)
        d = json.loads(prop.NominalValue.wrappedValue)
        d["params"]["scale"] = 33
        d["check"] = VDX.check_of(left, d["kind"], d["params"])
        prop.NominalValue = f.createIfcText(VDX.canon(d))
        f.write(str(tmp_path / "t_stale.ifc"))
        r = b.import_ifc("t_stale.ifc", "stale.dobim")
        assert r["ok"] and any("부모 뷰의 값으로" in w for w in r["result"]["warnings"]), r
        item = next(i for i in ok(b.run("view.list", {}, project="stale.dobim"))["items"] if i["id"] == left)
        assert item["scale"] == 100 and item["dependent_of"] == V
        # 부모 정의를 지운(되살리지 못한) 파일: 종속 뷰는 잘라낸 독립 뷰로 되살린다
        f2 = ifcopenshell.open(str(tmp_path / "t.ifc"))
        pv = next(p for p in f2.by_type("IfcPropertySingleValue") if p.Name == V)
        d = json.loads(pv.NominalValue.wrappedValue)
        d["params"]["scale"] = 0   # 범위를 벗어난 값: 부모 정의를 되살리지 못한다
        pv.NominalValue = f2.createIfcText(VDX.canon(d))
        f2.write(str(tmp_path / "t_orphan.ifc"))
        r = b.import_ifc("t_orphan.ifc", "orphan.dobim")
        assert r["ok"] and any("부모 뷰를 되살리지 못해" in w for w in r["result"]["warnings"]), r
        item = next(i for i in ok(b.run("view.list", {}, project="orphan.dobim"))["items"] if i["id"] == left)
        assert "dependent_of" not in item and item["crop"] == LEFT
    finally:
        b.close()


def test_5_병합은_어긋난_종속_뷰를_충돌로_알린다(tmp_path):
    from dobim_core import merge as MG
    del MG   # 규칙 이름은 병합 미리보기 응답으로 확인한다
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="anc.dobim"))
    finally:
        b.close()
    import shutil
    for n in ("a.dobim", "b.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("view.set", {"id": V, "scale": 50}, project="a.dobim"))                                   # 한쪽은 부모를 고치고
        ok(b.run("view.duplicate", {"id": V, "mode": "dependent", "crop": LEFT}, project="b.dobim"))     # 다른 쪽은 종속 뷰를 만든다
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"], prev
        assert prev["result"]["conflict_count"] >= 1 and "VIEW_DEPENDENT_STALE" in str(prev["result"]), prev["result"]
    finally:
        b.close()


# ---------------------------------------------------------------- 6. 하위호환
def test_6_복제를_쓰지_않으면_그대로다(vs):
    h0 = {k: v for k, v in vs.eng.hashes().items() if k != "rev"}
    keys = {v: set(params(vs, v)) for v in vs.eng.st.by_kind["view"]}
    items = ok(vs.run("view.list", {}))["items"]
    assert all("dependents" not in i and "dependent_of" not in i and "matchlines" not in i for i in items)
    # 복제·종속 뷰·맞춤선을 만들었다 지우면 의도·IFC·파생값이 처음과 같다
    d = dep(vs, LEFT)
    cp = dup(vs, "detailing")["id"]
    ok(vs.run("view.matchline.create", {"view": V, "p1": [3000, -1000], "p2": [3000, 5000]}))
    assert {k: v for k, v in vs.eng.hashes().items() if k != "rev"} != h0
    ok(vs.run("view.matchline.delete", {"view": V, "label": "M1"}))
    ok(vs.run("view.delete", {"id": cp}))
    ok(vs.run("view.delete", {"id": d}))
    assert {k: v for k, v in vs.eng.hashes().items() if k != "rev"} == h0                                  # 의도·파생값·IFC 해시가 모두 처음과 같다
    assert {v: set(params(vs, v)) for v in vs.eng.st.by_kind["view"]} == keys
    assert ok(vs.run("model.validate", {}))["errors"] == 0
    # 새 키를 쓰지 않는 뷰의 도면(선·채움·문자·주석)은 이전 질의와 같다
    assert "matchlines" not in g_of(vs).q(D.view_opts, V)
    assert [t for t in g_of(vs).q(D.view_labels, V) if "맞춤선" in t[2]] == []


def test_6_뷰_종류별_도면은_바뀌지_않는다(vs):
    t = _types(vs)
    plain = {cls: (lines(vs, v), g_of(vs).q(D.view_labels, v), g_of(vs).q(AN.view_annots, v)) for cls, v in t.items()}
    for cls, v in t.items():
        if cls not in NO_DEP:
            dep(vs, LEFT, v)
            ok(vs.run("view.delete", {"id": VDP.dependents(vs.eng.st, v)[0]}))
    assert plain == {cls: (lines(vs, v), g_of(vs).q(D.view_labels, v), g_of(vs).q(AN.view_annots, v)) for cls, v in t.items()}


def test_6_레지스트리_명령과_스키마(vs):
    from dobim_core import registry
    reg = registry.load()
    for n in ("view.duplicate", "view.dependent.detach", "view.matchline.create", "view.matchline.delete"):
        assert n in reg and reg[n].examples and reg[n].kind == "mutation" and reg[n].risk == "write"
    assert "dependent_of" in K.VIEW_OPTIONAL["plan"] and "matchlines" in K.VIEW_OPTIONAL["plan"] and "matchlines" not in K.VIEW_OPTIONAL["section"]
    assert "dependent_of" in K.VIEW_OPTIONAL["section"] and "dependent_of" in K.VIEW_OPTIONAL["elevation"] and "dependent_of" in K.VIEW_OPTIONAL["site"]
    assert "dependent_of" not in K.VIEW_OPTIONAL["legend"] and "dependent_of" not in K.VIEW_OPTIONAL["drafting"]
    assert K.row_params_error("view", {"name": "x", "type": "legend", "legend": "symbols", "scale": 50, "dependent_of": V, "crop": [0, 0, 1, 1]}) is not None


def test_2_복제를_되돌리면_뷰와_주석이_함께_사라지고_다시_하면_같은_id로_돌아온다(vs):
    h0 = {k: v for k, v in vs.eng.hashes().items() if k != "rev"}
    for mode, kw in (("plain", {}), ("detailing", {}), ("dependent", {"crop": LEFT})):
        r = dup(vs, mode, **kw)
        ok(vs.run("history.undo", {}))
        assert r["id"] not in vs.eng.st.el and {k: v for k, v in vs.eng.hashes().items() if k != "rev"} == h0
        ok(vs.run("history.redo", {}))
        assert r["id"] in vs.eng.st.el
        ok(vs.run("history.undo", {}))
    assert len(vs.eng.st.by_kind["view"]) == 1 and len(vs.eng.st.by_kind["dim"]) == 1 and len(vs.eng.st.by_kind["draft"]) == 3


def test_3_종속_뷰의_일괄_태그는_부모가_이미_단_대상을_건너뛴다(vs):
    left = dep(vs, LEFT)
    r = ok(vs.run("annot.tag.all", {"view": left, "kinds": ["wall"], "fields": ["name"]}))
    targets = {t["target"] for t in r["tags"]}
    assert F.W1 not in targets and targets == {F.W2, F.W3}                     # W1 은 부모의 태그 TG1 이 이 뷰에 보인다
    assert set(annot_ids(vs, left)) >= {F.TG1} and len(ids_of(vs, "tag", left)) == 2
    far = dep(vs, FAR)
    assert {t["target"] for t in ok(vs.run("annot.tag.all", {"view": far, "kinds": ["wall"]}))["tags"]} == {F.W1, F.W2, F.W3}   # 부모 태그가 안 보이는 뷰에는 모두 단다


def test_3_도면_점검은_종속_단면_뷰에_보이는_부모_높이_치수를_센다(vs):
    ok(vs.run("view.create", {"id": SEC, "name": "A-A 단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000]}))
    ok(vs.run("annot.dim.heights", {"view": SEC, "kinds": ["floor", "overall"]}))
    sheet = {"id": F.SH1, "name": "단면", "paper": "A3", "project_name": "예시", "sheet_number": "A-301", "date": "2026-01-01"}

    def item09():
        return next(i for i in ok(vs.run("drawing.check", {}))["items"] if i["id"] == "KR-DRW-09")
    ok(vs.run("sheet.define", dict(sheet, views=[SEC])))
    want = item09()
    assert want["applicable"] == 3 and want["failed"] == 1                                # 층고·최고 높이는 있고 반자높이(슬래브가 없어 못 만든다)만 없다
    ds = dep(vs, [-1000, -2000, 3000, 9000], SEC)
    ok(vs.run("sheet.define", dict(sheet, views=[ds])))
    assert item09() == want                                                                # 종속 단면만 시트에 올려도 부모 높이 치수가 보여 같은 판정이다
    ok(vs.run("sheet.define", dict(sheet, views=[dep(vs, FAR, SEC)])))
    assert item09()["failed"] == 3                                                         # 부모 치수가 자르기 밖이면 안 보인다(세 종류 모두 없음)
