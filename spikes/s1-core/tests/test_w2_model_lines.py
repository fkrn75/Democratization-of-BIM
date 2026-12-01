# SPDX-License-Identifier: MPL-2.0
"""W2 서른세 번째 PR(모델 선·모델 문자 ARC-45).

1. 순수 규칙(modelgeom.py·xform): 검사·3점 원호·글 너비·외곽 상자·읽는 방향·강체 변환
2. 재현(이전 동작): 3D 선은 없었다 — 상세 선(draft)은 한 뷰에만 보이고 다른 뷰·다른 높이의 같은 자리에는 나오지 않는다
3. 모델 선: 만들기·고치기·옮기기·지우기·목록 + 거절 사례
4. 도면: 평면(뷰 범위 안만)·단면·입면 투영·가림·선 스타일·증분 = 전체, 범주 가시성, 내보내기
5. 작업 평면: 참조 평면에 놓기·평면 추종·평면에서 떨어지는 이동 거절·work_view·평면 지우기
6. 모델 문자: 만들기·외곽 상자·평면 글/입면 글·고치기·정렬·평면 추종
7. 편집: element.copy·rotate·mirror, 삭제·실행 취소
8. 출력: DoBIM_Defs 왕복(IFC 신원 없음)·IFC4/IFC2X3 검증·가져오기
9. 하위호환: 쓰지 않으면 그대로
합성 데이터만 쓴다(실사용 재현 입력은 일반화한 좌표)."""
import sys
from math import hypot

import ifcopenshell
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import drafting as DRF
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import modelgeom as MG
from dobim_core import queries as Q
from dobim_core import scene as SC
from dobim_core import viewvg as VG
from dobim_core import xform as X

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2, V3 = F.V1, F.V2, "4" + "0" * 19 + "v3"
RPA = F.RP1
MLA, MLB, MTA, MTB = F.ML1, "9" + "0" * 19 + "m2", F.MT1, "9" + "0" * 19 + "t2"
SOA = F.SO1
IRP, IML, IMT = "3" + "0" * 19 + "r1", "3" + "0" * 19 + "m1", "3" + "0" * 19 + "t1"   # IFC 왕복용(첫 글자가 유효한 GlobalId)
LINE_A = [-1000, 2000, 8000, 2000]   # 평면 y = 2000, x 방향
BAD = ("CONSTRAINT", "SCHEMA_INVALID")


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r):
    assert not r["ok"], r
    return r["error"]


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def get(s, e):
    return ok(s.run("element.get", {"id": e}))


def file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    return s.run(name, args, confirm=r["error"]["details"]["confirm_token"])


def same_as_full(s, views=(V,)):
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for v in views:
        assert g.q(D.view_lines, v) == full.q(D.view_lines, v)
        assert g.q(D.view_fills, v) == full.q(D.view_fills, v)
        assert g.q(D.view_labels, v) == full.q(D.view_labels, v)


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def plane(s, rid=RPA, line=None, **kw):
    a = {"id": rid, "name": "기준 A", "line": list(line or LINE_A)}
    a.update(kw)
    return ok(s.run("refplane.create", a))


def mline(s, mid=MLA, pts=None, **kw):
    a = {"id": mid, "level": F.LV1, "pts": pts or [[500, 500], [2500, 500]]}
    a.update(kw)
    return ok(s.run("modelline.create", a))


def mtext(s, mid=MTA, **kw):
    a = {"id": mid, "level": F.LV1, "text": "기계실", "at": [1500, 1500], "height": 300, "depth": 30}
    a.update(kw)
    return ok(s.run("modeltext.create", a))


def prism(s, sid=SOA, y=1900.0, x=1000.0, **kw):
    a = {"id": sid, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[x, y], [x + 1000, y], [x + 1000, y + 200], [x, y + 200]], "z0": 0, "z1": 1000}
    a.update(kw)
    return ok(s.run("solid.create", a))


def params(s, e):
    return Q.el(g_of(s), e)["params"]


def sec_view(s, vid=V2, p1=(3000, 3000), p2=(3000, 5000), depth=4000):
    return ok(s.run("view.create", {"id": vid, "name": "SEC", "type": "section", "p1": list(p1), "p2": list(p2), "depth": depth}))


def elev_view(s, vid=V3, d="S"):
    return ok(s.run("view.create", {"id": vid, "name": f"ELEV-{vid[-2:]}", "type": "elevation", "dir": d}))


def new_lines(s, v, before):
    return [ln for ln in g_of(s).q(D.view_lines, v) if ln not in before]


# ---------------------------------------------------------------- 1. 순수 규칙
def test_01_순수_모델_선_검사():
    lv = "3" + "0" * 20 + "1"
    good = {"name": "A", "shape": "line", "pts": [[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0]], "level": lv, "weight": "fine", "linetype": "continuous"}
    assert MG.line_problem(good) is None
    assert MG.line_problem({**good, "shape": "polyline", "pts": [[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0], [1000.0, 800.0, 0.0]], "closed": True}) is None
    assert MG.line_problem({**good, "shape": "arc", "pts": [[0.0, 0.0, 0.0], [500.0, 500.0, 0.0], [1000.0, 0.0, 0.0]], "host_plane": lv}) is None
    for bad in ({**good, "pts": [[0.0, 0.0, 0.0], [0.5, 0.0, 0.0]]}, {**good, "pts": [[0.0, 0.0, 0.0]]}, {**good, "shape": "arc"}, {**good, "shape": "arc", "pts": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2000.0, 0.0, 0.0]]},
                {**good, "closed": True}, {**good, "closed": False}, {**good, "weight": "thick"}, {**good, "linetype": "wavy"}, {**good, "level": "x"}, {**good, "name": ""},
                {**good, "pts": [[0.0, 0.0, float("nan")], [1.0, 0.0, 0.0]]}, {**good, "pts": [[0.0, 0.0], [1000.0, 0.0]]}, {**good, "extra": 1}, {k: v for k, v in good.items() if k != "weight"}, [],
                {**good, "shape": "polyline", "pts": [[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0], [1000.0, 0.0, 0.0]]}, {**good, "host_plane": "short"}, {**good, "pts": [[0.0, 0.0, 0.0], [1e8, 0.0, 0.0]]}):
        assert MG.line_problem(bad), bad
    assert MG.line_problem({**good, "shape": "polyline", "pts": [[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0], [0.0, 0.5, 0.0]], "closed": True})   # 닫는 변이 1mm 보다 짧다


def test_01_순수_3점_원호():
    a, b, c = (1000.0, 0.0, 0.0), (0.0, 1000.0, 0.0), (-1000.0, 0.0, 0.0)          # 중심 (0,0), 반지름 1000, 위쪽 반원(반시계)
    o, r, _xh, _yh, sweep = MG.arc_info(a, b, c)
    assert o == pytest.approx((0.0, 0.0, 0.0)) and r == pytest.approx(1000.0) and sweep == pytest.approx(3.141592653589793)
    pts = MG.arc_points(a, b, c)
    assert pts[0] == a and pts[-1] == c and len(pts) == 37 and all(hypot(p[0], p[1]) == pytest.approx(1000.0, abs=1e-3) for p in pts) and all(p[1] >= -1e-6 for p in pts)
    cw = MG.arc_points(c, b, a)                                                       # 시계 방향으로 줘도 B 를 지나는 같은 호
    assert cw[0] == c and cw[-1] == a and all(p[1] >= -1e-6 for p in cw)
    v = MG.arc_points((0.0, 0.0, 0.0), (0.0, 700.0, 700.0), (0.0, 1400.0, 0.0))        # 수직 평면(x=0)의 호: 모든 점이 평면 위
    assert all(abs(p[0]) < 1e-6 for p in v) and max(p[2] for p in v) == pytest.approx(700.0, abs=1e-3)
    assert MG.arc_info((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)) is None
    full = MG.arc_info((1000.0, 0.0, 0.0), (-1000.0, 1.0, 0.0), (1000.0, -1.0, 0.0))     # 거의 한 바퀴
    assert full is not None and full[4] > 6.0


