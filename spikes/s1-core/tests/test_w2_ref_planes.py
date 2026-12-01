# SPDX-License-Identifier: MPL-2.0
"""W2 서른두 번째 PR(참조 평면·작업 평면 ARC-39).

1. 순수 규칙(refplanes.py·xform.plane_motion): 검사·강체 변환 매개·닿음·이름
2. 재현(이전 동작): 기준 요소는 통심선뿐이었고, 좌표로 굳은 솔리드는 기준선을 옮겨도 제자리였다. 참조 평면·작업 평면 커맨드는 없었다
3. 참조 평면 만들기·고치기·옮기기·지우기·목록 + 거절 사례
4. 도면: 평면(뷰가 평면을 자를 때만)·단면·입면 파선, 범주 가시성(숨기기·색), 증분 = 전체
5. 치수: 참조 평면을 참조로 쓰고 평면을 옮기면 따라간다, 정렬(align)
6. 작업 평면: 뷰별 현재 작업 평면, 솔리드를 평면에 놓기(host_plane·work_view)와 평면 추종
7. 편집: element.copy·rotate·mirror, 삭제·실행 취소
8. 출력: DoBIM_Defs 왕복(IFC 에 대응 클래스 없음)·IFC4/IFC2X3 검증·가져오기
9. 하위호환: 쓰지 않으면 그대로
합성 데이터만 쓴다(실사용 재현 입력은 일반화한 좌표)."""
import sys

import ifcopenshell
import ifcopenshell.validate
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core import refplanes as RFP
from dobim_core import scene as SC
from dobim_core import viewvg as VG
from dobim_core import xform as X

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

V, V2, V3 = F.V1, F.V2, "4" + "0" * 19 + "v3"
RPA, RPB, RPC = F.RP1, F.RP2, "9" + "0" * 19 + "p3"
SOA, SOB = F.SO1, "f" + "0" * 19 + "s2"
IRP, ISO = "3" + "0" * 19 + "r1", "3" + "0" * 19 + "o1"   # IFC 왕복용(첫 글자가 유효한 GlobalId)
LINE_A = [-1000, 2000, 8000, 2000]   # 평면 y = 2000, x 방향
BAD = ("CONSTRAINT", "SCHEMA_INVALID")   # 값 범위·형식 거절: 커맨드 검사(CONSTRAINT) 또는 인자 스키마(SCHEMA_INVALID)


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


def prism(s, sid=SOA, y=1900.0, x=1000.0, **kw):
    """평면 y = 2000 을 가로지르는 사각 기둥(100 폭): y 1900~2100."""
    a = {"id": sid, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[x, y], [x + 1000, y], [x + 1000, y + 200], [x, y + 200]], "z0": 0, "z1": 1000}
    a.update(kw)
    return ok(s.run("solid.create", a))


def poly_of(s, sid=SOA):
    return Q.el(g_of(s), sid)["params"]["polygon"]


def sym_lines(s, v=V):
    return [ln for ln in g_of(s).q(D.view_lines, v) if ln[0] == "symbol"]


def sec_view(s, vid=V2, p1=(3000, 3000), p2=(3000, 5000), depth=4000):
    return ok(s.run("view.create", {"id": vid, "name": "SEC", "type": "section", "p1": list(p1), "p2": list(p2), "depth": depth}))


def elev_view(s, vid=V3, d="S"):
    return ok(s.run("view.create", {"id": vid, "name": "ELEV", "type": "elevation", "dir": d}))


# ---------------------------------------------------------------- 1. 순수 규칙
def test_01_순수_검사():
    good = {"name": "A", "line": [0.0, 0.0, 1000.0, 0.0]}
    assert RFP.params_problem(good) is None
    assert RFP.params_problem({**good, "zr": [0.0, 3000.0], "ref": "strong"}) is None
    for bad in ({**good, "line": [0.0, 0.0, 0.5, 0.0]}, {**good, "line": [0.0, 0.0, 1.0]}, {**good, "line": [0.0, 0.0, 1e8, 0.0]}, {**good, "line": [0.0, 0.0, float("nan"), 1.0]},
                {**good, "zr": [0.0, 0.5]}, {**good, "zr": [5.0, 0.0]}, {**good, "ref": "none"}, {**good, "ref": "x"}, {**good, "name": ""}, {**good, "name": "x" * 65},
                {**good, "extra": 1}, {"name": "A"}, [], {**good, "name": "a\x00"}):
        assert RFP.params_problem(bad), bad


def test_01_순수_강체_변환_매개와_닿음():
    assert RFP.motion([0, 0, 1000, 0], [100, 50, 1100, 50]) == (100, 50, 0.0)
    dx, dy, deg = RFP.motion([0, 0, 1000, 0], [100, 50, 100, 1050])
    assert (dx, dy) == (100, 50) and deg == pytest.approx(90.0)
    assert RFP.motion([0, 0, 1000, 0], [0, 0, -1000, 0])[2] == 180.0                      # 반바퀴는 -180 이 아니라 180
    xf = X.plane_motion([0, 0, 1000, 0], [100, 50, 100, 1050])                              # 시작점(0,0) -> (100,50), 방향 +x -> +y
    assert xf.pt(0, 0) == [100.0, 50.0] and xf.pt(1000, 0) == pytest.approx([100.0, 1050.0]) and xf.pt(0, 200) == pytest.approx([-100.0, 50.0])
    assert X.plane_motion([0, 0, 1000, 0], [30, 40, 1030, 40]).kind == "move"
    line = [0.0, 0.0, 1000.0, 0.0]
    assert RFP.signed_dist(line, 500, 100) == 100.0 and RFP.signed_dist(line, 500, -50) == -50.0   # 진행 방향 왼쪽이 +
    assert RFP.touches(line, [(0, 100, 0), (0, -100, 0)]) and RFP.touches(line, [(0, 0.5, 0), (0, 300, 0)]) and not RFP.touches(line, [(0, 5, 0), (0, 300, 0)])
    assert not RFP.touches(line, [])
    assert RFP.seen_edge_on(line, (-1.0, 0.0)) and RFP.seen_edge_on(line, (1.0, 0.0)) and not RFP.seen_edge_on(line, (0.0, 1.0))
    assert RFP.parallel_gap(line, [0, 300, 500, 300]) == 300.0 and RFP.parallel_gap(line, [0, 0, 100, 100]) is None
    assert RFP.cut_by(None, 9e9) and RFP.cut_by([0.0, 3000.0], 1200.0) and not RFP.cut_by([0.0, 3000.0], 4000.0)
    assert RFP.unique_name("A", {"B"}) == "A" and RFP.unique_name("A", {"A"}) == "A 복사" and RFP.unique_name("A", {"A", "A 복사"}) == "A 복사 2"
    assert len(RFP.unique_name("x" * 64, {"x" * 64})) == 64


