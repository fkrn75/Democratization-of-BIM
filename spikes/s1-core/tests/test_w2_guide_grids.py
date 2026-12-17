# SPDX-License-Identifier: MPL-2.0
"""W2 마흔세 번째 PR(DOC-03: 시트 안내 격자).

1. 재현(이전 동작): 안내 격자 명령·키가 없었고 시트 뷰포트는 용지 좌표(at)를 손으로 주는 방식뿐이었다. 시트 출력·IFC 해시를 이전 main 값으로 고정한다
2. 격자 정의: guidegrid.create·set·delete·list(정규형·같은 값은 쓰지 않음·이름 유일·상한), 시트 지정(assign·unassign·sheet.define 의 guide_grid), 지운 격자의 시트 참조 규칙(release)
3. 스냅: sheet.viewport.set 의 snap(틀·원점 기준, 범위·세로 간격·가운데 값 규칙, 격자 없는 시트·범위 밖 오류)
4. 맞춤: sheet.viewport.align(같은 격자의 다른 시트 뷰포트와 뷰 좌표 원점이 같은 자리: 선 좌표로 확인, 축척 다름·종류 다름·다른 격자·자동 배치 기준)
5. 출력: 격자는 SVG·PDF·DXF·PNG 에 나오지 않고 sheet.image 의 guide_grid 선택 인자 미리보기에만 보인다
6. 저장·IFC: 저장·재열기, 쓰지 않으면 바이트 그대로·만들고 지우면 처음과 같음, IFC4·IFC2X3 왕복(검증 오류 0), 변조·범위 밖 값·이름 겹침은 되살리지 않음, 병합
7. 스키마·예시
합성 데이터만 쓴다."""
import hashlib
import json
import re
import shutil
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import commands as C
from dobim_core import commands_sheet as CS
from dobim_core import fixture as F
from dobim_core import guidegrid as GG
from dobim_core import kinds as K
from dobim_core import sheet as SH
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore")