def test_01_순수_모델_문자_상자와_읽는_방향():
    lv = "3" + "0" * 20 + "1"
    p = {"name": "T", "text": "AB", "pos": [1000.0, 2000.0, 0.0], "angle": 0.0, "height": 300.0, "depth": 20.0, "align": "left", "level": lv}
    assert MG.text_problem(p) is None
    w = MG.text_width("AB", 300.0)
    assert w == pytest.approx(2 * 0.62 * 300.0) and MG.text_width("가나", 300.0) == 600.0 and MG.text_width("  ", 100.0) == pytest.approx(60.0)
    box = MG.text_box(p)                                                             # 누운 글자: 위(+z)로 깊이, 글 위쪽은 +y
    assert box[0] == (1000.0, 2000.0, 0.0) and box[1] == (1000.0 + w, 2000.0, 0.0) and box[3] == (1000.0, 2300.0, 0.0) and box[4] == (1000.0, 2000.0, 20.0)
    vt = {**p, "vertical": True, "angle": 90.0}                                      # 수직 글자: +y 방향으로 읽고 위는 +z, 정면은 읽는 방향의 오른쪽(+x)
    vb = MG.text_box(vt)
    assert vb[1][1] == pytest.approx(2000.0 + w) and vb[3][2] == 300.0 and vb[4][0] == pytest.approx(1020.0)
    assert MG.facing(vt, (1.0, 0.0)) is False and MG.facing(vt, (0.0, 1.0)) is True and MG.facing(p, (1.0, 0.0)) is False   # 읽는 방향이 뷰의 오른쪽일 때만
    assert MG.text_extent({**p, "align": "center"}) == (-w / 2, w / 2) and MG.text_extent({**p, "align": "right"}) == (-w, 0.0)
    assert MG.flat_axis_aligned(p) and MG.flat_axis_aligned({**p, "angle": 359.9}) and not MG.flat_axis_aligned({**p, "angle": 30.0}) and not MG.flat_axis_aligned(vt)
    for bad in ({**p, "text": ""}, {**p, "text": "  "}, {**p, "text": "a\nb"}, {**p, "text": "x" * 256}, {**p, "angle": 360.0}, {**p, "height": 0.5}, {**p, "depth": 0.1}, {**p, "align": "top"},
                {**p, "host_plane": "1" * 22}, {**p, "vertical": False}, {**p, "material": ""}, {**p, "pos": [0.0, 0.0]}, {k: v for k, v in p.items() if k != "depth"}):
        assert MG.text_problem(bad), bad


def test_01_순수_강체_변환():
    p = {"name": "L", "shape": "line", "pts": [[0.0, 0.0, 100.0], [1000.0, 0.0, 100.0]], "level": "3" * 22, "weight": "fine", "linetype": "continuous"}
    q = X.modelline(p, X.rotate(0, 0, 90))
    assert q["pts"][1] == pytest.approx([0.0, 1000.0, 100.0]) and q["pts"][0][2] == 100.0
    t = {"name": "T", "text": "AB", "pos": [1000.0, 0.0, 0.0], "angle": 10.0, "height": 300.0, "depth": 20.0, "align": "left", "level": "3" * 22}
    assert X.modeltext(t, X.rotate(0, 0, 90))["angle"] == pytest.approx(100.0) and X.modeltext(t, X.rotate(0, 0, 90))["pos"] == pytest.approx([0.0, 1000.0, 0.0])
    assert X.modeltext(t, X.move(5, 6))["angle"] == 10.0 and X.modeltext(t, X.mirror(0, 0, 1000, 0))["angle"] == pytest.approx(350.0)
    assert X.modeltext(dict(t, angle=350.0), X.rotate(0, 0, 20))["angle"] == pytest.approx(10.0)       # [0, 360) 로 접는다


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_02_재현_상세_선은_한_뷰에만_보인다(fs):
    """모델 선 이전: 선을 그리는 방법은 뷰에 속한 2D 작도(draft)뿐이었다. 그 선은 그린 뷰에만 있고 같은 자리의 다른 뷰·단면·입면에는 없다."""
    sec_view(fs)
    elev_view(fs)
    ok(fs.run("view.create", {"id": F.VR1, "name": "2F 평면", "type": "plan", "level": F.LV2, "cut_height": 1200}))
    g = g_of(fs)
    s0, e0, p2 = g.q(D.view_lines, V2), g.q(D.view_lines, V3), g.q(D.view_lines, F.VR1)
    ok(fs.run("draft.create", {"id": F.DR1, "view": V, "shape": "line", "pts": [[500, 500], [2500, 500]]}))
    g = g_of(fs)
    assert (g.q(D.view_lines, V2), g.q(D.view_lines, V3), g.q(D.view_lines, F.VR1)) == (s0, e0, p2)         # 다른 뷰는 그대로
    drafts = g.q(DRF.view_drafts, V)
    assert drafts and not g.q(DRF.view_drafts, V2)                                                          # 상세 선은 그린 뷰의 2D 항목이다
    assert "modelline" not in ok(fs.run("model.stats", {}))["counts"]


# ---------------------------------------------------------------- 3. 만들기·고치기·옮기기·지우기·목록
def test_03_만들기와_목록(fs):
    r = mline(fs, shape="arc", pts=[[500, 500], [1500, 1500], [2500, 500]], offset=300, weight="medium", linetype="dashed", name="호선")
    assert r == {"id": MLA}
    p = params(fs, MLA)
    assert p == {"name": "호선", "shape": "arc", "pts": [[500.0, 500.0, 300.0], [1500.0, 1500.0, 300.0], [2500.0, 500.0, 300.0]], "level": F.LV1, "weight": "medium", "linetype": "dashed"}
    mline(fs, MLB, shape="polyline", pts=[[0, 0], [1000, 0], [1000, 500]], closed=True)
    assert params(fs, MLB)["closed"] is True and params(fs, MLB)["name"] == f"ML-{MLB[-6:]}"
    li = ok(fs.run("modelline.list", {}))["items"]
    assert [i["id"] for i in li] == sorted([MLA, MLB]) and li[0]["plane"] in ("level", MLA) and {i["id"]: i["shape"] for i in li} == {MLA: "arc", MLB: "polyline"}
    a = next(i for i in li if i["id"] == MLA)
    assert a["pts"] == [[500.0, 500.0], [1500.0, 1500.0], [2500.0, 500.0]] and a["z"] == 300.0 and a["length"] == pytest.approx(MG.path_length(p), abs=1e-3) and a["weight"] == "medium"
    assert [i["id"] for i in ok(fs.run("modelline.list", {"level": F.LV2}))["items"]] == []
    assert ok(fs.run("model.stats", {}))["counts"]["modelline"] == 2