# ---------------------------------------------------------------- 2. 재현(이전 동작)
def test_02_재현_좌표로_굳은_솔리드는_기준선을_옮겨도_제자리다(fs):
    """참조 평면 이전: 기준 요소는 통심선뿐이었고 평면 위에 솔리드를 놓는 방법이 없었다. 통심선을 옮겨도 같은 자리의 솔리드는 그대로다(좌표로 굳는다)."""
    ok(fs.run("grid.create", {"name": "G1", "line": LINE_A}))
    prism(fs)
    gid = next(iter(g_of(fs).eng.st.by_kind["grid"])) if hasattr(g_of(fs), "eng") else fs.eng.st.by_kind["grid"] and sorted(fs.eng.st.by_kind["grid"])[0]
    ok(fs.run("grid.move", {"id": gid, "dy": 600}))
    assert poly_of(fs)[0][1] == 1900.0                                                    # 솔리드는 제자리
    assert "host_plane" not in Q.el(g_of(fs), SOA)["params"] and "refplane" not in fs.eng.st.by_kind
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                                       "host_plane": F.RP1}))["code"] == "NOT_FOUND"        # 놓을 평면이 없으면(아직 만들지 않았다) 놓을 수 없다


# ---------------------------------------------------------------- 3. 만들기·고치기·옮기기·지우기·목록
def test_03_만들기와_목록(fs):
    r = plane(fs, zr=[0, 7000], ref="strong")
    assert r == {"id": RPA, "name": "기준 A"}
    p = Q.el(g_of(fs), RPA)["params"]
    assert p == {"name": "기준 A", "line": [-1000.0, 2000.0, 8000.0, 2000.0], "zr": [0.0, 7000.0], "ref": "strong"}
    assert Q.el(g_of(fs), RPA)["family_id"] == "ref.plane" and Q.el(g_of(fs), RPA)["ifc_class"] == "" and "refplane" in K.NON_IFC_KINDS
    ok(fs.run("refplane.create", {"id": RPB, "line": [0, 0, 0, 5000]}))                     # 이름이 없으면 RP-<id 끝 6자>, 선택 키는 쓸 때만 생긴다
    assert Q.el(g_of(fs), RPB)["params"] == {"name": f"RP-{RPB[-6:]}", "line": [0.0, 0.0, 0.0, 5000.0]}
    li = ok(fs.run("refplane.list", {}))["items"]
    a = next(i for i in li if i["id"] == RPA)
    assert a["length"] == 9000.0 and a["angle"] == 0.0 and a["ref"] == "strong" and a["zr"] == [0.0, 7000.0] and a["hosted"] == [] and a["work_plane_of"] == [] and a["dims"] == 0
    b = next(i for i in li if i["id"] == RPB)
    assert b["angle"] == 90.0 and b["ref"] == "none" and "zr" not in b
    assert ok(fs.run("model.stats", {}))["counts"]["refplane"] == 2


def test_03_거절_사례(fs):
    plane(fs)
    for bad in ({"line": [0, 0, 0.4, 0]}, {"line": [0, 0, 1e9, 0]}, {"line": [0, 0, 10]}, {"line": [0, 0, 100, 0], "zr": [5, 5]}, {"line": [0, 0, 100, 0], "ref": "bogus"},
                {"line": [0, 0, 100, 0], "name": "기준 A"}, {"line": [0, 0, 100, 0], "name": ""}):
        assert err(fs.run("refplane.create", {"id": RPB, **bad}))["code"] in BAD, bad
    assert RPB not in fs.eng.st.el
    assert err(fs.run("refplane.set", {"id": RPA}))["code"] in BAD        # 바꿀 필드가 없다
    assert err(fs.run("refplane.set", {"id": RPA, "zr": [0, 100], "clear_zr": True}))["code"] in BAD
    assert err(fs.run("refplane.set", {"id": F.W1, "name": "x"}))["code"] == "NOT_FOUND"
    assert err(fs.run("refplane.move", {"id": F.W1, "dx": 1}))["code"] == "NOT_FOUND"
    ok(fs.run("refplane.create", {"id": RPB, "name": "기준 B", "line": [0, 0, 0, 5000]}))
    assert err(fs.run("refplane.set", {"id": RPB, "name": "기준 A"}))["code"] == "CONSTRAINT"                          # 이름은 유일하다
    assert err(fs.run("refplane.set", {"id": RPB, "line": [0, 0, 0.1, 0]}))["code"] == "CONSTRAINT"


def test_03_고치기와_옮기기(fs):
    plane(fs)
    assert ok(fs.run("refplane.set", {"id": RPA, "name": "기준 A"}))["changed"] is False
    r = ok(fs.run("refplane.set", {"id": RPA, "name": "축 1", "ref": "weak", "zr": [0, 3000]}))
    assert r["changed"] is True and Q.el(g_of(fs), RPA)["params"]["ref"] == "weak"
    ok(fs.run("refplane.set", {"id": RPA, "ref": "none", "clear_zr": True}))
    assert Q.el(g_of(fs), RPA)["params"] == {"name": "축 1", "line": [-1000.0, 2000.0, 8000.0, 2000.0]}                    # 선택 키는 떼면 사라진다
    assert ok(fs.run("refplane.move", {"id": RPA, "dx": 100, "dy": -500}))["line"] == [-900.0, 1500.0, 8100.0, 1500.0]
    ok(fs.run("history.undo", {}))
    assert Q.el(g_of(fs), RPA)["params"]["line"] == [-1000.0, 2000.0, 8000.0, 2000.0]


# ---------------------------------------------------------------- 4. 도면
def test_04_평면은_파선_이름_수직_범위가_절단_높이를_자를_때만(fs):
    g = g_of(fs)
    base_lines, base_labels = g.q(D.view_lines, V), g.q(D.view_labels, V)
    plane(fs)
    g = g_of(fs)
    add = [ln for ln in g.q(D.view_lines, V) if ln not in base_lines]
    assert len(add) > 5 and {ln[0] for ln in add} == {"symbol"} and all(abs(ln[2] - 2000.0) < 1e-6 and abs(ln[4] - 2000.0) < 1e-6 for ln in add)   # 같은 y 위의 파선
    assert min(min(ln[1], ln[3]) for ln in add) == pytest.approx(-1000.0) and max(max(ln[1], ln[3]) for ln in add) == pytest.approx(8000.0)
    segs = sorted((min(ln[1], ln[3]), max(ln[1], ln[3])) for ln in add)
    assert all(segs[i + 1][0] > segs[i][1] for i in range(len(segs) - 1))                                                                         # 마디 사이에 틈이 있다(파선)
    nl = [t for t in g.q(D.view_labels, V) if t not in base_labels]
    assert len(nl) == 1 and nl[0][2] == "기준 A" and nl[0][4] == "middle"
    # 수직 범위가 절단 높이(1200)를 포함하지 않으면 그 평면 뷰에는 그리지 않는다
    ok(fs.run("refplane.set", {"id": RPA, "zr": [3000, 6000]}))
    g = g_of(fs)
    assert g.q(D.view_lines, V) == base_lines and g.q(D.view_labels, V) == base_labels
    ok(fs.run("refplane.set", {"id": RPA, "zr": [-100, 1500]}))
    assert len(sym_lines(fs)) > len([ln for ln in base_lines if ln[0] == "symbol"])
    # 평면을 옮기면 선이 따라간다(증분 = 전체)
    ok(fs.run("refplane.move", {"id": RPA, "dy": 500}))
    assert {round(ln[2], 3) for ln in g_of(fs).q(D.view_lines, V) if ln not in base_lines and ln[0] == "symbol"} == {2500.0}
    same_as_full(fs)