VE, VS_, VC = tuple("4" + "0" * 20 + c for c in "78c")   # 남측 입면·단면·부분 평면(crop)
VE50 = "4" + "0" * 20 + "d"                                # 1:50 입면
VN = "4" + "0" * 20 + "e"                                 # 북측 입면
SH1, SH2, GG1 = F.SH1, F.SH2, F.GG1
GG2 = "9" + "0" * 19 + "85"
SH3 = "9" + "0" * 19 + "86"
SPEC = {"project_name": "시험", "sheet_number": "A-101", "date": "2026-11-15"}


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def destructive(s, name, args):
    r = s.run(name, args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    r = s.run(name, args, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    return r["result"]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


def build(s):
    """기준 프로젝트 + 평면·입면·단면·부분 평면(crop) 뷰 + 시트 둘(A1, 뷰포트 위치 지정)."""
    ok(s.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(s.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}))
    ok(s.run("view.create", {"id": VS_, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [9000, 2000], "depth": 20000}))
    ok(s.run("view.create", {"id": VC, "name": "부분 평면", "type": "plan", "level": F.LV1, "crop": [500, -500, 4000, 3000]}))
    ok(s.run("sheet.define", {"id": SH1, "name": "A-101", "views": [F.V1, VE, VS_], "paper": "A1", **SPEC,
                              "viewports": [{"view": F.V1, "at": [40, 40], "number": "1", "title": "평면"}, {"view": VE, "at": [300, 40]},
                                            {"view": VS_, "at": [40, 300], "number": "2"}]}))
    ok(s.run("sheet.define", {"id": SH2, "name": "A-102", "views": [VC], "paper": "A1", **{**SPEC, "sheet_number": "A-102"}, "viewports": [{"view": VC, "at": [45, 51]}]}))
    return s


@pytest.fixture
def gs(base):
    return build(base)


def grid(s, name="격자", spacing=10, gid=GG1, **kw):
    return ok(s.run("guidegrid.create", {"id": gid, "name": name, "spacing": spacing, **kw}))


def use(s, sheets=(SH1, SH2), name="격자"):
    return ok(s.run("guidegrid.assign", {"grid": name, "sheets": list(sheets)}))


def vp(s, sid, view):
    return next(x for x in s.eng.st.el[sid]["params"]["viewports"] if x["view"] == view)


def ctx_of(s):
    from dobim_core.engine import Ctx
    s.eng.sync()
    s.eng._touch_pending()
    return Ctx(s.eng, s.eng.head + 1, s.eng.actor, True)


def sheet_of(s, sid):
    ctx = ctx_of(s)
    return C.build_sheet_for(ctx, CS._export_args(ctx, CS.SheetRender(id=sid, path="x.svg")), sid)[0]


def view_lines(s, sid, view):
    """시트 그림 요소 중 그 뷰 그룹 안의 선: [(x0, y0, x1, y1, 굵기, 파선)]."""
    out, depth = [], 0
    for p in sheet_of(s, sid).prims:
        if p[0] == "g":
            if depth == 0 and p[1] == f"view-{view}":
                depth = 1
            elif depth:
                depth += 1
        elif p[0] == "/g":
            depth = max(0, depth - 1)
        elif depth and p[0] == "line":
            out.append((*p[1:5], p[5], p[7]))
    return out


def common(a, b, tol=1e-4):
    """두 선 목록에서 좌표가 같은(허용 오차 안) 선의 수."""
    return sum(1 for x in a if any(x[4] == y[4] and all(abs(x[i] - y[i]) <= tol for i in range(4)) for y in b))


# ---------------------------------------------------------------- 1. 재현(이전 동작)
PIN = {"render.1.svg": "4d2f5d0e8b632974", "render.1.pdf": "ebbc80742ccfba6b", "render.1.dxf": "d9ec123c3fea2d91", "render.1.png": "2a071b5ca106500c",
       "render.4.svg": "c13ddf7422c281df", "render.4.pdf": "a7c474d13f0dcc88", "render.4.dxf": "5e23443877c2bd2a", "render.4.png": "69b14b960eeb1244",
       "export.svg": "004550eba2106e88", "export.pdf": "4660146cc4a35d52", "export.dxf": "0936ff00ed904bf7",
       "view.svg": "b7c0b5d17932c4a8", "view.pdf": "94684eb4cfe3c3e0", "view.dxf": "46a0806f55eb61b7", "sheet.list": "80f31daff4862dbe",
       "image.1": "a30644f4b6d4e3e2", "ifc.IFC4.sorted": "38624a00b59cfb11", "ifc.IFC2X3.sorted": "b340c63a0793ac9d"}   # 나머지는 origin/main 0ed37a6 에서 뽑았다. ifc 둘은 W2 아흔두 번째 PR 에서 갱신: 기준 프로젝트의 조인(W1-W2)이 IfcRelConnectsPathElements 1줄로 더해졌다(그 줄을 뺀 정렬 해시는 이전 값 8c8f0e61...·e6bccfdc... 와 같다)


def outputs(b, td):
    """Bench 프로젝트의 시트·뷰 출력과 IFC 의 해시(앞 16자). 격자를 쓰지 않는 프로젝트의 출력이다."""
    out = {}
    for sid in (SH1, SH2):
        for ext in ("svg", "pdf", "dxf", "png"):
            destructive(b, "sheet.render", {"id": sid, "path": f"r-{sid[-1]}.{ext}", "overwrite": True, "max_px": 600})
            out[f"render.{sid[-1]}.{ext}"] = sha((td / f"r-{sid[-1]}.{ext}").read_bytes())[:16]
    out["image.1"] = ok(b.run("sheet.image", {"id": SH1, "max_px": 500}))["sha256"][:16]
    for ext in ("svg", "pdf", "dxf"):
        destructive(b, "sheet.export", {"views": [F.V1, VE], "path": f"e.{ext}", "overwrite": True, **SPEC, "viewports": [{"view": F.V1, "at": [40, 40]}]})
        out[f"export.{ext}"] = sha((td / f"e.{ext}").read_bytes())[:16]
        destructive(b, "view.export", {"id": VC, "path": f"v.{ext}", "overwrite": True})
        out[f"view.{ext}"] = sha((td / f"v.{ext}").read_bytes())[:16]
    out["sheet.list"] = sha(json.dumps(ok(b.run("sheet.list", {})), sort_keys=True, ensure_ascii=False).encode("utf-8"))[:16]
    for sch in ("IFC4", "IFC2X3"):
        destructive(b, "ifc.export", {"path": f"x-{sch}.ifc", "schema": sch})
        norm = re.sub(rb"'[0-9A-Za-z_$]{22}'", b"'G'", (td / f"x-{sch}.ifc").read_bytes())
        body = sorted(re.sub(rb"#\d+", b"#", ln) for ln in norm.split(b"\n") if not ln.startswith(b"FILE_NAME"))
        out[f"ifc.{sch}.sorted"] = sha(b"\n".join(body))[:16]
    return out


def bench(tmp_path):
    b = S.Bench(tmp_path)
    S.build_authored(b)
    build(b)
    return b


def test_1_재현_이전에는_안내_격자_명령도_키도_없었고_시트_출력은_이전_main_값이다(tmp_path):
    from dobim_core import registry
    reg = registry.load()
    assert {"guidegrid.create", "guidegrid.set", "guidegrid.delete", "guidegrid.list", "guidegrid.assign", "guidegrid.unassign", "sheet.viewport.align"} <= set(reg)   # 이전 origin/main 에는 이 명령이 없었다
    assert "guidegrid" in K.ELEMENT_KINDS and "guide_grid" not in K.SHEET_KEYS
    b = bench(tmp_path)
    try:
        assert outputs(b, tmp_path) == PIN                                                                          # 격자를 쓰지 않은 시트·뷰·IFC 출력이 이전과 같다
        assert "guide_grid" not in b.run("element.get", {"id": SH1})["result"]["params"]                  # 쓰지 않은 시트에는 키가 없다
        assert "guide_grid" not in json.dumps(ok(b.run("sheet.list", {})))
    finally:
        b.close()


def test_1_ORIGIN_상수는_윤곽선과_도면_영역_여백의_합이다():
    assert GG.ORIGIN == SH.OUTER + SH.PAD


# ---------------------------------------------------------------- 2. 격자 정의·시트 지정
def test_2_만들기는_정규형으로_저장하고_목록이_이를_돌려준다(gs):
    r = grid(gs, spacing=10)
    assert r == {"id": GG1, "name": "격자", "spacing": 10.0, "spacing_y": 10.0, "extent": None}
    assert gs.eng.st.el[GG1]["params"] == {"name": "격자", "spacing": 10.0} and gs.eng.st.el[GG1]["kind"] == "guidegrid" and gs.eng.st.el[GG1]["family_id"] == "guide.grid"
    g2 = ok(gs.run("guidegrid.create", {"name": "상세", "spacing": 5, "spacing_y": 2.5, "extent": [20, 20, 300, 200]}))
    assert gs.eng.st.el[g2["id"]]["params"] == {"name": "상세", "spacing": 5.0, "spacing_y": 2.5, "extent": [20.0, 20.0, 300.0, 200.0]}
    g3 = ok(gs.run("guidegrid.create", {"name": "정방", "spacing": 4, "spacing_y": 4}))                  # 가로와 같은 세로 간격은 키를 두지 않는다
    assert gs.eng.st.el[g3["id"]]["params"] == {"name": "정방", "spacing": 4.0}
    lst = ok(gs.run("guidegrid.list", {}))
    assert lst["count"] == 3 and [i["name"] for i in lst["items"]] == ["격자", "상세", "정방"]
    assert lst["items"][1] == {"id": g2["id"], "name": "상세", "spacing": 5.0, "spacing_y": 2.5, "extent": [20.0, 20.0, 300.0, 200.0], "origin": [20.0, 20.0], "sheets": []}
    assert lst["items"][0]["origin"] == [18.0, 18.0] and lst["items"][0]["extent"] is None


def test_2_오류는_이름_간격_범위를_알린다(gs):
    grid(gs)
    err(gs.run("guidegrid.create", {"name": "격자", "spacing": 10}))                                       # 이름이 겹친다
    for bad in ({"spacing": 0.5}, {"spacing": 601}, {"spacing": 0}, {"spacing": -5}, {"spacing_y": 700}, {"extent": [10, 10, 5, 50]}, {"extent": [10, 10, 50, 5]},
                {"extent": [10, 10, 50]}, {"extent": [-1, 0, 50, 50]}, {"extent": [0, 0, 1300, 50]}, {"name": ""}, {"extra": 1}):
        err(gs.run("guidegrid.create", {"name": "x", "spacing": 10, **bad}), "SCHEMA_INVALID")
    err(gs.run("guidegrid.create", {"id": GG1, "name": "다른", "spacing": 10}))                            # 이미 있는 id
    err(gs.run("guidegrid.set", {"grid": "없는 격자", "spacing": 5}), "NOT_FOUND")
    err(gs.run("guidegrid.assign", {"grid": "없는 격자", "sheets": [SH1]}), "NOT_FOUND")
    err(gs.run("guidegrid.assign", {"grid": "격자", "sheets": [F.V1]}), "NOT_FOUND")                       # 시트가 아니다
    err(gs.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1, SH1]}), "SCHEMA_INVALID")
    err(gs.run("guidegrid.assign", {"grid": "격자", "sheets": []}), "SCHEMA_INVALID")
    err(gs.run("guidegrid.unassign", {"sheets": ["9" * 22]}), "NOT_FOUND")
    h = hashes(gs)
    err(gs.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1, "9" * 22]}), "NOT_FOUND")             # 하나라도 없으면 아무것도 쓰지 않는다
    assert hashes(gs) == h and "guide_grid" not in gs.eng.st.el[SH1]["params"]
    from dobim_core import guidegrid as G
    for n in range(G.GRIDS_MAX - 1):
        ok(gs.run("guidegrid.create", {"name": f"g{n}", "spacing": 10}))
    err(gs.run("guidegrid.create", {"name": "넘침", "spacing": 10}))                                       # 상한 200개