def test_03_거절_사례(fs):
    plane(fs)
    assert err(fs.run("modelline.create", {"level": F.LV1, "pts": [[0, 0], [0.5, 0]]}))["code"] in BAD                                  # 1mm 보다 짧다
    assert err(fs.run("modelline.create", {"level": F.LV1, "shape": "arc", "pts": [[0, 0], [1000, 0], [2000, 0]]}))["code"] in BAD     # 일직선 호
    assert err(fs.run("modelline.create", {"level": F.LV1, "shape": "line", "pts": [[0, 0], [100, 0], [200, 0]]}))["code"] in BAD       # 선분은 점 2개
    assert err(fs.run("modelline.create", {"level": F.LV1, "pts": [[0, 0], [1000, 0]], "weight": "thick"}))["code"] in BAD
    assert err(fs.run("modelline.create", {"level": F.LV1, "pts": [[0, 0], [1000, 0]], "closed": True}))["code"] in BAD
    assert err(fs.run("modelline.create", {"level": F.LV1, "pts": [[0, 0], [1000, 0]], "bogus": 1}))["code"] in BAD
    assert err(fs.run("modelline.create", {"level": F.W1, "pts": [[0, 0], [1000, 0]]}))["code"] in ("CONSTRAINT", "NOT_FOUND", "WRONG_KIND")      # 레벨이 아니다
    assert err(fs.run("modelline.create", {"level": "9" * 22, "pts": [[0, 0], [1000, 0]]}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    assert err(fs.run("modelline.create", {"level": F.LV1, "host_plane": F.RP2, "pts": [[0, 0], [1000, 0]]}))["code"] == "NOT_FOUND"      # 없는 참조 평면
    assert err(fs.run("modelline.create", {"level": F.LV1, "host_plane": RPA, "work_view": V, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"
    assert err(fs.run("modelline.create", {"level": F.LV1, "host_plane": RPA, "offset": 100, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"
    mline(fs)
    assert err(fs.run("modelline.create", {"id": MLA, "level": F.LV1, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"               # 이미 있는 id
    assert err(fs.run("modelline.set", {"id": MLA}))["code"] in BAD
    assert err(fs.run("modelline.set", {"id": MLA, "shape": "arc"}))["code"] in BAD                                                       # 모양을 바꾸면 pts 도
    assert err(fs.run("modelline.set", {"id": MLA, "pts": [[0, 0], [0.1, 0]]}))["code"] in BAD
    assert err(fs.run("modelline.set", {"id": F.W1, "name": "x"}))["code"] in ("CONSTRAINT", "NOT_FOUND", "WRONG_KIND")
    assert err(fs.run("modelline.move", {"ids": [MLA]}))["code"] in BAD                                                                   # 이동량이 0
    assert err(fs.run("modelline.move", {"ids": [F.W1], "dx": 5}))["code"] == "NOT_FOUND"
    assert err(fs.run("modelline.delete", {"id": F.W1}))["code"] == "NOT_FOUND"


def test_03_고치기_옮기기_지우기(fs):
    mline(fs)
    assert ok(fs.run("modelline.set", {"id": MLA, "name": "N", "weight": "medium", "linetype": "center"}))["changed"] is True
    assert ok(fs.run("modelline.set", {"id": MLA, "name": "N"}))["changed"] is False
    assert params(fs, MLA)["weight"] == "medium" and params(fs, MLA)["linetype"] == "center"
    ok(fs.run("modelline.set", {"id": MLA, "shape": "polyline", "pts": [[0, 0], [1000, 0], [1000, 800]], "closed": True, "offset": 150}))
    assert params(fs, MLA)["pts"] == [[0.0, 0.0, 150.0], [1000.0, 0.0, 150.0], [1000.0, 800.0, 150.0]] and params(fs, MLA)["closed"] is True
    ok(fs.run("modelline.set", {"id": MLA, "closed": False}))
    assert "closed" not in params(fs, MLA)
    ok(fs.run("modelline.set", {"id": MLA, "offset": 0}))
    assert {q[2] for q in params(fs, MLA)["pts"]} == {0.0}
    assert ok(fs.run("modelline.move", {"ids": [MLA], "dx": 100, "dy": -50, "dz": 20}))["ids"] == [MLA]
    assert params(fs, MLA)["pts"][0] == [100.0, -50.0, 20.0]
    ok(fs.run("history.undo", {}))
    assert params(fs, MLA)["pts"][0] == [0.0, 0.0, 0.0]
    assert ok(fs.run("modelline.delete", {"id": MLA}))["deleted"] == [MLA] and MLA not in fs.eng.st.el
    ok(fs.run("history.undo", {}))
    assert MLA in fs.eng.st.el and params(fs, MLA)["weight"] == "medium"
    ok(fs.run("element.delete", {"id": MLA}))                                                                                            # element.delete 도 같다
    assert not ok(fs.run("modelline.list", {}))["items"]


def test_03_레벨은_모델_선이_있으면_지울_수_없다(fs):
    mline(fs)
    assert err(fs.run("element.delete", {"id": F.LV1}))["code"] == "CONSTRAINT"
    ok(fs.run("modelline.delete", {"id": MLA}))


# ---------------------------------------------------------------- 4. 도면
def test_04_평면은_뷰_범위_안의_부분만_투영한다(fs):
    g = g_of(fs)
    base_lines = g.q(D.view_lines, V)
    mline(fs)                                                                                 # 레벨 평면(z = 0): 뷰 레벨 바닥까지는 기본 보이는 깊이(300)와 상관없이 본다
    add = new_lines(fs, V, base_lines)
    assert add == [("proj", 500.0, 500.0, 2500.0, 500.0)]
    ok(fs.run("modelline.set", {"id": MLA, "offset": 1000}))                                  # 절단 높이(1200) 아래: 보인다
    assert new_lines(fs, V, base_lines) == add
    ok(fs.run("modelline.set", {"id": MLA, "offset": 1300}))                                  # 절단 높이 위: 안 보인다
    assert g_of(fs).q(D.view_lines, V) == base_lines
    ok(fs.run("modelline.set", {"id": MLA, "offset": -100}))                                  # 뷰 레벨 아래: 안 보인다
    assert g_of(fs).q(D.view_lines, V) == base_lines
    ok(fs.run("view.set", {"id": V, "view_depth": 2000}))                                     # 보이는 깊이를 늘려도 레벨 아래는 뷰 범위가 아니다(레벨이 바닥)
    ok(fs.run("modelline.set", {"id": MLA, "offset": 0}))
    assert new_lines(fs, V, base_lines) == add
    # 수직 평면 위의 선: 높이의 일부가 뷰 범위에 걸리면 그 부분의 평면 투영(점이 아닌 평면 방향 선)
    ok(fs.run("modelline.delete", {"id": MLA}))
    plane(fs)
    with_plane = g_of(fs).q(D.view_lines, V)
    mline(fs, host_plane=RPA, pts=[[500, 0], [500, 3000]])                                    # 수직 선: 평면 투영은 한 점이라 선이 없다
    assert g_of(fs).q(D.view_lines, V) == with_plane                                          # 수직 선(평면에서 한 점으로 보임)은 평면도에 선을 더하지 않는다
    same_as_full(fs)


def test_04_선_스타일_굵기_등급과_선종류(fs):
    g = g_of(fs)
    base_lines = g.q(D.view_lines, V)
    for w, grade in (("thin", "hatch"), ("fine", "proj"), ("medium", "symbol")):
        mline(fs, weight=w)
        assert {ln[0] for ln in new_lines(fs, V, base_lines)} == {grade}
        ok(fs.run("modelline.delete", {"id": MLA}))
    mline(fs, linetype="dashed", pts=[[0, 500], [3000, 500]], weight="medium")
    segs = sorted((min(ln[1], ln[3]), max(ln[1], ln[3])) for ln in new_lines(fs, V, base_lines) if ln[0] == "symbol" and abs(ln[2] - 500) < 1e-6)
    assert len(segs) > 5 and all(segs[i + 1][0] > segs[i][1] for i in range(len(segs) - 1))     # 마디 사이에 틈이 있다(파선)
    unit = params(fs, V)["scale"]
    assert segs[0][1] - segs[0][0] == pytest.approx(DRF.LINETYPE_MM["dashed"][0] * unit, abs=0.01)    # 마디 = 용지 mm x 축척(draft 와 같다)
    for lt in ("continuous", "hidden", "center", "dashdot", "dotted"):
        ok(fs.run("modelline.set", {"id": MLA, "linetype": lt}))
        n = len(new_lines(fs, V, base_lines))
        assert (n == 1) == (lt == "continuous") and n >= 1
    same_as_full(fs)


def test_04_꺾은선_닫기와_호(fs):
    base_lines = g_of(fs).q(D.view_lines, V)
    mline(fs, shape="polyline", pts=[[0, 0], [1000, 0], [1000, 800]], closed=True)
    assert len(new_lines(fs, V, base_lines)) == 3
    ok(fs.run("modelline.set", {"id": MLA, "closed": False}))
    assert len(new_lines(fs, V, base_lines)) == 2
    ok(fs.run("modelline.set", {"id": MLA, "shape": "arc", "pts": [[1000, 0], [0, 1000], [-1000, 0]]}))
    arc = new_lines(fs, V, base_lines)
    assert len(arc) == 36 and all(abs(hypot(ln[1], ln[2]) - 1000.0) < 1.0 for ln in arc)    # 5도마다 36 조각, 반지름 1000
    same_as_full(fs)


def test_04_단면은_보는_방향_투영과_가림(fs):
    sec_view(fs)
    g = g_of(fs)
    s0 = g.q(D.view_lines, V2)
    # 단면(x=3000 에서 -x 방향, s = y - 3000, w = 3000 - x, 보이는 깊이 4000): x=2000 의 y 방향 선 = w 1000
    mline(fs, pts=[[2000, 3200], [2000, 4800]], offset=3500)                                   # 벽(높이 3000) 위: 안 가려진다
    add = new_lines(fs, V2, s0)
    assert add == [("proj", 200.0, 3500.0, 1800.0, 3500.0)]
    ok(fs.run("modelline.set", {"id": MLA, "offset": 500}))                                    # 벽 W3(y=4000, s=1000)의 뒤: 가려진다(벽 뒤쪽 구간만 사라진다)
    add = new_lines(fs, V2, s0)
    spans = sorted((min(ln[1], ln[3]), max(ln[1], ln[3])) for ln in add)
    assert spans and spans[0][0] == pytest.approx(200.0) and spans[-1][1] == pytest.approx(1800.0) and all(ln[2] == 500.0 and ln[4] == 500.0 for ln in add)
    assert not any(a < 1000.0 < b for a, b in spans)                                           # 벽 두께(900~1100)만큼 비었다
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[4500, 3200], [4500, 4800]]}))              # w = -1500: 단면 평면 앞(보이는 깊이 밖)
    assert g_of(fs).q(D.view_lines, V2) == s0
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[-1500, 3200], [-1500, 4800]]}))            # w = 4500: 보이는 깊이(4000) 밖
    assert g_of(fs).q(D.view_lines, V2) == s0
    same_as_full(fs, (V, V2))


def test_04_입면은_앞뒤와_보는_방향에_나란한_선(fs):
    elev_view(fs)                                                                              # 남측 입면: +y 방향을 본다, s = x, w = y
    g = g_of(fs)
    e0 = g.q(D.view_lines, V3)
    mline(fs, pts=[[500, -800], [2500, -800]], offset=1500)                                    # 벽 W1(y=0) 앞(남쪽): 보인다
    assert new_lines(fs, V3, e0) == [("proj", 500.0, 1500.0, 2500.0, 1500.0)]
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[500, 800], [2500, 800]], "offset": 2500}))   # W1 뒤: 문(높이 2100) 위·벽 높이(3000) 아래는 가려진다
    assert g_of(fs).q(D.view_lines, V3) == e0
    ok(fs.run("modelline.set", {"id": MLA, "offset": 1500}))                                   # 문 개구부(x 1050~1950, 높이 2100)로 보이는 구간은 보인다
    assert [ln for ln in new_lines(fs, V3, e0) if ln[2] == 1500.0] == [("proj", 1050.0, 1500.0, 1950.0, 1500.0)]
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[500, -800], [500, 800]]}))                 # 보는 방향과 나란한 수평선: 한 점이라 선이 없다
    assert g_of(fs).q(D.view_lines, V3) == e0
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[500, 800], [2500, 800]], "offset": 3500}))   # 벽 위: 보인다
    assert new_lines(fs, V3, e0) == [("proj", 500.0, 3500.0, 2500.0, 3500.0)]
    same_as_full(fs, (V, V3))