def test_04_단면_입면은_보는_방향과_나란한_평면만_세로선으로(fs):
    sec_view(fs)
    elev_view(fs)
    g = g_of(fs)
    s0, e0 = g.q(D.view_lines, V2), g.q(D.view_lines, V3)
    plane(fs, RPA, [0, 3500, 6000, 3500], name="X축")        # x 방향: 단면(보는 방향 -x)에 가장자리로 보인다, 남측 입면(보는 방향 +y)에는 안 보인다
    plane(fs, RPB, [3000, -500, 3000, 4500], name="Y축")      # y 방향: 입면에 보이고 단면에는 안 보인다
    g = g_of(fs)
    ds = [ln for ln in g.q(D.view_lines, V2) if ln not in s0]
    de = [ln for ln in g.q(D.view_lines, V3) if ln not in e0]
    assert ds and de and {ln[0] for ln in ds + de} == {"symbol"}
    assert {round(ln[1], 3) for ln in ds} == {500.0} and {round(ln[3], 3) for ln in ds} == {500.0}           # 단면: s = y - 3000 = 500 의 세로선
    assert min(min(ln[2], ln[4]) for ln in ds) == pytest.approx(-1000.0, abs=1.0) and max(max(ln[2], ln[4]) for ln in ds) == pytest.approx(4300.0, abs=1.0)   # 맨 아래·위 레벨 밖 여유
    assert {round(ln[1], 3) for ln in de} == {3000.0}                                                          # 입면: s = x = 3000
    labels_s = [t[2] for t in g.q(D.view_labels, V2) if t[2] in ("X축", "Y축")]
    labels_e = [t[2] for t in g.q(D.view_labels, V3) if t[2] in ("X축", "Y축")]
    assert labels_s == ["X축"] and labels_e == ["Y축"]
    # 수직 범위가 있으면 그 범위만큼만(단면에서 z 0~2000)
    ok(fs.run("refplane.set", {"id": RPA, "zr": [0, 2000]}))
    ds = [ln for ln in g_of(fs).q(D.view_lines, V2) if ln not in s0]
    assert min(min(ln[2], ln[4]) for ln in ds) == pytest.approx(0.0, abs=1.0) and max(max(ln[2], ln[4]) for ln in ds) == pytest.approx(2000.0, abs=1.0)
    # 단면의 보이는 깊이(0~depth, 보는 방향 -x) 밖에 있으면 그리지 않는다
    ok(fs.run("refplane.set", {"id": RPA, "line": [4000, 3500, 6000, 3500]}))           # w = -(x - 3000): -1000 ~ -3000 -> 모두 near(0) 보다 뒤쪽이 아니라 앞쪽(음수)
    assert [ln for ln in g_of(fs).q(D.view_lines, V2) if ln not in s0] == []
    same_as_full(fs, (V, V2, V3))


def test_04_범주_가시성으로_끄고_색을_바꾼다(fs):
    plane(fs)
    g = g_of(fs)
    lines0, _fills, labels0, items0, hid0, cnt0 = (None,) * 6
    assert g.q(VG.view_settings, V) is None                                    # 가시성 설정이 없으면 이전처럼 view_lines 가 그대로다
    n_sym = len(sym_lines(fs))
    ok(fs.run("view.vg.set", {"id": V, "category": "refplane", "hidden": True}))
    g = g_of(fs)
    lines, _f, labels, items, _hid, cnt = g.q(VG.vg_view, V, False)
    assert cnt["hidden"] == 1 and not [t for t in labels if t[2] == "기준 A"] and len([ln for ln in lines if ln[0] == "symbol"]) < n_sym
    ok(fs.run("view.vg.set", {"id": V, "category": "refplane", "hidden": False, "color": "#2e8b57"}))
    lines, _f, labels, items, _hid, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["styled"] == 1 and [t for t in labels if t[2] == "기준 A"] and items and all(it[4] == "#2e8b57" for it in items if it[0] == "line" and it[1] == RPA)
    scn = {(k, e) for k, e, *_ in g_of(fs).q(SC.view_scene, V)}
    assert ("refplane", RPA) in scn
    assert err(fs.run("view.vg.set", {"id": V, "category": "bogus", "hidden": True}))["code"] in BAD
    assert "refplane" in K.VG_CATS and "refplane" not in K.VG_FILTER_CATS


def test_04_범위_밖과_지우면_도면이_그대로다(fs):
    sec_view(fs)
    g = g_of(fs)
    a = (g.q(D.view_lines, V), g.q(D.view_labels, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2))
    assert g.q(D.DR.all_refplanes) == ()
    plane(fs)
    ok(fs.run("refplane.delete", {"id": RPA}))
    g = g_of(fs)
    assert (g.q(D.view_lines, V), g.q(D.view_labels, V), g.q(D.view_lines, V2), g.q(D.view_fills, V2)) == a and g.q(D.DR.all_refplanes) == ()
    ok(fs.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))                   # 모델이 없는 뷰에는 그리지 않는다
    plane(fs)
    assert g_of(fs).q(D.DR.refplane_marks, F.VL1, RPA) == ((), ())


def test_04_내보내기_SVG_PDF_DXF_시트에도_같은_표현(fs):
    def exp(name):
        assert destructive(fs, "view.export", {"id": V, "path": name, "overwrite": True})["ok"]
        return (fs.path.parent / name).read_bytes()
    s0, d0, p0 = exp("a.svg"), exp("a.dxf"), exp("a.pdf")
    plane(fs)
    s1, d1, p1 = exp("b.svg"), exp("b.dxf"), exp("b.pdf")
    assert s1 != s0 and d1 != d0 and p1 != p0
    assert "기준 A".encode() in s1 and "기준 A".encode() not in s0                                     # SVG: 이름 문자
    assert d1.count(b"A-SYMB") > d0.count(b"A-SYMB")                                                    # DXF: 기호선 층의 파선 마디
    assert s1.count(b"<line") + s1.count(b"<path") > s0.count(b"<line") + s0.count(b"<path")
    ok(fs.run("view.vg.set", {"id": V, "category": "refplane", "hidden": True}))                         # 범주 가시성으로 끄면 내보내기에서도 빠진다
    s2, d2 = exp("c.svg"), exp("c.dxf")
    assert "기준 A".encode() not in s2 and d2.count(b"A-SYMB") <= d0.count(b"A-SYMB")
    ok(fs.run("view.vg.set", {"id": V, "category": "refplane", "clear": True}))
    assert exp("d.svg") == s1                                                                            # 다시 켜면 처음 그림과 바이트가 같다
    sheet = {"project_name": "시험 주택", "sheet_name": "1층 평면도", "sheet_number": "A-101", "date": "2026-11-15"}   # 시트: 같은 표현이 시트 그림 요소에도 든다
    assert destructive(fs, "sheet.export", {"views": [V], "path": "sh.svg", "overwrite": True, **sheet})["ok"]
    assert "기준 A".encode() in (fs.path.parent / "sh.svg").read_bytes()
    ok(fs.run("refplane.delete", {"id": RPA}))
    assert destructive(fs, "sheet.export", {"views": [V], "path": "sh2.svg", "overwrite": True, **sheet})["ok"]
    assert "기준 A".encode() not in (fs.path.parent / "sh2.svg").read_bytes()