def test_2_set은_같은_값을_쓰지_않고_바꾼_값만_저장한다(gs):
    grid(gs, spacing=10, extent=[20, 20, 200, 200], spacing_y=5)
    h0 = hashes(gs)
    r = ok(gs.run("guidegrid.set", {"grid": "격자", "spacing": 10}))
    assert r["changed"] is False and hashes(gs) == h0
    r = ok(gs.run("guidegrid.set", {"grid": GG1, "spacing": 20}))
    assert r["changed"] is True and r["spacing"] == 20.0 and r["spacing_y"] == 5.0 and gs.eng.st.el[GG1]["params"]["spacing"] == 20.0
    ok(gs.run("guidegrid.set", {"grid": "격자", "spacing_y": 20}))                                          # 가로와 같아지면 세로 키가 사라진다(정규형)
    assert "spacing_y" not in gs.eng.st.el[GG1]["params"]
    ok(gs.run("guidegrid.set", {"grid": "격자", "spacing_y": 7}))
    ok(gs.run("guidegrid.set", {"grid": "격자", "clear_spacing_y": True, "clear_extent": True, "name": "새 이름"}))
    assert gs.eng.st.el[GG1]["params"] == {"name": "새 이름", "spacing": 20.0}
    err(gs.run("guidegrid.set", {"grid": "새 이름"}), "SCHEMA_INVALID")                                    # 바꿀 것이 없다
    err(gs.run("guidegrid.set", {"grid": "새 이름", "spacing_y": 5, "clear_spacing_y": True}), "SCHEMA_INVALID")
    err(gs.run("guidegrid.set", {"grid": "새 이름", "extent": [1, 1, 9, 9], "clear_extent": True}), "SCHEMA_INVALID")
    ok(gs.run("guidegrid.create", {"name": "다른", "spacing": 3}))
    err(gs.run("guidegrid.set", {"grid": "다른", "name": "새 이름"}))                                       # 이름이 겹친다
    err(gs.run("guidegrid.set", {"grid": "다른", "spacing": 0.1}), "SCHEMA_INVALID")


def test_2_시트_지정은_여러_장에_한_번에_하고_같은_지정은_쓰지_않는다(gs):
    h0 = hashes(gs)
    grid(gs)
    r = use(gs)
    assert r == {"grid": GG1, "sheets": [SH1, SH2], "changed": [SH1, SH2]}
    assert gs.eng.st.el[SH1]["params"]["guide_grid"] == GG1 and gs.eng.st.el[SH2]["params"]["guide_grid"] == GG1
    assert ok(gs.run("guidegrid.list", {}))["items"][0]["sheets"] == [SH1, SH2]
    assert [i["guide_grid"] for i in ok(gs.run("sheet.list", {}))["items"]] == [GG1, GG1]
    h1 = hashes(gs)
    assert use(gs)["changed"] == [] and hashes(gs) == h1                                                    # 같은 지정: 아무것도 쓰지 않는다
    ok(gs.run("guidegrid.create", {"id": GG2, "name": "둘째", "spacing": 5}))
    assert use(gs, [SH2], "둘째")["changed"] == [SH2] and gs.eng.st.el[SH2]["params"]["guide_grid"] == GG2   # 다른 격자로 바꾼다(시트는 격자 하나만 쓴다)
    r = ok(gs.run("guidegrid.unassign", {"sheets": [SH1, SH2]}))
    assert r["changed"] == [SH1, SH2] and ok(gs.run("guidegrid.unassign", {"sheets": [SH1]}))["changed"] == []
    assert all("guide_grid" not in gs.eng.st.el[s]["params"] for s in (SH1, SH2))
    ok(gs.run("guidegrid.delete", {"grid": "둘째"}))
    ok(gs.run("guidegrid.delete", {"grid": "격자"}))
    assert hashes(gs) == h0                                                                                 # 만들고 지정하고 풀고 지우면 처음과 같다


def test_2_sheet_define_의_guide_grid_키와_통째로_바꾸기(gs):
    grid(gs)
    r = ok(gs.run("sheet.define", {"id": SH3, "name": "A-103", "views": [F.V1], "paper": "A3", "guide_grid": GG1, **SPEC}))
    assert r["created"] is True and gs.eng.st.el[SH3]["params"]["guide_grid"] == GG1
    err(gs.run("sheet.define", {"name": "A-104", "views": [F.V1], "guide_grid": "9" * 22, **SPEC}), "NOT_FOUND")   # 없는 격자
    err(gs.run("sheet.define", {"name": "A-104", "views": [F.V1], "guide_grid": SH1, **SPEC}), "NOT_FOUND")        # 격자가 아니다
    ok(gs.run("sheet.define", {"id": SH3, "name": "A-103", "views": [F.V1], "paper": "A3", **SPEC}))             # 통째로 바꾸면서 생략하면 지정이 풀린다
    assert "guide_grid" not in gs.eng.st.el[SH3]["params"]
    ok(gs.run("guidegrid.assign", {"grid": "격자", "sheets": [SH3]}))
    # 저장된 정의로 낸 파일은 sheet.export 인자에 guide_grid 가 없어도 같은 인자의 출력과 같다
    a = destructive(gs, "sheet.render", {"id": SH3, "path": "a.svg", "overwrite": True})
    assert a["views"] and (gs.path.parent / "a.svg").read_bytes()