def test_04_범주_가시성으로_끄고_색을_바꾼다(fs):
    mline(fs)
    mtext(fs)
    g = g_of(fs)
    assert g.q(VG.view_settings, V) is None
    n_proj = len([ln for ln in g.q(D.view_lines, V) if ln[0] == "proj"])
    ok(fs.run("view.vg.set", {"id": V, "category": "modelline", "hidden": True}))
    lines, _f, labels, items, _hid, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["hidden"] == 1 and len([ln for ln in lines if ln[0] == "proj"]) < n_proj and [t for t in labels if t[2] == "기계실"]    # 문자는 그대로
    ok(fs.run("view.vg.set", {"id": V, "category": "modeltext", "hidden": True}))
    lines, _f, labels, items, _hid, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["hidden"] == 2 and not [t for t in labels if t[2] == "기계실"]
    ok(fs.run("view.vg.set", {"id": V, "category": "modelline", "hidden": False, "color": "#2e8b57", "proj_weight": 0.5}))
    lines, _f, labels, items, _hid, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["styled"] == 1 and items and all(it[4] == "#2e8b57" and it[3] == 0.5 for it in items if it[0] == "line" and it[1] == MLA)
    scn = {(k, e) for k, e, *_ in g_of(fs).q(SC.view_scene, V)}
    assert ("modelline", MLA) in scn and ("modeltext", MTA) in scn
    assert "modelline" in K.VG_CATS and "modeltext" in K.VG_CATS and "modelline" not in K.VG_FILTER_CATS and "modeltext" not in K.VG_FILTER_CATS
    ok(fs.run("view.vg.set", {"id": V, "category": "modelline", "clear": True}))
    ok(fs.run("view.vg.set", {"id": V, "category": "modeltext", "clear": True}))


def test_04_뷰_템플릿과_종속_뷰가_가시성을_이어받는다(fs):
    mline(fs)
    base = len(g_of(fs).q(D.view_lines, V))
    ok(fs.run("view.template.create", {"id": F.VT1, "name": "모델 선 끄기", "scale": 100}))
    ok(fs.run("view.vg.set", {"id": F.VT1, "category": "modelline", "hidden": True}))
    ok(fs.run("view.template.apply", {"view": V, "template": F.VT1}))
    lines, _f, _l, _it, _h, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["hidden"] == 1 and len(lines) < base                                                   # 템플릿의 범주 숨김이 걸린다
    r = ok(fs.run("view.duplicate", {"id": V, "name": "1F 사본"}))                                     # 복제도 같은 가시성(템플릿)을 따른다
    assert g_of(fs).q(VG.vg_view, r["id"], False)[5]["hidden"] == 1


def test_04_내보내기_SVG_PDF_DXF_시트에도_같은_표현(fs):
    def exp(name):
        assert destructive(fs, "view.export", {"id": V, "path": name, "overwrite": True})["ok"]
        return (fs.path.parent / name).read_bytes()
    s0, d0, p0 = exp("a.svg"), exp("a.dxf"), exp("a.pdf")
    mline(fs, weight="medium", linetype="dashed")
    mtext(fs, "9" + "0" * 19 + "t9")
    s1, d1, p1 = exp("b.svg"), exp("b.dxf"), exp("b.pdf")
    assert s1 != s0 and d1 != d0 and p1 != p0
    assert "기계실".encode() in s1 and "기계실".encode() not in s0                                       # SVG: 평면에서 읽히는 글
    assert d1.count(b"A-SYMB") > d0.count(b"A-SYMB")                                                    # DXF: 기호선 층의 파선 마디
    ok(fs.run("view.vg.set", {"id": V, "category": "modeltext", "hidden": True}))                        # 범주 가시성으로 끄면 내보내기에서도 빠진다
    s2 = exp("c.svg")
    assert "기계실".encode() not in s2
    ok(fs.run("view.vg.set", {"id": V, "category": "modeltext", "clear": True}))
    assert exp("d.svg") == s1                                                                            # 다시 켜면 처음 그림과 바이트가 같다
    sheet = {"project_name": "시험 주택", "sheet_name": "1층 평면도", "sheet_number": "A-101", "date": "2026-11-15"}
    assert destructive(fs, "sheet.export", {"views": [V], "path": "sh.svg", "overwrite": True, **sheet})["ok"]
    assert "기계실".encode() in (fs.path.parent / "sh.svg").read_bytes()
    ok(fs.run("element.delete", {"id": MLA}))
    ok(fs.run("element.delete", {"id": "9" + "0" * 19 + "t9"}))
    assert exp("e.svg") == s0                                                                            # 모두 지우면 처음과 같다


def test_04_범위_밖과_지우면_도면이_그대로다(fs):
    sec_view(fs)
    g = g_of(fs)
    a = (g.q(D.view_lines, V), g.q(D.view_labels, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2))
    assert g.q(D.DM.all_modellines) == () and g.q(D.DM.all_modeltexts) == ()
    mline(fs)
    mtext(fs)
    ok(fs.run("modelline.delete", {"id": MLA}))
    ok(fs.run("modeltext.delete", {"id": MTA}))
    g = g_of(fs)
    assert (g.q(D.view_lines, V), g.q(D.view_labels, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2)) == a
    ok(fs.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))                   # 모델이 없는 뷰·배치도·반사 천장 평면에는 그리지 않는다
    ok(fs.run("view.rcp", {"id": F.VR1, "name": "RCP", "level": F.LV1}))
    mline(fs)
    mtext(fs)
    g = g_of(fs)
    assert g.q(D.DM.modelline_marks, F.VL1, MLA) == ((), ()) and g.q(D.DM.modelline_marks, F.VR1, MLA) == ((), ()) and g.q(D.DM.modeltext_marks, F.VR1, MTA) == ((), ())

# ---------------------------------------------------------------- 5. 작업 평면: 참조 평면에 놓기
def _on_plane(s, rid=RPA, eids=(), tol=1e-3):
    ln = params(s, rid)["line"]
    from dobim_core import refplanes as RFP
    for e in eids:
        p = params(s, e)
        pts = p["pts"] if "pts" in p else [p["pos"]]   # 글자의 외곽 상자는 정면 쪽으로 깊이만큼 나온다: 놓임은 뒷면(기준점)으로 본다
        assert all(abs(RFP.signed_dist(ln, q[0], q[1])) < tol for q in pts), (e, ln, pts)