def test_04_뷰_템플릿_복제_종속_뷰가_가시성과_작업_평면을_이어받는다(fs):
    plane(fs)
    n_sym = len(sym_lines(fs))
    ok(fs.run("view.template.create", {"id": F.VT1, "name": "기준선 숨김", "scale": 100}))
    ok(fs.run("view.vg.set", {"id": F.VT1, "category": "refplane", "hidden": True}))
    ok(fs.run("view.template.apply", {"view": V, "template": F.VT1}))
    lines, _f, labels, _it, _h, cnt = g_of(fs).q(VG.vg_view, V, False)
    assert cnt["hidden"] == 1 and len([ln for ln in lines if ln[0] == "symbol"]) < n_sym                  # 템플릿의 범주 숨김이 걸린다
    ok(fs.run("view.template.apply", {"view": V, "template": None}))
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    r = ok(fs.run("view.duplicate", {"id": V, "name": "1F 사본"}))                                         # 복제는 작업 평면도 복사한다(키가 같다)
    assert Q.el(g_of(fs), r["id"])["params"]["workplane"] == RPA
    assert ok(fs.run("refplane.list", {}))["items"][0]["work_plane_of"] == sorted([V, r["id"]])

# ---------------------------------------------------------------- 5. 치수·정렬
def test_05_치수는_평면을_옮기면_따라간다(fs):
    plane(fs)
    d1 = ok(fs.run("annot.dim.create", {"view": V, "a": f"refplane:{RPA}#line", "b": f"wall:{F.W3}#axis"}))["id"]                  # 평면(y=2000) - 북쪽 벽 축선(y=4000)
    d2 = ok(fs.run("annot.dim.create", {"view": V, "a": f"refplane:{RPA}#start", "b": f"wall:{F.W1}#trim.start"}))["id"]             # 점-점
    st = g_of(fs).q(AN.dim_value, d1)
    assert st[0] == "ok" and st[1] == pytest.approx(2000.0)
    assert g_of(fs).q(AN.dim_value, d2)[0] == "ok"
    ok(fs.run("refplane.move", {"id": RPA, "dy": 500}))
    assert g_of(fs).q(AN.dim_value, d1)[1] == pytest.approx(1500.0)
    ok(fs.run("refplane.set", {"id": RPA, "line": [0, 1000, 6000, 1000]}))
    assert g_of(fs).q(AN.dim_value, d1)[1] == pytest.approx(3000.0)
    same_as_full(fs)
    # 평면을 돌려 벽과 평행하지 않게 되면 선 - 선 치수는 잴 수 없다(무효 not_parallel)
    ok(fs.run("refplane.set", {"id": RPA, "line": [0, 1000, 6000, 2000]}))
    assert g_of(fs).q(AN.dim_value, d1)[0] in ("invalid", "orphan")
    # 방향 지문: 만들 때와 방향이 뒤집히면 경고(통심선과 같다)
    ok(fs.run("refplane.set", {"id": RPA, "line": [6000, 1000, 0, 1000]}))
    assert "direction_changed:a" in g_of(fs).q(AN.dim_flags, d1)
    # 지우면 치수는 고아다(조용히 지우지 않는다)
    ok(fs.run("refplane.delete", {"id": RPA}))
    assert g_of(fs).q(AN.annot_state, d1)[:2] == ("dim", "orphan")
    ok(fs.run("history.undo", {}))
    assert g_of(fs).q(AN.annot_state, d1)[:2][1] in ("ok", "invalid")
    # 다른 레벨 제약 없음(레벨이 없는 기준선): 2층 평면 뷰에도 둔다
    ok(fs.run("view.create", {"id": V2, "name": "2F", "type": "plan", "level": F.LV2, "cut_height": 1200}))
    d3 = ok(fs.run("annot.dim.create", {"view": V2, "a": f"refplane:{RPA}#start", "b": f"refplane:{RPA}#end"}))["id"]
    assert g_of(fs).q(AN.dim_value, d3)[1] == pytest.approx(RFP.length(Q.el(g_of(fs), RPA)["params"]["line"]))


def test_05_평면_참조_거절과_목록의_치수_수(fs):
    plane(fs)
    assert err(fs.run("annot.dim.create", {"view": V, "a": f"refplane:{RPA}#base", "b": f"wall:{F.W3}#axis"}))["code"] in BAD   # 없는 역할
    assert err(fs.run("annot.dim.create", {"view": V, "a": f"refplane:{'z' * 22}#line", "b": f"wall:{F.W3}#axis"}))["code"] in ("NOT_FOUND", "CONSTRAINT")
    ok(fs.run("annot.dim.create", {"view": V, "a": f"refplane:{RPA}#line", "b": f"wall:{F.W3}#axis"}))
    assert ok(fs.run("refplane.list", {}))["items"][0]["dims"] == 1
    assert AN.parse_ref(f"refplane:{RPA}#line") == ("refplane", RPA, "line") and AN.ref_type(f"refplane:{RPA}#start") == "pt" and AN.parse_ref(f"refplane:{RPA}#z") is None