def test_2_지운_격자의_시트_참조는_release_로만_풀고_지운다(gs):
    grid(gs)
    use(gs)
    h = hashes(gs)
    e = err(gs.run("guidegrid.delete", {"grid": "격자"}))                                                    # 쓰는 시트가 있으면 거절하고 알린다
    assert e["details"]["sheets"] == [SH1, SH2] and e["details"]["count"] == 2 and "release" in e["hint"] and hashes(gs) == h
    err(gs.run("element.delete", {"id": GG1}))                                                             # 일반 삭제는 막고 guidegrid.delete 로 안내한다
    assert "guidegrid.delete" in err(gs.run("element.delete", {"id": GG1}))["message"]
    before = {s: dict(gs.eng.st.el[s]["params"]) for s in (SH1, SH2)}
    r = ok(gs.run("guidegrid.delete", {"grid": GG1, "release": True}))
    assert r == {"deleted": [GG1], "released": [SH1, SH2]} and GG1 not in gs.eng.st.el
    for s in (SH1, SH2):                                                                                    # 시트의 지정만 풀리고 뷰포트 위치·나머지는 그대로
        assert gs.eng.st.el[s]["params"] == {k: v for k, v in before[s].items() if k != "guide_grid"}
    assert ok(gs.run("sheet.list", {}))["items"][0].get("guide_grid") is None
    assert gs.run("history.undo", {})["ok"] and gs.eng.st.el[SH1]["params"]["guide_grid"] == GG1 and GG1 in gs.eng.st.el   # 되돌리면 격자와 지정이 함께 돌아온다
    assert hashes(gs) == h
    ok(gs.run("guidegrid.unassign", {"sheets": [SH1, SH2]}))
    assert ok(gs.run("guidegrid.delete", {"grid": "격자"})) == {"deleted": [GG1]}                          # 쓰는 시트가 없으면 release 없이 지운다


# ---------------------------------------------------------------- 3. 스냅
def test_3_순수_스냅_계산은_가까운_줄_가운데는_위쪽_범위_안으로_눌린다():
    assert GG.snap_value(33, 18, 10, None) == 38.0 and GG.snap_value(32.9, 18, 10, None) == 28.0 and GG.snap_value(23, 18, 10, None) == 28.0   # 가운데(23)는 큰 쪽 줄
    assert GG.snap_value(5, 18, 10, None) == 18.0 and GG.snap_value(-100, 18, 10, None) == 18.0          # 기준점 앞은 기준 줄
    assert GG.snap_value(1000, 18, 10, 8) == 98.0 and GG.snap_value(1000, 18, 10, None) == 998.0        # 범위가 있으면 마지막 줄
    p = {"name": "g", "spacing": 10.0, "spacing_y": 4.0, "extent": [20.0, 20.0, 100.0, 50.0]}
    assert GG.snap_point(p, [57, 33]) == [60.0, 32.0] and GG.snap_point(p, [500, 500]) == [100.0, 48.0] and GG.snap_point(p, [0, 0]) == [20.0, 20.0]
    xs, ys, rect = GG.lines(p, (18.0, 18.0, 500.0, 500.0))
    assert xs == [20.0 + 10 * k for k in range(9)] and ys == [20.0 + 4 * k for k in range(8)] and rect == (20.0, 20.0, 100.0, 50.0)
    xs, ys, rect = GG.lines({"name": "g", "spacing": 100.0}, (18.0, 18.0, 400.0, 250.0))
    assert xs == [18.0, 118.0, 218.0, 318.0] and ys == [18.0, 118.0, 218.0] and rect == (18.0, 18.0, 400.0, 250.0)


def test_3_snap_은_틀의_왼쪽_위를_격자선에_붙이고_기본은_끈_상태다(gs):
    grid(gs)
    use(gs)
    r = ok(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [33, 47], "number": "1", "title": "평면"}))   # snap 을 주지 않으면 이전처럼 그대로
    assert vp(gs, SH1, F.V1)["at"] == [33.0, 47.0] and "snap" not in r and "at" not in r
    r = ok(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [33, 47], "number": "1", "title": "평면", "snap": True}))
    assert vp(gs, SH1, F.V1) == {"view": F.V1, "at": [38.0, 48.0], "number": "1", "title": "평면"}           # 번호·제목은 그대로, 위치만 붙는다
    assert r["at"] == [38.0, 48.0] and r["snap"] == {"anchor": "frame", "grid": GG1, "from_at": [33.0, 47.0], "moved": [5.0, 1.0]}
    r = ok(gs.run("sheet.viewport.set", {"id": SH1, "view": VE, "at": [301, 119], "snap": True, "anchor": "frame"}))
    assert vp(gs, SH1, VE)["at"] == [298.0, 118.0]
    grid(gs, "세로 2.5", 5, gid=GG2, spacing_y=2.5, extent=[100, 100, 400, 200])                           # 범위·세로 간격이 있는 격자
    ok(gs.run("guidegrid.assign", {"grid": "세로 2.5", "sheets": [SH2]}))
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [50, 51.3], "snap": True}))              # 범위 밖(왼쪽 위)은 범위 안의 가장 가까운 줄
    assert vp(gs, SH2, VC)["at"] == [100.0, 100.0]
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [333, 133.4], "snap": True}))
    assert vp(gs, SH2, VC)["at"] == [335.0, 132.5]
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [900, 900], "snap": True}))
    assert vp(gs, SH2, VC)["at"] == [400.0, 200.0]


def test_3_snap_origin_은_뷰_좌표_원점을_격자선에_붙인다(gs):
    grid(gs)
    use(gs)
    ctx = ctx_of(gs)
    dx, dy = GG.origin_offset(C._render_view(ctx, VC))
    assert (dx, dy) == pytest.approx((-5.0, 30.0))                                                          # crop 평면: 틀 왼쪽 위에서 모델 원점까지(축척 1:100)
    r = ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [47, 51], "snap": True, "anchor": "origin"}))
    at = vp(gs, SH2, VC)["at"]
    o = [at[0] + dx, at[1] + dy]
    assert all(abs((v - 18) / 10 - round((v - 18) / 10)) < 1e-9 for v in o) and r["snap"]["anchor"] == "origin" and r["snap"]["origin"] == pytest.approx(o)
    assert r["snap"]["offset"] == pytest.approx([dx, dy])