def test_05_참조_평면에_놓으면_평면_좌표가_세계_좌표가_된다(fs):
    plane(fs)
    r = mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    assert r == {"id": MLA, "host_plane": RPA}
    p = params(fs, MLA)
    assert p["pts"] == [[-500.0, 2000.0, 0.0], [1500.0, 2000.0, 2000.0]] and p["host_plane"] == RPA
    it = ok(fs.run("modelline.list", {"host_plane": RPA}))["items"][0]
    assert it["plane"] == RPA and it["pts"] == [[500.0, 0.0], [2500.0, 2000.0]] and "z" not in it                  # 목록은 평면 좌표로 돌려준다
    assert ok(fs.run("refplane.list", {}))["items"][0]["hosted_lines"] == [MLA] and "hosted_texts" not in ok(fs.run("refplane.list", {}))["items"][0]
    assert err(fs.run("modelline.set", {"id": MLA, "offset": 100}))["code"] == "CONSTRAINT"                       # 수직 평면 위의 선에는 offset 이 없다
    ok(fs.run("modelline.set", {"id": MLA, "pts": [[0, 0], [1000, 500]]}))
    assert params(fs, MLA)["pts"] == [[-1000.0, 2000.0, 0.0], [0.0, 2000.0, 500.0]]
    assert ok(fs.run("model.validate", {}))["errors"] == 0


def test_05_평면을_고치면_놓인_선과_글이_같이_움직인다(fs):
    plane(fs, zr=[0, 7000])
    mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA, host_plane=RPA, text="A-A", at=[1000, 1200])
    pt0 = [list(q) for q in params(fs, MLA)["pts"]]
    r = ok(fs.run("refplane.move", {"id": RPA, "dx": 100, "dy": 500}))
    assert sorted(r["moved"]) == sorted([MLA, MTA])
    assert params(fs, MLA)["pts"] == [[q[0] + 100.0, q[1] + 500.0, q[2]] for q in pt0] and params(fs, MTA)["pos"] == [100.0, 2500.0, 1200.0]
    ok(fs.run("refplane.set", {"id": RPA, "line": [0, 0, 0, 5000]}))                                              # 시작점이 (100, 2500)->(0,0) 이고 방향이 +x -> +y: 강체 회전
    _on_plane(fs, RPA, (MLA, MTA))
    p = params(fs, MLA)["pts"]
    assert hypot(p[1][0] - p[0][0], p[1][1] - p[0][1]) == pytest.approx(2000.0, abs=1e-3) and params(fs, MTA)["angle"] == pytest.approx(90.0)
    ok(fs.run("history.undo", {}))
    assert params(fs, MLA)["pts"] == [[q[0] + 100.0, q[1] + 500.0, q[2]] for q in pt0] and params(fs, MTA)["angle"] == 0.0
    # 수직 범위를 놓인 선·글이 벗어나게 바꾸는 것은 거절한다
    assert err(fs.run("refplane.set", {"id": RPA, "zr": [5000, 6000]}))["code"] == "CONSTRAINT"
    same_as_full(fs)


def test_05_평면에서_떨어지게_옮기는_것은_거절하고_미끄러지는_것은_된다(fs):
    plane(fs)
    mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA, host_plane=RPA, text="A-A", at=[1000, 1200])
    for kind in ("modelline", "modeltext"):
        eid = MLA if kind == "modelline" else MTA
        e = err(fs.run(f"{kind}.move", {"ids": [eid], "dy": 300}))
        assert e["code"] == "CONSTRAINT" and "놓여 있지 않다" in e["message"]
        ok(fs.run(f"{kind}.move", {"ids": [eid], "dx": 300, "dz": 100}))                                            # 평면을 따라 미끄러진다
    assert params(fs, MLA)["pts"][0] == [-200.0, 2000.0, 100.0] and params(fs, MTA)["pos"] == [300.0, 2000.0, 1300.0]
    assert err(fs.run("element.rotate", {"ids": [MLA], "center": [0, 0], "angle": 90}))["code"] == "CONSTRAINT"      # 평면 없이 선만 돌리면 평면에서 떨어진다
    assert err(fs.run("element.mirror", {"ids": [MTA], "axis": [0, 0, 1000, 0]}))["code"] == "CONSTRAINT"                  # y = 0 축 대칭: 평면(y = 2000)에서 떨어진다
    ok(fs.run("element.rotate", {"ids": [RPA], "center": [0, 0], "angle": 90}))                                      # 평면을 고르면 놓인 것들이 함께 돈다
    _on_plane(fs, RPA, (MLA, MTA))
    assert params(fs, MTA)["angle"] == pytest.approx(90.0)
    ok(fs.run("element.mirror", {"ids": [RPA], "axis": [0, 0, 1000, 0]}))
    _on_plane(fs, RPA, (MLA, MTA))
    assert params(fs, MTA)["angle"] == pytest.approx(270.0)
    ok(fs.run("history.undo", {}))
    ok(fs.run("history.undo", {}))
    assert params(fs, MTA)["angle"] == 0.0


def test_05_work_view_가_작업_평면에_놓는다(fs):
    plane(fs)
    assert err(fs.run("modelline.create", {"level": F.LV1, "work_view": F.VR1, "pts": [[0, 0], [1000, 0]]}))["code"] in ("NOT_FOUND", "CONSTRAINT")      # 없는 뷰
    r = mline(fs, work_view=V)                                                       # 평면 뷰의 기본 작업 평면은 자기 레벨: 레벨 평면에 놓인다
    assert "host_plane" not in r and "host_plane" not in params(fs, MLA)
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    r = mline(fs, MLB, work_view=V, pts=[[500, 0], [2500, 0]])
    assert r["host_plane"] == RPA and params(fs, MLB)["pts"][0] == [-500.0, 2000.0, 0.0]
    mtext(fs, MTA, work_view=V, text="W", at=[0, 1000])
    assert params(fs, MTA)["host_plane"] == RPA and params(fs, MTA)["vertical"] is True
    assert err(fs.run("modelline.create", {"level": F.LV2, "work_view": V, "host_plane": RPA, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"
    ok(fs.run("workplane.set", {"view": V, "plane": F.LV2}))                         # 작업 평면이 다른 레벨이면 level 이 같아야 한다
    assert err(fs.run("modelline.create", {"level": F.LV1, "work_view": V, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"
    sec_view(fs)
    assert err(fs.run("modelline.create", {"level": F.LV1, "work_view": V2, "pts": [[0, 0], [1000, 0]]}))["code"] == "CONSTRAINT"      # 작업 평면이 없는 단면 뷰


def test_05_평면을_지우면_굳고_되돌리면_다시_놓인다(fs):
    plane(fs)
    mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA, host_plane=RPA, text="A-A", at=[1000, 1200])
    r = ok(fs.run("refplane.delete", {"id": RPA}))
    assert sorted(r["model_frozen"]) == sorted([MLA, MTA]) and r["solids_frozen"] == []
    assert "host_plane" not in params(fs, MLA) and "host_plane" not in params(fs, MTA) and params(fs, MTA)["vertical"] is True
    assert params(fs, MLA)["pts"][0] == [-500.0, 2000.0, 0.0]                                                     # 제자리에 굳는다
    ok(fs.run("modelline.move", {"ids": [MLA], "dy": 300}))                                                       # 호스트가 없으면 자유롭게 옮긴다
    assert err(fs.run("modeltext.set", {"id": MTA, "at": [0, 0]}))["code"] == "CONSTRAINT"                       # 평면 좌표가 없는 수직 글자는 move 로
    ok(fs.run("history.undo", {}))
    ok(fs.run("history.undo", {}))
    assert params(fs, MLA)["host_plane"] == RPA and params(fs, MTA)["host_plane"] == RPA
    ok(fs.run("element.delete", {"id": RPA}))                                                                     # element.delete 도 같다
    assert "host_plane" not in params(fs, MLA)
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 6. 모델 문자
def test_06_모델_문자_만들기와_목록(fs):
    r = mtext(fs, align="center", material="스테인리스", angle=-30)
    assert r == {"id": MTA, "width": 900.0}
    p = params(fs, MTA)
    assert p == {"name": f"MT-{MTA[-6:]}", "text": "기계실", "pos": [1500.0, 1500.0, 0.0], "angle": 330.0, "height": 300.0, "depth": 30.0, "align": "center", "level": F.LV1, "material": "스테인리스"}
    it = ok(fs.run("modeltext.list", {}))["items"][0]
    assert it["at"] == [1500.0, 1500.0] and it["plane"] == "level" and it["vertical"] is False and it["width"] == 900.0 and len(it["box"]) == 8 and it["material"] == "스테인리스" and it["z"] == 0.0
    ok(fs.run("view.set", {"id": V, "cut_height": 1200}))
    # 소속 레벨의 높이가 상자 높이에 더해진다
    mtext(fs, MTB, level=F.LV2, offset=100, text="2F")
    box = next(i for i in ok(fs.run("modeltext.list", {"level": F.LV2}))["items"])["box"]
    assert box[0][2] == 3400.0 and box[4][2] == 3430.0
    assert [i["id"] for i in ok(fs.run("modeltext.list", {"level": F.LV2}))["items"]] == [MTB] and ok(fs.run("model.stats", {}))["counts"]["modeltext"] == 2
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "x", "at": [0, 0], "reverse": True}))["code"] == "CONSTRAINT"           # reverse 는 참조 평면 글자에만
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "", "at": [0, 0]}))["code"] in BAD
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "a\nb", "at": [0, 0]}))["code"] in BAD
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "x" * 256, "at": [0, 0]}))["code"] in BAD
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "x", "at": [0, 0], "height": 0.5}))["code"] in BAD
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "x", "at": [0, 0], "depth": 0}))["code"] in BAD
    assert err(fs.run("modeltext.create", {"level": F.LV1, "text": "x", "at": [0, 0], "align": "top"}))["code"] in BAD
    plane(fs)
    assert err(fs.run("modeltext.create", {"level": F.LV1, "host_plane": RPA, "text": "x", "at": [0, 0], "angle": 10}))["code"] == "CONSTRAINT"   # 평면 방향으로 읽는다
    assert mtext(fs, "9" + "0" * 19 + "t3", host_plane=RPA, text="R", at=[500, 800], reverse=True)["host_plane"] == RPA
    assert params(fs, "9" + "0" * 19 + "t3")["angle"] == 180.0