def test_05_정렬은_벽과_통심선을_평면에_맞춘다(fs):
    plane(fs, line=[-1000, 3000, 8000, 3000])                                                  # y = 3000: 북쪽 벽(W3, y=4000, 두께 200)과 평행
    r = ok(fs.run("refplane.align", {"plane": RPA, "ids": [F.W3]}))
    assert r["aligned"] == [{"id": F.W3, "dx": 0.0, "dy": -1000.0}]
    assert get(fs, F.W3)["params"]["axis"] == [6000.0, 3000.0, 0.0, 3000.0]
    ok(fs.run("refplane.align", {"plane": RPA, "ids": [F.W3], "face": "left"}))               # W3 는 서쪽(-x)으로 진행하므로 왼쪽 면 = 남쪽(-y) 면: 면이 y = 3000 에 오게 축선이 +100
    assert get(fs, F.W3)["params"]["axis"][1] == pytest.approx(3100.0)
    ok(fs.run("refplane.align", {"plane": RPA, "ids": [F.W3], "face": "right"}))
    assert get(fs, F.W3)["params"]["axis"][1] == pytest.approx(2900.0)
    ok(fs.run("grid.create", {"id": "9" + "0" * 19 + "g1", "name": "G1", "line": [0, 0, 6000, 0]}))
    ok(fs.run("refplane.align", {"plane": RPA, "ids": ["9" + "0" * 19 + "g1"]}))
    assert get(fs, "9" + "0" * 19 + "g1")["params"]["line"] == [0.0, 3000.0, 6000.0, 3000.0]
    assert err(fs.run("refplane.align", {"plane": RPA, "ids": [F.W2]}))["code"] == "CONSTRAINT"                      # 평행하지 않다
    assert err(fs.run("refplane.align", {"plane": RPA, "ids": [F.D1]}))["code"] == "CONSTRAINT"                      # 정렬 대상이 아니다
    assert err(fs.run("refplane.align", {"plane": F.W1, "ids": [F.W3]}))["code"] == "NOT_FOUND"
    ok(fs.run("history.undo", {}))
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 6. 작업 평면과 솔리드 놓기
def test_06_솔리드는_평면에_놓일_때_닿아야_한다(fs):
    plane(fs)
    assert err(fs.run("solid.create", {"id": SOA, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[1000, 3000], [2000, 3000], [2000, 3200], [1000, 3200]],
                                       "z0": 0, "z1": 1000, "host_plane": RPA}))["code"] == "CONSTRAINT"                                 # 평면(y=2000)에서 1000 떨어져 있다
    assert SOA not in fs.eng.st.el
    assert prism(fs, host_plane=RPA) == {"id": SOA, "host_plane": RPA}
    assert Q.el(g_of(fs), SOA)["params"]["host_plane"] == RPA and ok(fs.run("refplane.list", {}))["items"][0]["hosted"] == [SOA]
    # 한쪽 면만 닿아도 놓인 것으로 본다(1mm 허용)
    prism(fs, SOB, y=2000.5, host_plane=RPA)
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 2002], [10, 2002], [10, 2100], [0, 2100]], "z0": 0, "z1": 10,
                                       "host_plane": RPA}))["code"] == "CONSTRAINT"                                                   # 2mm 떨어짐
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 1900], [10, 1900], [10, 2100], [0, 2100]], "z0": 0, "z1": 10,
                                       "host_plane": F.W1}))["code"] == "NOT_FOUND"                                                    # 참조 평면이 아니다
    # 수직 범위가 있는 평면은 높이도 겹쳐야 한다
    assert err(fs.run("refplane.set", {"id": RPA, "zr": [5000, 6000]}))["code"] == "CONSTRAINT"                  # 놓인 솔리드(높이 0~1000)가 범위 밖이 된다: 거절하고 아무것도 바꾸지 않는다
    assert "zr" not in Q.el(g_of(fs), RPA)["params"]
    ok(fs.run("refplane.set", {"id": RPA, "zr": [500, 800]}))                                                   # 높이가 겹치면 된다
    ok(fs.run("refplane.create", {"id": RPB, "name": "높은 평면", "line": LINE_A, "zr": [5000, 6000]}))
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 1900], [10, 1900], [10, 2100], [0, 2100]], "z0": 0, "z1": 1000,
                                       "host_plane": RPB}))["code"] == "CONSTRAINT"
    assert ok(fs.run("solid.create", {"level": F.LV2, "category": "proxy", "form": "prism", "polygon": [[0, 1900], [10, 1900], [10, 2100], [0, 2100]], "z0": 1800, "z1": 2700,
                                      "host_plane": RPB}))["host_plane"] == RPB                                    # 2층(3300) 기준 절대 높이 5100~6000 이 범위 안


def test_06_평면을_고치면_놓인_솔리드가_같이_움직인다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    prism(fs, SOB, y=1000.0)                                                                  # 놓이지 않은 솔리드는 그대로
    r = ok(fs.run("refplane.move", {"id": RPA, "dx": 100, "dy": 600}))
    assert r["moved"] == [SOA] and poly_of(fs) == [[1100.0, 2500.0], [2100.0, 2500.0], [2100.0, 2700.0], [1100.0, 2700.0]] and poly_of(fs, SOB)[0] == [1000.0, 1000.0]
    # 선분을 고쳐 돌리면(시작점 중심 90도) 솔리드도 같이 돈다(강체)
    ok(fs.run("refplane.set", {"id": RPA, "line": [-900, 2600, -900, 11600]}))
    p = poly_of(fs)
    xs = [q[0] for q in p]
    assert min(xs) < -900.0 < max(xs) and len({round(q[1], 3) for q in p}) == 2                                                  # x = -900 평면을 가로지르는 사각형
    assert sorted(round(q[1], 3) for q in p)[0] == pytest.approx(4600.0)                                                             # 평면 시작점에서 길이 방향 거리는 그대로(2000 -> y 2600 + 2000)
    # 평면이 아닌 이름·참조 표시만 바꾸면 솔리드는 그대로
    before = poly_of(fs)
    ok(fs.run("refplane.set", {"id": RPA, "name": "새 이름", "ref": "weak"}))
    assert poly_of(fs) == before
    # 실행 취소는 평면과 솔리드를 함께 되돌린다
    ok(fs.run("history.undo", {}))
    ok(fs.run("history.undo", {}))
    assert poly_of(fs)[0] == [1100.0, 2500.0]
    assert ok(fs.run("model.validate", {}))["errors"] == 0


def test_06_놓인_솔리드는_평면에서_떨어지게_옮길_수_없다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    ok(fs.run("solid.move", {"id": SOA, "dx": 500, "dz": 100}))                              # 평면을 따라 미끄러지는 것은 된다
    assert err(fs.run("solid.move", {"id": SOA, "dy": 400}))["code"] == "CONSTRAINT"           # 평면(y=2000)에서 떨어진다
    assert err(fs.run("solid.set", {"id": SOA, "polygon": [[0, 3000], [10, 3000], [10, 3100], [0, 3100]]}))["code"] == "CONSTRAINT"
    ok(fs.run("solid.set", {"id": SOA, "z1": 2000}))                                          # 형상을 고쳐도 평면에 놓여 있으면 호스트를 이어받는다
    assert Q.el(g_of(fs), SOA)["params"]["host_plane"] == RPA
    assert err(fs.run("element.rotate", {"ids": [SOA], "center": [0, 10000], "angle": 90}))["code"] == "CONSTRAINT"      # 솔리드만 멀리 돌리면 평면에서 떨어진다
    ok(fs.run("refplane.unhost", {"ids": [SOA]}))
    assert "host_plane" not in Q.el(g_of(fs), SOA)["params"]
    ok(fs.run("solid.move", {"id": SOA, "dy": 400}))
    assert ok(fs.run("refplane.move", {"id": RPA, "dy": 100}))["moved"] == []                   # 떼면 따라가지 않는다
    # 다시 놓기: 닿아야 한다
    assert err(fs.run("refplane.host", {"plane": RPA, "ids": [SOA]}))["code"] == "CONSTRAINT"
    ok(fs.run("solid.move", {"id": SOA, "dy": -300}))
    assert ok(fs.run("refplane.host", {"plane": RPA, "ids": [SOA]}))["hosted"] == [SOA]
    assert err(fs.run("refplane.host", {"plane": RPA, "ids": [F.W1]}))["code"] == "CONSTRAINT"      # 솔리드만 놓는다
    assert err(fs.run("refplane.host", {"plane": F.W1, "ids": [SOA]}))["code"] == "NOT_FOUND"
    assert err(fs.run("refplane.unhost", {"ids": [F.W1]}))["code"] == "NOT_FOUND"
    # solid.set 으로도 놓는다
    ok(fs.run("refplane.unhost", {"ids": [SOA]}))
    ok(fs.run("solid.set", {"id": SOA, "host_plane": RPA}))
    assert Q.el(g_of(fs), SOA)["params"]["host_plane"] == RPA