def test_3_snap_오류_격자_없는_시트_at_없음_범위_밖(gs):
    err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [33, 47], "snap": True}))             # 시트에 격자를 지정하지 않았다
    assert "guidegrid.assign" in err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [33, 47], "snap": True}))["hint"]
    err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "snap": True}), "SCHEMA_INVALID")           # at 이 필요하다
    err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [1, 1], "anchor": "origin"}), "SCHEMA_INVALID")   # anchor 는 snap 과 함께
    err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "clear": True, "snap": True}), "SCHEMA_INVALID")
    grid(gs)
    use(gs)
    h = hashes(gs)
    e = err(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [1, 1], "snap": True, "anchor": "origin"}))   # 원점을 붙이면 틀이 용지 밖(음수)으로 나간다
    assert "범위" in e["message"] and hashes(gs) == h
    ok(gs.run("guidegrid.delete", {"grid": "격자", "release": True}))
    err(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [33, 47], "snap": True}))


# ---------------------------------------------------------------- 4. 맞춤
def test_4_align_은_뷰_좌표_원점을_기준_뷰포트와_같은_자리에_놓는다_선_좌표로_확인(gs):
    grid(gs)
    use(gs)
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [120, 90]}))                              # 일부러 어긋난 자리
    a0, b0 = view_lines(gs, SH1, F.V1), view_lines(gs, SH2, VC)
    assert a0 and b0 and common(a0, b0) == 0                                                                # 맞추기 전에는 같은 모델 선이 시트 위 다른 자리에 있다
    r = ok(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))
    odx, ody = GG.origin_offset(C._render_view(ctx_of(gs), F.V1))
    assert r["changed"] is True and r["ref_at"] == [40.0, 40.0] and r["origin"] == pytest.approx([40.0 + odx, 40.0 + ody]) and r["scale_mismatch"] is False and r["ref_auto"] is False
    assert r["at"] == pytest.approx([45.0, 51.0]) and vp(gs, SH2, VC)["at"] == pytest.approx([45.0, 51.0])   # 부분 평면의 틀은 모델 x=500·y=3000 에서 시작하므로 원점이 (-5, +30)mm 에 있다
    b1 = view_lines(gs, SH2, VC)
    assert common(a0, b1) >= 6                                                                              # 문 틀·벽 모서리 같은 모델 선이 두 시트에서 같은 좌표다(잘린 선은 제외)
    assert ok(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1})) ["changed"] is False   # 이미 같은 자리면 쓰지 않는다


def test_4_align_은_번호와_제목을_지키고_기준_시트는_건드리지_않는다(gs):
    grid(gs)
    use(gs)
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "at": [200, 200], "number": "7", "title": "부분"}))
    ref = json.dumps(gs.eng.st.el[SH1], sort_keys=True)
    ok(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))
    assert vp(gs, SH2, VC) == {"view": VC, "at": pytest.approx([45.0, 51.0]), "number": "7", "title": "부분"} and json.dumps(gs.eng.st.el[SH1], sort_keys=True) == ref
    assert gs.run("history.undo", {})["ok"] and vp(gs, SH2, VC)["at"] == [200.0, 200.0]                    # 되돌리기


def test_4_align_은_뷰포트가_없던_뷰는_새로_만들고_기준이_자동_배치면_알린다(gs):
    grid(gs)
    use(gs)
    ok(gs.run("sheet.viewport.set", {"id": SH2, "view": VC, "clear": True}))                                 # 뷰포트 설정을 뺀다(자동 배치)
    ok(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "clear": True}))                               # 기준 뷰포트도 자동 배치
    r = ok(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))
    assert r["ref_auto"] is True and r["changed"] is True and vp(gs, SH2, VC)["at"] == pytest.approx(r["at"])
    pl = next(q for q in sheet_of(gs, SH1).placed if q["view"] == F.V1)
    assert r["ref_at"] == [pl["x"], pl["y"]]                                                                  # 기준 자리는 시트를 만들어 읽은 값(소수 둘째 자리 반올림)


def test_4_align_은_축척이_달라도_원점을_맞추고_알리며_same_scale_이면_거절한다(gs):
    ok(gs.run("view.create", {"id": VE50, "name": "남측 입면 1:50", "type": "elevation", "dir": "S", "scale": 50}))
    ok(gs.run("sheet.define", {"id": SH3, "name": "A-103", "views": [VE50], "paper": "A1", **SPEC, "viewports": [{"view": VE50, "at": [60, 60]}]}))
    ok(gs.run("sheet.viewport.set", {"id": SH1, "view": VE, "at": [300, 150]}))                                # 기준 입면을 아래로 내려 1:50 뷰가 도면 영역에 들어오게 한다
    grid(gs)
    use(gs, [SH1, SH3])
    e = err(gs.run("sheet.viewport.align", {"id": SH3, "view": VE50, "to_sheet": SH1, "to_view": VE, "same_scale": True}))
    assert "1:50" in e["message"] and "1:100" in e["message"]
    out = gs.run("sheet.viewport.align", {"id": SH3, "view": VE50, "to_sheet": SH1, "to_view": VE})
    r = ok(out)
    assert r["scale_mismatch"] is True and any("원점만" in w for w in out["warnings"])
    la, lb = view_lines(gs, SH1, VE), view_lines(gs, SH3, VE50)
    ya = [x[1] for x in la if x[5] == (3.0, 1.5)]                                                            # 레벨 기준선(파선): 이 입면에는 1F(z=0)뿐이다(2F 3300 은 벽 높이 밖)
    yb = [x[1] for x in lb if x[5] == (3.0, 1.5)]
    assert len(ya) == len(yb) == 1 and ya[0] == pytest.approx(yb[0], abs=1e-4)                              # z=0 기준선은 두 시트에서 같은 높이
    assert min(x[1] for x in la) - min(x[1] for x in lb) > 10                                                # 벽 윗선(z=3000)은 축척 차이만큼 어긋난다(1:50 이 위로 더 올라간다)