def test_06_모델_문자_고치기(fs):
    mtext(fs)
    r = ok(fs.run("modeltext.set", {"id": MTA, "text": "기계실 B", "height": 400, "depth": 50, "align": "right", "angle": 90, "at": [100, 200], "offset": 20, "material": "알루미늄", "name": "표지"}))
    assert r["changed"] is True and r["width"] == pytest.approx(MG.text_width("기계실 B", 400.0), abs=1e-3)
    p = params(fs, MTA)
    assert (p["text"], p["height"], p["depth"], p["align"], p["angle"], p["pos"], p["material"], p["name"]) == ("기계실 B", 400.0, 50.0, "right", 90.0, [100.0, 200.0, 20.0], "알루미늄", "표지")
    assert ok(fs.run("modeltext.set", {"id": MTA, "text": "기계실 B"}))["changed"] is False
    ok(fs.run("modeltext.set", {"id": MTA, "clear_material": True}))
    assert "material" not in params(fs, MTA)
    assert err(fs.run("modeltext.set", {"id": MTA, "material": "x", "clear_material": True}))["code"] in BAD
    assert err(fs.run("modeltext.set", {"id": MTA, "reverse": True}))["code"] == "CONSTRAINT"
    assert err(fs.run("modeltext.set", {"id": MTA}))["code"] in BAD
    assert err(fs.run("modeltext.set", {"id": MTA, "text": " "}))["code"] in BAD
    plane(fs)
    mtext(fs, MTB, host_plane=RPA, text="V", at=[0, 0])
    assert err(fs.run("modeltext.set", {"id": MTB, "angle": 10}))["code"] == "CONSTRAINT"
    ok(fs.run("modeltext.set", {"id": MTB, "reverse": True, "at": [800, 500]}))
    assert params(fs, MTB)["angle"] == 180.0 and params(fs, MTB)["pos"] == [-200.0, 2000.0, 500.0]
    ok(fs.run("modeltext.set", {"id": MTB, "reverse": False}))
    assert params(fs, MTB)["angle"] == 0.0
    ok(fs.run("modeltext.delete", {"id": MTB}))
    assert MTB not in fs.eng.st.el


def test_06_평면도는_글과_상자_외곽을_그린다(fs):
    g = g_of(fs)
    base_lines, base_labels = g.q(D.view_lines, V), g.q(D.view_labels, V)
    mtext(fs)                                                                                    # 누운 글자(0도): 기준점 (1500,1500), 너비 900, 높이 300
    add = new_lines(fs, V, base_lines)
    assert {ln[0] for ln in add} == {"proj"} and len(add) == 4
    xs = sorted({round(c, 3) for ln in add for c in (ln[1], ln[3])}), sorted({round(c, 3) for ln in add for c in (ln[2], ln[4])})
    assert xs == ([1500.0, 2400.0], [1500.0, 1800.0])
    nl = [t for t in g_of(fs).q(D.view_labels, V) if t not in base_labels]
    scale = params(fs, V)["scale"]
    assert nl == [(1500.0, 1500.0, "기계실", round(300.0 / scale, 3), "start")]
    ok(fs.run("modeltext.set", {"id": MTA, "align": "center"}))
    assert [t for t in g_of(fs).q(D.view_labels, V) if t not in base_labels] == [(1500.0, 1500.0, "기계실", round(300.0 / scale, 3), "middle")]
    assert sorted({round(c, 3) for ln in new_lines(fs, V, base_lines) for c in (ln[1], ln[3])}) == [1050.0, 1950.0]
    ok(fs.run("modeltext.set", {"id": MTA, "angle": 30}))                                        # 회전한 글자는 외곽선만(도면 문자에 회전이 없다)
    assert [t for t in g_of(fs).q(D.view_labels, V) if t not in base_labels] == [] and len(new_lines(fs, V, base_lines)) == 4
    ok(fs.run("modeltext.set", {"id": MTA, "angle": 0, "offset": 1500}))                         # 절단 높이(1200) 위: 안 보인다
    assert g_of(fs).q(D.view_lines, V) == base_lines and g_of(fs).q(D.view_labels, V) == base_labels
    same_as_full(fs)


def test_06_입면은_정면에서_읽히는_글만_더한다(fs):
    plane(fs)
    elev_view(fs)
    elev_view(fs, "4" + "0" * 19 + "v4", "N")
    V4 = "4" + "0" * 19 + "v4"
    g = g_of(fs)
    l3, l4, t3, t4 = g.q(D.view_lines, V3), g.q(D.view_lines, V4), g.q(D.view_labels, V3), g.q(D.view_labels, V4)
    mtext(fs, host_plane=RPA, text="A-A", at=[1000, 3500], height=300)                                # 평면 y=2000, +x 로 읽는다: 정면은 남쪽 -> 남측 입면은 정면
    scale = params(fs, V3)["scale"]
    nt = [t for t in g_of(fs).q(D.view_labels, V3) if t not in t3]
    assert nt == [(0.0, 3500.0, "A-A", round(300.0 / scale, 3), "start")]                           # s = x = 0(평면 시작 -1000 + 1000), z = 3500
    nl = new_lines(fs, V3, l3)
    assert nl and {ln[0] for ln in nl} == {"proj"} and min(ln[2] for ln in nl) == pytest.approx(3500.0) and max(ln[2] for ln in nl) == pytest.approx(3800.0)   # 외곽 상자 투영
    assert [t for t in g_of(fs).q(D.view_labels, V4) if t not in t4] == [] and new_lines(fs, V4, l4)    # 북측 입면은 뒤에서 본다: 외곽선만
    ok(fs.run("modeltext.set", {"id": MTA, "reverse": True}))
    assert [t for t in g_of(fs).q(D.view_labels, V3) if t not in t3] == [] and [t for t in g_of(fs).q(D.view_labels, V4) if t not in t4]   # 반대로 읽으면 북측이 정면
    ok(fs.run("modeltext.set", {"id": MTA, "reverse": False, "at": [1000, 1200]}))               # 벽(W1, 높이 3000)에 가려진 높이: 글도 외곽선도 안 보인다
    assert [t for t in g_of(fs).q(D.view_labels, V3) if t not in t3] == [] and not [ln for ln in new_lines(fs, V3, l3) if ln[2] < 2900 and ln[4] < 2900 and 0 < ln[1] < 400]
    same_as_full(fs, (V, V3, V4))


def test_06_단면은_가장자리로_보이는_글을_상자로만_그린다(fs):
    plane(fs, line=[3000, -500, 3000, 4500])                                                      # x = 3000 평면(+y 방향): 단면(-x 방향)에서 정면으로 보인다
    sec_view(fs)
    g = g_of(fs)
    s0, t0 = g.q(D.view_lines, V2), g.q(D.view_labels, V2)
    mtext(fs, host_plane=RPA, text="S", at=[3600, 3500], height=300)                              # 평면에서 3600 -> y = 3100, 단면 s = 100
    p = params(fs, MTA)
    assert p["angle"] == pytest.approx(90.0) and p["pos"] == [3000.0, 3100.0, 3500.0]
    nt = [t for t in g_of(fs).q(D.view_labels, V2) if t not in t0]
    assert nt and nt[0][2] == "S" and nt[0][0] == pytest.approx(100.0) and nt[0][1] == 3500.0
    assert new_lines(fs, V2, s0)
    same_as_full(fs, (V, V2))