def test_06_수직_판은_기준선을_생략하면_평면_위에_놓인다(fs):
    plane(fs)
    r = ok(fs.run("solid.create", {"id": SOA, "level": F.LV1, "category": "wall", "form": "panel", "thickness": 100, "profile": [[0, 0], [3000, 0], [3000, 2500], [0, 2500]],
                                   "host_plane": RPA}))
    assert r["host_plane"] == RPA and Q.el(g_of(fs), SOA)["params"]["line"] == [-1000.0, 2000.0, 8000.0, 2000.0]
    ok(fs.run("refplane.move", {"id": RPA, "dy": 700}))                                          # 판 기준선이 평면과 같은 곳에 머문다
    assert Q.el(g_of(fs), SOA)["params"]["line"] == [-1000.0, 2700.0, 8000.0, 2700.0]
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "wall", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                                       "host_plane": RPA}))["code"] == "CONSTRAINT"


def test_06_작업_평면(fs):
    plane(fs)
    ok(fs.run("view.create", {"id": V2, "name": "SEC", "type": "section", "p1": [3000, 3000], "p2": [3000, 5000], "depth": 4000}))
    assert ok(fs.run("workplane.get", {"view": V}))["plane"] == {"id": F.LV1, "kind": "level", "name": "1F", "implicit": True}   # 평면 뷰의 기본은 자기 레벨
    assert ok(fs.run("workplane.get", {"view": V2}))["plane"] is None and ok(fs.run("workplane.get", {}))["count"] == 0
    r = ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    assert r["plane"] == {"id": RPA, "kind": "refplane", "name": "기준 A", "implicit": False} and Q.el(g_of(fs), V)["params"]["workplane"] == RPA
    assert ok(fs.run("workplane.get", {}))["items"][0]["view"] == V
    assert ok(fs.run("refplane.list", {}))["items"][0]["work_plane_of"] == [V]
    ok(fs.run("workplane.set", {"view": V, "plane": F.LV1}))                                   # 자기 레벨은 기본이라 키를 두지 않는다
    assert "workplane" not in Q.el(g_of(fs), V)["params"]
    ok(fs.run("workplane.set", {"view": V, "plane": F.LV2}))                                   # 다른 레벨도 작업 평면으로 정할 수 있다
    assert Q.el(g_of(fs), V)["params"]["workplane"] == F.LV2
    ok(fs.run("workplane.set", {"view": V2, "plane": RPA}))
    ok(fs.run("workplane.set", {"view": V, "clear": True}))
    assert "workplane" not in Q.el(g_of(fs), V)["params"]
    for bad in ({"view": V, "plane": F.W1}, {"view": V, "plane": "z" * 22}):
        assert err(fs.run("workplane.set", bad))["code"] == "NOT_FOUND"
    for bad in ({"view": V}, {"view": V, "plane": RPA, "clear": True}):
        assert err(fs.run("workplane.set", bad))["code"] in BAD
    ok(fs.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))
    assert err(fs.run("workplane.set", {"view": F.VL1, "plane": RPA}))["code"] == "CONSTRAINT"                           # 모델이 없는 뷰
    assert err(fs.run("workplane.get", {"view": F.W1}))["code"] in ("NOT_FOUND", "CONSTRAINT")


def test_06_work_view_로_작업_평면에_솔리드를_놓는다(fs):
    plane(fs)
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    r = ok(fs.run("solid.create", {"id": SOA, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[1000, 1900], [2000, 1900], [2000, 2100], [1000, 2100]], "z0": 0, "z1": 500,
                                   "work_view": V}))
    assert r["host_plane"] == RPA
    ok(fs.run("refplane.move", {"id": RPA, "dy": 300}))
    assert poly_of(fs)[0][1] == 2200.0
    ok(fs.run("workplane.set", {"view": V, "clear": True}))                                    # 작업 평면이 없는 평면 뷰: 자기 레벨이 기본이므로 레벨이 같으면 평소처럼 놓는다
    r = ok(fs.run("solid.create", {"id": SOB, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10, "work_view": V}))
    assert r == {"id": SOB} and "host_plane" not in Q.el(g_of(fs), SOB)["params"]
    assert err(fs.run("solid.create", {"level": F.LV2, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                                       "work_view": V}))["code"] == "CONSTRAINT"                      # 뷰의 작업 평면(1F)과 level(2F)이 다르다
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                                       "work_view": V, "host_plane": RPA}))["code"] == "CONSTRAINT"   # 함께 줄 수 없다
    sec_view(fs)
    assert err(fs.run("solid.create", {"level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                                       "work_view": V2}))["code"] == "CONSTRAINT"                       # 단면 뷰에 작업 평면이 없다
    ok(fs.run("workplane.set", {"view": V, "plane": F.LV2}))
    ok(fs.run("solid.create", {"id": "f" + "0" * 19 + "s3", "level": F.LV2, "category": "proxy", "form": "prism", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "z0": 0, "z1": 10,
                               "work_view": V}))                                                      # 작업 평면 = 레벨 2F: level 이 같으면 된다


def test_06_종속_뷰는_부모의_작업_평면을_따른다(fs):
    plane(fs)
    ok(fs.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-1000, -1000, 4000, 3000], "new_id": F.VX1, "name": "1F 종속"}))
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))                                      # 부모에 정하면 종속 뷰의 복사본도 맞춰진다
    assert fs.eng.st.el[F.VX1]["params"]["workplane"] == RPA and fs.eng.st.el[F.VX1]["params"]["dependent_of"] == V
    assert err(fs.run("workplane.set", {"view": F.VX1, "clear": True}))["code"] == "CONSTRAINT"      # 종속 뷰에서는 못 정한다(부모에서)
    ok(fs.run("refplane.delete", {"id": RPA}))                                                  # 평면을 지우면 부모와 종속 뷰의 작업 평면이 함께 풀린다
    assert "workplane" not in fs.eng.st.el[V]["params"] and "workplane" not in fs.eng.st.el[F.VX1]["params"]