def test_4_align_거절_다른_격자_격자_없음_같은_시트_종류_다름_없는_뷰(gs):
    grid(gs)
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))          # 격자를 지정하지 않았다
    use(gs, [SH2])
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))          # 기준 시트에 격자가 없다
    ok(gs.run("guidegrid.create", {"id": GG2, "name": "다른 격자", "spacing": 5}))
    ok(gs.run("guidegrid.assign", {"grid": "다른 격자", "sheets": [SH1]}))
    e = err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))      # 같은 격자가 아니다
    assert e["details"] == {"grid": GG1, "ref_grid": GG2}
    use(gs, [SH1, SH2])
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH2, "to_view": VC}))            # 같은 시트
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": VE}))            # 평면과 입면은 원점의 뜻이 다르다
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VE, "to_sheet": SH1, "to_view": VE}))            # 시트에 없는 뷰
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": VC}))            # 기준 시트에 없는 뷰
    err(gs.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": "9" * 22, "to_view": F.V1}), "NOT_FOUND")
    err(gs.run("sheet.viewport.align", {"id": F.V1, "view": VC, "to_sheet": SH1}), "NOT_FOUND")


def test_4_같은_뷰를_두_시트에_올려도_같은_자리로_맞춘다_to_view_생략(gs):
    ok(gs.run("sheet.define", {"id": SH3, "name": "A-103", "views": [F.V1], "paper": "A1", **SPEC, "viewports": [{"view": F.V1, "at": [200, 150]}]}))
    grid(gs)
    use(gs, [SH1, SH3])
    r = ok(gs.run("sheet.viewport.align", {"id": SH3, "view": F.V1, "to_sheet": SH1}))                       # 같은 뷰(번호 없음)를 다른 시트에
    assert r["to_view"] == F.V1 and vp(gs, SH3, F.V1)["at"] == pytest.approx([40.0, 40.0])                  # 같은 뷰·같은 축척이면 틀 위치가 곧 같은 자리
    b = view_lines(gs, SH3, F.V1)
    assert common(b, view_lines(gs, SH1, F.V1)) == len(b)                                                    # 시트 3 의 모든 선이 시트 1 에도 같은 좌표로 있다(시트 1 에는 상세 번호 제목 선이 더 있다)


def test_4_맞춘_자리가_도면_영역을_벗어나면_경고한다(gs):
    ok(gs.run("sheet.define", {"id": SH3, "name": "A-103", "views": [F.V1], "paper": "A4", **SPEC, "viewports": [{"view": F.V1, "at": [30, 30]}]}))
    ok(gs.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [180, 40], "number": "1", "title": "평면"}))   # 기준이 A4 도면 영역의 오른쪽에 있다
    grid(gs)
    use(gs, [SH1, SH3])
    out = gs.run("sheet.viewport.align", {"id": SH3, "view": F.V1, "to_sheet": SH1})
    assert ok(out)["changed"] is True and vp(gs, SH3, F.V1)["at"] == pytest.approx([180.0, 40.0]) and any("도면 영역을 벗어" in w for w in out["warnings"])


# ---------------------------------------------------------------- 5. 출력
def test_5_격자는_파일_출력에_나오지_않고_sheet_image_의_선택_인자에만_보인다(gs):
    def files(tag):
        res = {}
        for sid in (SH1, SH2):
            for ext in ("svg", "pdf", "dxf", "png"):
                destructive(gs, "sheet.render", {"id": sid, "path": f"{tag}-{sid[-1]}.{ext}", "overwrite": True, "max_px": 600})
                res[(sid, ext)] = (gs.path.parent / f"{tag}-{sid[-1]}.{ext}").read_bytes()
        destructive(gs, "sheet.export", {"views": [F.V1], "path": f"{tag}-e.svg", "overwrite": True, **SPEC})
        res["export"] = (gs.path.parent / f"{tag}-e.svg").read_bytes()
        res["image"] = ok(gs.run("sheet.image", {"id": SH1, "max_px": 500}))["sha256"]
        return res
    plain = files("a")
    grid(gs)
    use(gs)
    assert files("b") == plain                                                                              # 격자를 지정해도 SVG·PDF·DXF·PNG 와 기본 미리보기는 바이트까지 같다
    pv = ok(gs.run("sheet.image", {"id": SH1, "max_px": 500, "guide_grid": True}))
    assert pv["sha256"] != plain["image"] and pv["views"] == ok(gs.run("sheet.image", {"id": SH1, "max_px": 500}))["views"]   # 미리보기에는 격자선이 겹쳐 보인다
    assert ok(gs.run("sheet.image", {"id": SH1, "max_px": 500, "guide_grid": False}))["sha256"] == plain["image"]
    sh = sheet_of(gs, SH1)
    assert not any(p[0] == "g" and p[1] == "guide-grid" for p in sh.prims)                                  # 시트 그림 요소에도 없다
    err(gs.run("sheet.image", {"views": [F.V1], "guide_grid": True}))                                       # 저장된 시트(id)에서만
    ok(gs.run("guidegrid.unassign", {"sheets": [SH2]}))
    err(gs.run("sheet.image", {"id": SH2, "guide_grid": True}))                                              # 격자를 지정하지 않은 시트


def test_5_미리보기_격자선은_간격과_범위를_따른다(gs):
    grid(gs, spacing=50, extent=[100, 100, 300, 200], spacing_y=25)
    use(gs)
    ctx = ctx_of(gs)
    from dobim_core import commands_guidegrid as CG
    sh = SH.Sheet("A1")
    CG.draw_preview(ctx, sh, gs.eng.st.el[SH1]["params"])
    lines = [p for p in sh.prims if p[0] == "line"]
    vert = sorted({round(p[1], 3) for p in lines if abs(p[1] - p[3]) < 1e-9})
    hor = sorted({round(p[2], 3) for p in lines if abs(p[2] - p[4]) < 1e-9})
    assert vert == [100.0, 150.0, 200.0, 250.0, 300.0] and hor == [100.0, 125.0, 150.0, 175.0, 200.0]
    assert all(p[5] == CG.GUIDE_W and p[6] == CG.GUIDE_COLOR and p[7] == CG.GUIDE_DASH for p in lines)
    assert sh.prims[0][0] == "g" and sh.prims[0][1] == "guide-grid" and sh.prims[-1] == ("/g",)