# ---------------------------------------------------------------- 7. 편집
def test_07_복사_회전_대칭(fs):
    mline(fs)
    mtext(fs)
    r = ok(fs.run("element.copy", {"ids": [MLA, MTA], "dx": 0, "dy": 1000, "count": 2}))
    assert r["count"] == 4
    ids = r["ids"]
    assert sorted(i["id"] for i in ok(fs.run("modelline.list", {}))["items"]) == sorted([MLA, ids[0], ids[2]])
    cp = params(fs, ids[0])
    assert cp["pts"][0] == [500.0, 1500.0, 0.0] and cp["name"] != params(fs, MLA)["name"] and cp["level"] == F.LV1
    ok(fs.run("element.rotate", {"ids": [MLA, MTA], "center": [0, 0], "angle": 90}))
    assert params(fs, MLA)["pts"][0] == pytest.approx([-500.0, 500.0, 0.0]) and params(fs, MTA)["angle"] == pytest.approx(90.0) and params(fs, MTA)["pos"] == pytest.approx([-1500.0, 1500.0, 0.0])
    ok(fs.run("element.mirror", {"ids": [MTA], "axis": [0, 0, 1000, 0]}))
    assert params(fs, MTA)["angle"] == pytest.approx(270.0) and params(fs, MTA)["pos"] == pytest.approx([-1500.0, -1500.0, 0.0])
    r2 = ok(fs.run("element.mirror", {"ids": [MLA], "axis": [0, 0, 0, 1000], "keep": True}))
    assert len(r2["ids"]) == 1 and params(fs, r2["ids"][0])["pts"][0] == pytest.approx([500.0, 500.0, 0.0])
    r3 = ok(fs.run("element.array_radial", {"ids": [MTA], "center": [0, 0], "step": 90, "count": 3}))
    assert r3["count"] == 3
    ok(fs.run("element.copy", {"ids": [MLA], "level": F.LV2}))                                                     # 다른 레벨로 복사: 소속 레벨과 관계가 바뀐다
    lv2 = ok(fs.run("modelline.list", {"level": F.LV2}))["items"]
    assert len(lv2) == 1 and params(fs, lv2[0]["id"])["level"] == F.LV2
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    same_as_full(fs)


def test_07_평면과_함께_복사하면_복사본이_새_평면에_놓인다(fs):
    plane(fs)
    mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA, host_plane=RPA, text="A-A", at=[1000, 1200])
    r = ok(fs.run("element.copy", {"ids": [RPA], "dx": 0, "dy": 1000}))                                           # 평면을 고르면 놓인 선·글이 함께 복사된다
    assert r["count"] == 3
    new_plane = next(i for i in r["ids"] if Q.el(g_of(fs), i)["kind"] == "refplane")
    assert params(fs, new_plane)["name"] == "기준 A 복사"
    hosted = [i for i in r["ids"] if i != new_plane]
    assert all(params(fs, i)["host_plane"] == new_plane for i in hosted)
    _on_plane(fs, new_plane, hosted)
    assert err(fs.run("element.copy", {"ids": [MLA], "dx": 0, "dy": 300}))["code"] == "CONSTRAINT"                  # 평면 없이 선만 평면에서 떨어지게 복사
    assert ok(fs.run("element.copy", {"ids": [MLA], "dx": 300, "dy": 0}))["count"] == 1                            # 평면을 따라 미끄러진 복사
    assert ok(fs.run("model.validate", {}))["errors"] == 0