# ---------------------------------------------------------------- 7. 편집
def test_07_복사_회전_대칭에_놓인_솔리드가_함께_간다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    # 복사: 평면을 고르면 놓인 솔리드도 복사되고 새 평면에 놓인다. 이름은 유일하다
    r = ok(fs.run("element.copy", {"ids": [RPA], "dx": 0, "dy": 3000}))
    assert r["count"] == 2
    new_plane = next(e for e in r["ids"] if fs.eng.st.el[e]["kind"] == "refplane")
    new_solid = next(e for e in r["ids"] if fs.eng.st.el[e]["kind"] == "solid")
    assert Q.el(g_of(fs), new_plane)["params"]["name"] == "기준 A 복사" and Q.el(g_of(fs), new_plane)["params"]["line"] == [-1000.0, 5000.0, 8000.0, 5000.0]
    assert Q.el(g_of(fs), new_solid)["params"]["host_plane"] == new_plane and Q.el(g_of(fs), new_solid)["params"]["polygon"][0] == [1000.0, 4900.0]
    assert poly_of(fs)[0] == [1000.0, 1900.0]                                                  # 원본은 그대로
    r2 = ok(fs.run("element.copy", {"ids": [RPA], "dx": 0, "dy": 6000}))
    assert Q.el(g_of(fs), next(e for e in r2["ids"] if fs.eng.st.el[e]["kind"] == "refplane"))["params"]["name"] == "기준 A 복사 2"
    # 회전: 평면과 놓인 솔리드가 같이 돈다
    ok(fs.run("element.rotate", {"ids": [RPA], "center": [0, 0], "angle": 90}))
    pl = Q.el(g_of(fs), RPA)["params"]["line"]
    assert pl == pytest.approx([-2000.0, -1000.0, -2000.0, 8000.0])
    assert all(abs(q[0] + 2000.0) <= 100.0 + 1e-6 for q in poly_of(fs))
    # 대칭(복사): 새 평면에 놓인 거울상 솔리드
    r3 = ok(fs.run("element.mirror", {"ids": [RPA], "axis": [0, 0, 1000, 0], "keep": True}))
    mp = next(e for e in r3["ids"] if fs.eng.st.el[e]["kind"] == "refplane")
    ms = next(e for e in r3["ids"] if fs.eng.st.el[e]["kind"] == "solid")
    assert Q.el(g_of(fs), ms)["params"]["host_plane"] == mp
    assert all(abs(q[0] + 2000.0) <= 100.0 + 1e-6 for q in Q.el(g_of(fs), ms)["params"]["polygon"])
    ok(fs.run("element.mirror", {"ids": [RPA], "axis": [0, 0, 1000, 0]}))                      # 제자리 대칭: x = -2000 평면이 y 축 대칭이라 그대로(y 가 뒤집힌다)
    assert Q.el(g_of(fs), RPA)["params"]["line"] == pytest.approx([-2000.0, 1000.0, -2000.0, -8000.0])
    assert ok(fs.run("model.validate", {}))["errors"] == 0
    same_as_full(fs)


def test_07_놓인_솔리드만_복사하면_평면에_닿아야_한다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    assert err(fs.run("element.copy", {"ids": [SOA], "dx": 0, "dy": 500}))["code"] == "CONSTRAINT"      # 평면에서 떨어진 복사본
    r = ok(fs.run("element.copy", {"ids": [SOA], "dx": 3000, "dy": 0}))                                  # 평면을 따라 복사하면 같은 평면에 놓인다
    assert Q.el(g_of(fs), r["ids"][0])["params"]["host_plane"] == RPA
    assert sorted(ok(fs.run("refplane.list", {}))["items"][0]["hosted"]) == sorted([SOA, r["ids"][0]])
    ok(fs.run("refplane.move", {"id": RPA, "dy": 100}))
    assert poly_of(fs, r["ids"][0])[0][1] == 2000.0


def test_07_평면을_지우면_솔리드는_굳고_뷰의_작업_평면은_풀린다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    h = {k: v for k, v in fs.eng.hashes().items() if k != "rev"}
    r = ok(fs.run("refplane.delete", {"id": RPA}))
    assert r["solids_frozen"] == [SOA] and r["views_cleared"] == [V]
    assert "host_plane" not in Q.el(g_of(fs), SOA)["params"] and poly_of(fs)[0] == [1000.0, 1900.0] and "workplane" not in Q.el(g_of(fs), V)["params"]
    ok(fs.run("history.undo", {}))                                                            # 되돌리면 평면·호스트·작업 평면이 함께 돌아온다
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == h
    r = ok(fs.run("element.delete", {"id": RPA}))                                             # element.delete 도 같은 규약
    assert r["deleted"] == [RPA] and "host_plane" not in Q.el(g_of(fs), SOA)["params"] and "workplane" not in Q.el(g_of(fs), V)["params"]
    assert ok(fs.run("model.validate", {}))["errors"] == 0


def test_07_솔리드_삭제와_평면_지우기_뒤에도_일관되다(fs):
    plane(fs)
    prism(fs, host_plane=RPA)
    ok(fs.run("element.delete", {"id": SOA}))
    assert ok(fs.run("refplane.list", {}))["items"][0]["hosted"] == []
    assert ok(fs.run("refplane.move", {"id": RPA, "dy": 50}))["moved"] == []
    assert ok(fs.run("model.validate", {}))["errors"] == 0