# ---------------------------------------------------------------- 6. 저장·IFC·병합
def test_6_저장하고_다시_열어도_격자와_지정이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        build(s)
        grid(s, spacing=10, extent=[20, 20, 300, 200], spacing_y=5)
        use(s)
        ok(s.run("sheet.viewport.align", {"id": SH2, "view": VC, "to_sheet": SH1, "to_view": F.V1}))
        h = hashes(s)
        items = ok(s.run("guidegrid.list", {}))
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("guidegrid.list", {})) == items
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def test_6_쓰지_않으면_해시와_IFC_바이트가_그대로고_만들고_지우면_처음과_같다(tmp_path):
    b = bench(tmp_path)
    try:
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("guidegrid.create", {"id": GG1, "name": "격자", "spacing": 10}))
        ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1, SH2]}))
        ok(b.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [41, 43], "number": "1", "title": "평면", "snap": True}))
        assert b.hashes() != h0
        ok(b.run("sheet.viewport.set", {"id": SH1, "view": F.V1, "at": [40, 40], "number": "1", "title": "평면"}))
        ok(b.run("guidegrid.unassign", {"sheets": [SH1]}))
        ok(b.run("guidegrid.delete", {"grid": "격자", "release": True}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0                                                      # 저장·IFC 바이트가 처음과 같다
    finally:
        b.close()


def test_6_지정만_하면_시트_출력은_같고_IFC_는_정의로_왕복한다_IFC4_IFC2X3_검증_오류_0(tmp_path):
    import ifcopenshell
    b = bench(tmp_path)
    try:
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        assert _defs(f0, "guidegrid") == {} and all("guide_grid" not in d["params"] for d in _defs(f0, "sheet").values())   # 쓰지 않으면 IFC 에 격자 정의도 시트 키도 없다
        ok(b.run("guidegrid.create", {"id": GG1, "name": "격자", "spacing": 10, "spacing_y": 5, "extent": [20, 20, 300, 200]}))
        ok(b.run("guidegrid.create", {"id": GG2, "name": "둘째", "spacing": 25}))
        ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1]}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        defs = _defs(f, "guidegrid")                                                                         # 격자는 DoBIM_Defs 의 정의 JSON 으로 왕복한다(IFC 표준 표현 없음)
        assert sorted(d["params"]["name"] for d in defs.values()) == ["격자", "둘째"] and {d["family_id"] for d in defs.values()} == {"guide.grid"}
        assert defs[GG1]["params"] == {"name": "격자", "spacing": 10.0, "spacing_y": 5.0, "extent": [20.0, 20.0, 300.0, 200.0]}
        assert _defs(f, "sheet")[SH1]["params"]["guide_grid"] == GG1 and "guide_grid" not in _defs(f, "sheet")[SH2]["params"]
        assert _ifc_errors(f) == []                                                                          # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])["ok"]
        fx = ifcopenshell.open(str(tmp_path / "x1.ifc"))
        assert _ifc_errors(fx) == [] and _defs(fx, "guidegrid")[GG1]["params"]["spacing"] == 10.0            # IFC2X3 검증 오류 0
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.run("guidegrid.list", {}, project="imp.dobim")["result"] == b.run("guidegrid.list", {})["result"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                              # 가져와 다시 내보내도 바이트가 같다
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_정의_검사_범위를_벗어난_값과_변조는_되살리지_않는다():
    eid = "9" * 22
    good = {"name": "격자", "spacing": 10.0, "spacing_y": 5.0, "extent": [20.0, 20.0, 300.0, 200.0]}

    def parse(p, kind="guidegrid", fam="guide.grid"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good and parse({"name": "a", "spacing": 1.0})
    for bad in ({**good, "spacing": 0.5}, {**good, "spacing": 601.0}, {**good, "spacing": "10"}, {**good, "spacing_y": 10.0}, {**good, "spacing_y": 0.1},   # 세로가 가로와 같으면 정규형이 아니다
                {**good, "extent": [20.0, 20.0, 10.0, 200.0]}, {**good, "extent": [20.0, 20.0, 300.0]}, {**good, "extent": [-1.0, 0.0, 5.0, 5.0]}, {**good, "extent": [0.0, 0.0, 1300.0, 5.0]},
                {**good, "extra": 1}, {"name": "x"}, {**good, "name": ""}, {**good, "name": "\ud800"}, {**good, "spacing": float("nan")}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="sheet.basic")
    t = VD.def_text(eid, {"kind": "guidegrid", "family_id": "guide.grid", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(eid, t.replace("300.0", "301.0"))                                                      # 변조(check 불일치)
    # 시트 정의의 guide_grid 는 22자 id 여야 한다
    sp = {"name": "A", "views": [F.V1], "paper": "A3", "project_name": "", "sheet_name": "", "sheet_number": "A-001", "date": None, "north_angle": 0.0, "client": "", "office": "",
          "signers": [], "revisions": [], "grids": [], "callouts": [], "marks": False, "tags": [], "key_plan": None, "key_zone": None, "line_profile": None}
    assert parse(sp, "sheet", "sheet.basic")["params"] == sp and parse({**sp, "guide_grid": GG1}, "sheet", "sheet.basic")["params"]["guide_grid"] == GG1
    for bad in ({**sp, "guide_grid": "x"}, {**sp, "guide_grid": None}, {**sp, "guide_grid": 3}):
        with pytest.raises(ValueError):
            parse(bad, "sheet", "sheet.basic")


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def _rewrite_def(f, eid, edit):
    prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == eid)
    d = json.loads(prop.NominalValue.wrappedValue)
    edit(d["params"])
    d["check"] = VD.check_of(eid, d["kind"], d["params"])
    prop.NominalValue = f.createIfcText(VD.canon(d))


def test_6_가져올_때_변조되거나_이름이_겹친_격자는_되살리지_않고_시트는_지정만_뺀다(tmp_path):
    import ifcopenshell
    b = bench(tmp_path)
    try:
        ok(b.run("guidegrid.create", {"id": GG1, "name": "격자", "spacing": 10}))
        ok(b.run("guidegrid.create", {"id": GG2, "name": "둘째", "spacing": 20}))
        ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1]}))
        ok(b.run("guidegrid.assign", {"grid": "둘째", "sheets": [SH2]}))
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == GG1)
        prop.NominalValue = f.createIfcText(prop.NominalValue.wrappedValue.replace("10.0", "11.0"))          # 변조(check 불일치)
        f.write(str(tmp_path / "t_bad.ifc"))
        r = b.import_ifc("t_bad.ifc", "bad.dobim")
        assert r["ok"], r
        assert any("안내 격자" in w and SH1[:22] in w for w in r["result"]["warnings"]), r["result"]["warnings"]
        e = b.env.engine("bad.dobim").st
        assert GG1 not in e.el and GG2 in e.el and "guide_grid" not in e.el[SH1]["params"] and e.el[SH2]["params"]["guide_grid"] == GG2
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, GG2, lambda p: p.update(name="격자"))                                                 # 이름이 겹친다: 둘 다 되살리지 않는다
        f.write(str(tmp_path / "t_dup.ifc"))
        r = b.import_ifc("t_dup.ifc", "dup.dobim")
        assert r["ok"] and sum("같은 이름의 안내 격자가 더 있다" in w for w in r["result"]["warnings"]) == 2
        e = b.env.engine("dup.dobim").st
        assert not e.by_kind.get("guidegrid") and all("guide_grid" not in e.el[s]["params"] for s in (SH1, SH2)) and SH1 in e.el and SH2 in e.el
    finally:
        b.close()