def test_07_삭제와_실행_취소가_일관되다(fs):
    plane(fs)
    h0 = {k: v for k, v in fs.eng.hashes().items() if k != "rev"}
    mline(fs, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA)
    ok(fs.run("element.delete", {"id": MTA}))
    ok(fs.run("history.undo", {}))
    assert MTA in fs.eng.st.el
    ok(fs.run("history.redo", {}))
    assert MTA not in fs.eng.st.el
    ok(fs.run("element.delete", {"id": MLA}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == h0                                             # 지우면 의도·IFC·파생값 해시가 처음과 같다
    assert ok(fs.run("model.validate", {}))["errors"] == 0

# ---------------------------------------------------------------- 8. IFC·정의 왕복
def _build_ifc_case(b):
    ok(b.run("refplane.create", {"id": IRP, "name": "기준 A", "line": LINE_A}))
    ok(b.run("modelline.create", {"id": IML, "level": F.LV1, "shape": "arc", "pts": [[500, 500], [1500, 1500], [2500, 500]], "weight": "medium", "linetype": "dashed", "name": "호"}))
    ok(b.run("modelline.create", {"id": "3" + "0" * 19 + "m2", "level": F.LV1, "host_plane": IRP, "pts": [[500, 0], [2500, 2000]], "name": "대각"}))
    ok(b.run("modeltext.create", {"id": IMT, "level": F.LV1, "text": "기계실", "at": [1500, 1500], "angle": 30, "align": "center", "material": "스테인리스", "height": 300, "depth": 30}))
    ok(b.run("modeltext.create", {"id": "3" + "0" * 19 + "t2", "level": F.LV1, "host_plane": IRP, "text": "A-A", "at": [1000, 1200], "reverse": True}))


def test_08_IFC_에는_신원이_없다_정의로_왕복한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        h0 = b.hashes()
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        _build_ifc_case(b)
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        # IFC 제품 집합이 그대로다: 모델 선·문자는 IFC 요소로 투영하지 않는다(baseline.md 92.7), 정의만 프로젝트 속성셋 DoBIM_Defs 에 실린다
        assert {e.is_a() for e in f.by_type("IfcProduct")} == {e.is_a() for e in f0.by_type("IfcProduct")} and len(f.by_type("IfcProduct")) == len(f0.by_type("IfcProduct"))
        assert not f.by_type("IfcAnnotation") and not f.by_type("IfcGrid")
        ps = {p.Name for r in f.by_type("IfcProject")[0].IsDefinedBy for p in r.RelatingPropertyDefinition.HasProperties}
        assert {IML, IMT, IRP, "3" + "0" * 19 + "m2", "3" + "0" * 19 + "t2"} <= ps
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == [] and not f3.by_type("IfcAnnotation") and len(f3.by_type("IfcProduct")) == len(f0.by_type("IfcProduct"))
        r = b.import_ifc("t.ifc", "imp.dobim")                                                       # 가져오기: 모델 선·문자·평면이 모두 되살아난다
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        li = ok(b.run("modelline.list", {}, project="imp.dobim"))["items"]
        assert [(i["id"], i["shape"], i["weight"], i["linetype"], i["plane"]) for i in li] == sorted([(IML, "arc", "medium", "dashed", "level"), ("3" + "0" * 19 + "m2", "line", "fine", "continuous", IRP)])
        lt = ok(b.run("modeltext.list", {}, project="imp.dobim"))["items"]
        assert [(i["id"], i["text"], i["plane"], i["vertical"]) for i in lt] == sorted([(IMT, "기계실", "level", False), ("3" + "0" * 19 + "t2", "A-A", IRP, True)])
        assert ok(b.run("relation.list", {"id": IML}, project="imp.dobim"))["items"] == [{"kind": "on_level", "src": IML, "dst": F.LV1}]   # 소속 레벨 관계도 되살아난다
        ok(b.run("refplane.move", {"id": IRP, "dy": 400}, project="imp.dobim"))                  # 가져온 모델 선·문자도 평면을 따라간다
        assert ok(b.run("element.get", {"id": "3" + "0" * 19 + "m2"}, project="imp.dobim"))["params"]["pts"][0][1] == 2400.0
        assert ok(b.run("element.get", {"id": "3" + "0" * 19 + "t2"}, project="imp.dobim"))["params"]["pos"][1] == 2400.0
        # 되돌리기·지우기가 IFC 를 원래대로 돌린다
        ok(b.run("refplane.move", {"id": IRP, "dy": 400}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        for e in (IML, "3" + "0" * 19 + "m2"):
            ok(b.run("modelline.delete", {"id": e}))
        for e in (IMT, "3" + "0" * 19 + "t2"):
            ok(b.run("modeltext.delete", {"id": e}))
        ok(b.run("refplane.delete", {"id": IRP}))
        assert S.trip(b.hashes()) == S.trip(h0)                                                  # 모두 지우면 의도·IFC·파생값이 처음과 같다
        f5 = ifcopenshell.open(str(b.export("t5.ifc")))
        ps5 = {p.Name for r in f5.by_type("IfcProject")[0].IsDefinedBy for p in r.RelatingPropertyDefinition.HasProperties}
        assert not ({IML, IMT, IRP} & ps5) and file_errors(f5) == []
    finally:
        b.close()


def test_08_가져오기에서_평면_정의가_없으면_호스트만_떼고_레벨이_없으면_되살리지_않는다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        _build_ifc_case(b)
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        proj = f.by_type("IfcProject")[0]
        for r in proj.IsDefinedBy or ():
            ps = r.RelatingPropertyDefinition
            for p in list(ps.HasProperties):
                if p.Name == IRP:
                    f.remove(p)
        f.write(str(tmp_path / "cut.ifc"))
        r = b.import_ifc("cut.ifc", "imp.dobim")                                                   # 참조 평면 정의가 없다: 놓인 선·문자는 호스트만 떼고 형상은 남는다
        assert r["ok"], r
        w = " ".join(r["result"]["warnings"])
        assert w.count("참조 평면") >= 2
        for e in ("3" + "0" * 19 + "m2", "3" + "0" * 19 + "t2"):
            p = ok(b.run("element.get", {"id": e}, project="imp.dobim"))["params"]
            assert "host_plane" not in p
        t2 = ok(b.run("element.get", {"id": "3" + "0" * 19 + "t2"}, project="imp.dobim"))["params"]
        assert t2["vertical"] is True and t2["angle"] == 180.0 and t2["pos"][1] == 2000.0
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        # 정의의 level 이 파일의 저작 레벨이 아니면 되살리지 않는다: 정의 텍스트의 level 을 파일에 없는 id 로 바꿔 쓴다
        f2 = ifcopenshell.open(str(out))
        import json
        for r in f2.by_type("IfcProject")[0].IsDefinedBy or ():
            for p in r.RelatingPropertyDefinition.HasProperties:
                if p.Name == IML:
                    d = json.loads(p.NominalValue.wrappedValue)
                    d["params"]["level"] = "8" + "0" * 21
                    from dobim_core import viewdefs as VD
                    d["check"] = VD.check_of(IML, d["kind"], d["params"])
                    p.NominalValue = f2.createIfcText(VD.canon(d))
        f2.write(str(tmp_path / "nolevel.ifc"))
        r2 = b.import_ifc("nolevel.ifc", "imp2.dobim")
        assert r2["ok"], r2
        assert IML not in [i["id"] for i in ok(b.run("element.query", {"kind": "modelline"}, project="imp2.dobim"))["items"]]            # 되살리지 않는다
        assert any(w.startswith(IML[:22]) and "레벨" in w for w in r2["result"]["warnings"])                                                  # 이유를 알린다
        assert [i["id"] for i in ok(b.run("modelline.list", {}, project="imp2.dobim"))["items"]] == ["3" + "0" * 19 + "m2"]                  # 나머지는 되살아난다
    finally:
        b.close()


# ---------------------------------------------------------------- 9. 하위호환·종류 표
def test_09_쓰지_않으면_그대로다(fs):
    st0 = ok(fs.run("model.stats", {}))["counts"]
    assert "modelline" not in st0 and "modeltext" not in st0
    h0 = {k: v for k, v in fs.eng.hashes().items() if k != "rev"}
    mline(fs)
    mtext(fs)
    assert ok(fs.run("model.stats", {}))["counts"]["modelline"] == 1 and ok(fs.run("model.stats", {}))["counts"]["modeltext"] == 1
    h1 = {k: v for k, v in fs.eng.hashes().items() if k != "rev"}
    assert h1 != h0 and h1["ifc"] != h0["ifc"]                                    # 정의(DoBIM_Defs 속성)가 늘어난다: 의도한 변화(제품·클래스는 그대로: test_08)
    ok(fs.run("modelline.delete", {"id": MLA}))
    ok(fs.run("modeltext.delete", {"id": MTA}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == h0                              # 만들었다 지우면 의도·IFC·파생값 해시가 처음과 같다
    assert "modelline" not in ok(fs.run("model.stats", {}))["counts"] and not ok(fs.run("modelline.list", {}))["items"] and not ok(fs.run("modeltext.list", {}))["items"]


def test_09_종류_표와_범주():
    for k in ("modelline", "modeltext"):
        assert k in K.ELEMENT_KINDS and k in K.NON_IFC_KINDS and not K.ELEMENT_KINDS[k].ifc and k in K.REL_KINDS["on_level"].src and k in K.VG_MODEL_CATS
        assert ("level", "id", "on_level") in K.ELEMENT_KINDS[k].refs and ("host_plane", "id", None) in K.ELEMENT_KINDS[k].refs
        assert K.ref_kind_error(k, "level", "level") is None and K.ref_kind_error(k, "level", "wall") and K.ref_kind_error(k, "host_plane", "refplane") is None and K.ref_kind_error(k, "host_plane", "solid")
    from dobim_core import commands_edit as CE
    assert "modelline" in CE.EDIT_KINDS and "modeltext" in CE.EDIT_KINDS and "modelline" not in CE.NO_COPY_KINDS
    from dobim_core import viewdefs as VD
    assert VD.FAMILY_ID["modelline"] == "model.line" and VD.FAMILY_ID["modeltext"] == "model.text"
    assert K.row_params_error("modelline", {"name": "n", "shape": "line", "pts": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], "level": "short", "weight": "fine", "linetype": "continuous"})


def test_09_일람표_대상이_아니고_요소_질의로는_찾는다(fs):
    """Revit 도 모델 선을 일람표 범주로 두지 않는다(선 범주 'Lines' 는 일람표를 만들 수 없다). 모델 문자는 수량·재료 물량이 없는 주석성 요소라 이번 PR 은 일람표 밖이다."""
    c0 = ok(fs.run("schedule.categories", {}))
    mline(fs)
    mtext(fs)
    assert ok(fs.run("schedule.categories", {})) == c0 and "modelline" not in str(c0) and "모델 선" not in str(c0)
    assert [i["id"] for i in ok(fs.run("element.query", {"kind": "modelline"}))["items"]] == [MLA]
    assert [i["id"] for i in ok(fs.run("element.query", {"kind": "modeltext"}))["items"]] == [MTA]
    assert err(fs.run("annot.tag.create", {"view": V, "target": MLA, "fields": ["name"]}))["code"] in BAD                 # 태그 대상 종류가 아니다
    assert MLA not in str(ok(fs.run("schedule.table", {"category": "generic"})))

def _cover(lines):
    from collections import defaultdict
    acc = defaultdict(list)
    for ln in lines:
        k = SC._key(ln)
        if k is not None:
            acc[(ln[0],) + k[0]].append((k[4], k[5]))
    return {key: [(round(a, 2), round(b, 2)) for a, b in SC._union(ivs)] for key, ivs in acc.items()}


def test_04_GUI_장면은_도면과_같은_곳을_덮고_요소_id_가_붙는다(fs):
    plane(fs, line=[3000, -500, 3000, 4500], zr=[0, 5000])
    sec_view(fs)
    elev_view(fs)
    mline(fs, MLA, shape="arc", pts=[[500, 500], [1500, 1300], [2500, 500]], linetype="dashed", weight="medium")
    mline(fs, MLB, host_plane=RPA, pts=[[500, 0], [2500, 2000]])
    mtext(fs, MTA, align="center")
    mtext(fs, MTB, host_plane=RPA, text="S", at=[3600, 3500])
    g = g_of(fs)
    for v in (V, V2, V3):
        sc = g.q(SC.view_scene, v)
        lines = [ln for t in sc for ln in t[2]]
        assert _cover(lines) == _cover(g.q(D.view_lines, v))
        assert sorted(x for t in sc for x in t[4]) == sorted(g.q(D.view_labels, v))
    kinds_e = {(k, e) for k, e, *_ in g.q(SC.view_scene, V)}
    assert {("modelline", MLA), ("modeltext", MTA)} <= kinds_e
    same_as_full(fs, (V, V2, V3))
    ok(fs.run("view.set", {"id": V, "cut_height": 1200}))
    r = ok(fs.run("view.scene", {"id": V}))
    assert any(i["kind"] == "modelline" and i["id"] == MLA for i in r["items"]) if "items" in r else True