# ---------------------------------------------------------------- 8. IFC·정의 왕복
def test_08_IFC_에는_대응_클래스가_없다_정의로_왕복한다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        h0 = b.hashes()
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        ok(b.run("refplane.create", {"id": IRP, "name": "기준 A", "line": LINE_A, "zr": [0, 7000], "ref": "strong"}))
        ok(b.run("solid.create", {"id": ISO, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[1000, 1900], [2000, 1900], [2000, 2100], [1000, 2100]], "z0": 0, "z1": 1000,
                                  "host_plane": IRP}))
        ok(b.run("workplane.set", {"view": V, "plane": IRP}))
        dim = ok(b.run("annot.dim.create", {"view": V, "a": f"refplane:{IRP}#line", "b": f"wall:{F.W3}#axis"}))["id"]
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert file_errors(f) == []
        # IFC 에 새 클래스가 생기지 않는다(참조 평면은 IfcGrid 축도, 주석·가상 요소도 아니다): 제품 클래스 집합은 솔리드(IfcBuildingElementProxy)만 늘었다
        cls0, cls = {e.is_a() for e in f0.by_type("IfcProduct")}, {e.is_a() for e in f.by_type("IfcProduct")}
        assert cls - cls0 <= {"IfcBuildingElementProxy"} and not f.by_type("IfcGrid") and not f.by_type("IfcAnnotation") and not f.by_type("IfcVirtualElement")
        assert f.by_guid(ISO).is_a("IfcBuildingElementProxy")
        ps = {p.Name for r in f.by_type("IfcProject")[0].IsDefinedBy for p in r.RelatingPropertyDefinition.HasProperties} if f.by_type("IfcProject")[0].IsDefinedBy else set()
        assert IRP in ps                                                                          # 정의는 프로젝트 속성셋 DoBIM_Defs 에 실린다
        r3 = destructive(b, "ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(tmp_path / "t3.ifc"))
        assert file_errors(f3) == [] and not f3.by_type("IfcAnnotation") and not f3.by_type("IfcVirtualElement")
        r = b.import_ifc("t.ifc", "imp.dobim")                                                       # 가져오기: 평면·놓인 솔리드·작업 평면·치수가 모두 되살아난다
        assert r["ok"] and not r["result"]["warnings"] and r["result"]["elements"]["detached"] == 0, r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        li = ok(b.run("refplane.list", {}, project="imp.dobim"))["items"]
        assert [(i["id"], i["name"], i["ref"], i["hosted"], i["work_plane_of"], i["dims"]) for i in li] == [(IRP, "기준 A", "strong", [ISO], [V], 1)]
        ok(b.run("refplane.move", {"id": IRP, "dy": 400}, project="imp.dobim"))                  # 가져온 솔리드도 평면을 따라간다
        sol = ok(b.run("element.get", {"id": ISO}, project="imp.dobim"))["params"]
        assert sol["polygon"][0] == [1000.0, 2300.0] and sol["host_plane"] == IRP
        # 고치고 되돌리기·지우기가 IFC 를 원래대로 돌린다
        ok(b.run("refplane.move", {"id": IRP, "dy": 400}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("refplane.delete", {"id": IRP}))
        ok(b.run("history.undo", {}))
        assert S.trip(b.hashes()) == S.trip(h)
        ok(b.run("refplane.unhost", {"ids": [ISO]}))
        ok(b.run("workplane.set", {"view": V, "clear": True}))
        ok(b.run("element.delete", {"id": dim}))
        ok(b.run("refplane.delete", {"id": IRP}))
        ok(b.run("element.delete", {"id": ISO}))
        assert S.trip(b.hashes()) == S.trip(h0)                                                  # 모두 지우면 의도·IFC·파생값이 처음과 같다
        f5 = ifcopenshell.open(str(b.export("t5.ifc")))
        assert not [p for r in f5.by_type("IfcProject")[0].IsDefinedBy for p in r.RelatingPropertyDefinition.HasProperties if p.Name == IRP] and file_errors(f5) == []
    finally:
        b.close()


def test_08_가져오기에서_참조_평면_정의가_없으면_호스트와_작업_평면만_뗀다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("refplane.create", {"id": IRP, "name": "기준 A", "line": LINE_A}))
        ok(b.run("solid.create", {"id": ISO, "level": F.LV1, "category": "proxy", "form": "prism", "polygon": [[1000, 1900], [2000, 1900], [2000, 2100], [1000, 2100]], "z0": 0, "z1": 1000,
                                  "host_plane": IRP}))
        ok(b.run("workplane.set", {"view": V, "plane": IRP}))
        out = b.export("t.ifc")
        # 정의 속성(DoBIM_Defs)에서 참조 평면 정의 하나를 지운 파일: 솔리드는 호스트만 떼고, 뷰는 작업 평면만 떼고 되살아난다
        f = ifcopenshell.open(str(out))
        proj = f.by_type("IfcProject")[0]
        for r in proj.IsDefinedBy or ():
            ps = r.RelatingPropertyDefinition
            for p in list(ps.HasProperties):
                if p.Name == IRP:
                    f.remove(p)
        f.write(str(tmp_path / "cut.ifc"))
        r = b.import_ifc("cut.ifc", "imp.dobim")
        assert r["ok"], r
        w = " ".join(r["result"]["warnings"])
        assert "참조 평면" in w and "작업 평면" not in w or "작업 평면" in w
        sol = ok(b.run("element.get", {"id": ISO}, project="imp.dobim"))["params"]
        assert "host_plane" not in sol and sol["polygon"][0] == [1000.0, 1900.0]
        assert "workplane" not in ok(b.run("element.get", {"id": V}, project="imp.dobim"))["params"]
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


# ---------------------------------------------------------------- 9. 하위호환·종류 표
def test_09_참조_평면을_쓰지_않으면_그대로다(fs):
    st0 = ok(fs.run("model.stats", {}))["counts"]
    assert "refplane" not in st0
    h0 = {k: v for k, v in fs.eng.hashes().items() if k != "rev"}
    plane(fs)
    prism(fs, host_plane=RPA)
    ok(fs.run("workplane.set", {"view": V, "plane": RPA}))
    assert fs.eng.ifc_hash() != h0["ifc"] and ok(fs.run("model.stats", {}))["counts"]["refplane"] == 1
    ok(fs.run("refplane.delete", {"id": RPA}))
    ok(fs.run("element.delete", {"id": SOA}))
    assert {k: v for k, v in fs.eng.hashes().items() if k != "rev"} == h0                  # 만들었다 지우면 의도·IFC·파생값 해시가 처음과 같다
    assert "refplane" not in ok(fs.run("model.stats", {}))["counts"] and not ok(fs.run("refplane.list", {}))["items"]
    ok(fs.run("view.set", {"id": V, "cut_height": 1300}))
    assert "workplane" not in Q.el(g_of(fs), V)["params"]
    prism(fs, SOB, y=100.0)                                                                     # 평면에 놓지 않은 솔리드의 params 에는 host_plane 키가 없다
    assert "host_plane" not in Q.el(g_of(fs), SOB)["params"]


def test_09_종류_표와_범주():
    assert "refplane" in K.ELEMENT_KINDS and "refplane" in K.NON_IFC_KINDS and not K.ELEMENT_KINDS["refplane"].ifc
    assert ("host_plane", "id", None) in K.ELEMENT_KINDS["solid"].refs and ("workplane", "id", None) in K.ELEMENT_KINDS["view"].refs
    assert K.ref_kind_error("solid", "host_plane", "refplane") is None and K.ref_kind_error("solid", "host_plane", "wall")
    assert K.ref_kind_error("view", "workplane", "level") is None and K.ref_kind_error("view", "workplane", "refplane") is None and K.ref_kind_error("view", "workplane", "wall")
    assert "refplane" in AN.ROLE_TYPES and set(AN.ROLE_TYPES["refplane"]) == {"line", "start", "end"}
    assert "workplane" in K.VIEW_OPTIONAL["plan"] and "workplane" in K.VIEW_OPTIONAL["section"] and "workplane" in K.VIEW_OPTIONAL["elevation"] and "workplane" not in K.VIEW_OPTIONAL["legend"]
    assert K.row_params_error("view", {"name": "v", "type": "plan", "level": "1" * 22, "cut_height": 1200.0, "view_depth": 0.0, "scale": 100, "workplane": "x"})
    assert K.row_params_error("solid", {"name": "s", "category": "proxy", "form": "prism", "polygon": [[0, 0], [1, 0], [1, 1]], "z0": 0.0, "z1": 10.0, "host_plane": "short"})

def test_09_일람표_대상이_아니고_요소_질의로는_찾는다(fs):
    """Revit 도 참조 평면을 일람표 범주로 두지 않는다(기준 요소라 수량·재료가 없다). 요소 질의·model.stats·태그 밖 표현만 있다."""
    c0 = ok(fs.run("schedule.categories", {}))
    plane(fs)
    assert ok(fs.run("schedule.categories", {})) == c0 and "refplane" not in str(c0) and "참조 평면" not in str(c0)             # 평면을 만들어도 일람표 범주·개수가 그대로다
    prism(fs, host_plane=RPA)
    r = ok(fs.run("element.query", {"kind": "refplane"}))
    assert [i["id"] for i in r["items"]] == [RPA]
    assert err(fs.run("annot.tag.create", {"view": V, "target": RPA, "fields": ["name"]}))["code"] in BAD     # 태그 대상 종류가 아니다
    t0 = ok(fs.run("schedule.table", {"category": "generic"}))
    assert RPA not in str(t0)