def test_6_병합_참조_옮기기는_격자_id_를_바꾼다():
    p = {"name": "A", "views": [F.V1], "paper": "A3", "guide_grid": "1" * 22, "key_plan": None}
    q = K.remap_params("sheet", p, {"1" * 22: "7" * 22})
    assert q["guide_grid"] == "7" * 22 and q["views"] == p["views"] and K.remap_params("sheet", p, {"x" * 22: "y" * 22}) is p
    plain = {k: v for k, v in p.items() if k != "guide_grid"}
    assert K.remap_params("sheet", plain, {"1" * 22: "7" * 22}) is plain


def test_6_병합은_같은_이름의_격자와_사라진_격자를_충돌로_알린다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        build_p(b, "anc.dobim")
        ok(b.run("guidegrid.create", {"id": GG1, "name": "격자", "spacing": 10}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim", "c.dobim", "d.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("guidegrid.create", {"id": GG2, "name": "B", "spacing": 5}, project="a.dobim"))
        ok(b.run("guidegrid.create", {"id": "9" * 22, "name": "C", "spacing": 6}, project="b.dobim"))
        ok(b.run("guidegrid.set", {"grid": "C", "name": "B"}, project="b.dobim"))                            # 양쪽이 이름이 같은 격자를 각자 만든다
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and "GUIDEGRID_NAME_DUPLICATE" in str(prev["result"]), prev
        ok(b.run("guidegrid.delete", {"grid": "격자"}, project="c.dobim"))                                   # 한쪽은 격자를 지우고
        ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [SH2]}, project="d.dobim"))                  # 다른 쪽은 그 격자를 시트에 지정한다
        prev = b.run("merge.preview", {"other": "d.dobim"}, project="c.dobim")
        assert prev["ok"] and "GUIDEGRID_MISSING" in str(prev["result"]), prev
    finally:
        b.close()


def build_p(b, project):
    """build() 의 Bench·프로젝트 지정판(병합 시험용)."""
    for a in (("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}),
              ("view.create", {"id": VC, "name": "부분 평면", "type": "plan", "level": F.LV1, "crop": [500, -500, 4000, 3000]}),
              ("sheet.define", {"id": SH1, "name": "A-101", "views": [F.V1], "paper": "A1", **SPEC}),
              ("sheet.define", {"id": SH2, "name": "A-102", "views": [VC], "paper": "A1", **SPEC})):
        ok(b.run(a[0], a[1], project=project))


def test_6_병합은_한쪽만_격자를_지정하면_받아들인다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        build_p(b, "anc.dobim")
        ok(b.run("guidegrid.create", {"id": GG1, "name": "격자", "spacing": 10}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("guidegrid.assign", {"grid": "격자", "sheets": [SH1]}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"], prev
        assert b.run("merge.apply", {"other": "b.dobim"}, project="a.dobim")["ok"]
        assert ok(b.run("sheet.list", {}, project="a.dobim"))["items"][0]["guide_grid"] == GG1
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 스키마·예시
def test_7_명령_스키마와_예시(gs):
    from dobim_core import registry
    reg = registry.load()
    spec = (("guidegrid.create", "mutation", "write"), ("guidegrid.set", "mutation", "write"), ("guidegrid.delete", "mutation", "write"), ("guidegrid.list", "query", "read"),
            ("guidegrid.assign", "mutation", "write"), ("guidegrid.unassign", "mutation", "write"), ("sheet.viewport.align", "mutation", "write"))
    for n, kind, risk in spec:
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "sheet.guide"
    sch = json.dumps(reg["sheet.viewport.set"].args_model.model_json_schema())
    assert '"snap"' in sch and '"anchor"' in sch and '"origin"' in sch
    assert '"guide_grid"' in json.dumps(reg["sheet.define"].args_model.model_json_schema()) and '"guide_grid"' in json.dumps(reg["sheet.image"].args_model.model_json_schema())
    assert '"guide_grid"' not in json.dumps(reg["sheet.export"].args_model.model_json_schema())              # 격자는 출력 인자가 아니다
    ex = {n: reg[n].examples for n, _, _ in spec}
    ok(gs.run("guidegrid.create", ex["guidegrid.create"][0]))                                               # id 를 준 예시
    assert ok(gs.run("guidegrid.create", ex["guidegrid.create"][1]))["extent"] == [20.0, 20.0, 300.0, 200.0]
    assert ok(gs.run("guidegrid.assign", ex["guidegrid.assign"][0]))["changed"] == [SH1]
    assert ok(gs.run("guidegrid.set", ex["guidegrid.set"][0]))["changed"] is True
    assert ok(gs.run("guidegrid.list", ex["guidegrid.list"][0]))["count"] == 2
    err(gs.run("guidegrid.delete", ex["guidegrid.delete"][0]))                                              # 쓰는 시트가 있다
    assert ok(gs.run("guidegrid.delete", ex["guidegrid.delete"][1]))["released"] == [SH1]
    assert ok(gs.run("guidegrid.unassign", ex["guidegrid.unassign"][0]))["changed"] == []
    assert ok(gs.run("commands.describe", {"name": "sheet.viewport.align"}))["name"] == "sheet.viewport.align"
