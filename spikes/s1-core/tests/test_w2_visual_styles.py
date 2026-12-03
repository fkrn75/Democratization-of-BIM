# SPDX-License-Identifier: MPL-2.0
"""W2 마흔두 번째 PR(VIS-04: 뷰 시각 스타일).

1. 재현(이전 동작): 뷰 시각 스타일 명령·키가 없었고 도면은 은선 처리된 한 가지 방식이었다. 기본 출력(선분·채움 수·SVG·DXF 해시)을 이전 main 값으로 고정한다
2. 명령: view.style.get·view.style.set(바꾸기·같은 값·기본으로 되돌리기·오류·되돌리기), 템플릿·종속 뷰 규칙
3. 와이어프레임: 가려진 선을 지우지 않는다(숨은 선 파선), 면 채움 없음. SVG·PDF·DXF·시트
4. 음영: 면을 요소 색으로 채운다(앞면 먼 것부터 칠하기, 절단면 채움 색), 색 우선순위(재정의 색 > 재료 정의 > 기본 재료 표 > 범주 색 > 회색), 출력 예(선분 수·채움 수) 고정
5. 우선순위: 뷰 템플릿이 뷰 자신의 값보다 우선, 템플릿을 떼면 복사, 템플릿 만들기·복제·종속 뷰
6. 저장·재열기, 기본으로 돌리면 해시·IFC 바이트가 처음과 같음, IFC4·IFC2X3 왕복(검증 오류 0), 변조·범위 밖 값은 되살리지 않음, 병합
7. 증분 == 전체 재계산, 하위호환(기본에서 도면 바이트 같음), 스키마·예시
합성 데이터만 쓴다."""
import hashlib
import json
import re
import sys

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD
from dobim_core import viewstyle as VS

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore")

VE = "4" + "0" * 20 + "7"     # 남측 입면
VS_ = "4" + "0" * 20 + "8"    # 단면
VD_ = "4" + "0" * 20 + "9"    # 종속 뷰
VD2 = "4" + "0" * 20 + "a"    # 제도 뷰
SPEC = {"project_name": "시험", "sheet_name": "도면", "sheet_number": "A-101", "date": "2026-11-15"}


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


def read(s, name):
    return (s.path.parent / name).read_bytes()


def export(s, vid, ext="svg", name="o"):
    r = destructive(s, "view.export", {"id": vid, "path": f"{name}.{ext}", "overwrite": True})
    return read(s, f"{name}.{ext}"), r


def sheet(s, views, ext="svg", name="s", **kw):
    destructive(s, "sheet.export", {"views": views, "path": f"{name}.{ext}", "overwrite": True, **SPEC, **kw})
    return read(s, f"{name}.{ext}")


def style(s, vid, sty):
    return ok(s.run("view.style.set", {"id": vid, "style": sty}))


def sha(b):
    return hashlib.sha256(b).hexdigest()[:16]


@pytest.fixture
def pv(base):
    """기준 프로젝트 + 평면·남측 입면·단면 뷰. 입면에서는 앞 벽(W1)이 뒤 벽(W3)의 문을 가린다."""
    ok(base.run("view.create", {"id": F.V1, "name": "1F 평면", "type": "plan", "level": F.LV1}))
    ok(base.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}))
    ok(base.run("view.create", {"id": VS_, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [9000, 2000], "depth": 20000}))
    return base


def ref(s):
    """캐시 없는 기준 그래프(지금 메모리 상태를 바로 읽는다)."""
    s.eng.sync()
    s.eng._touch_pending()
    return s3lib.RefGraph(s3lib._Inputs(s.eng))


def graph(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_시각_스타일_명령도_키도_없었고_도면은_한_가지_방식이었다(pv):
    from dobim_core import registry
    reg = registry.load()
    assert {"view.style.get", "view.style.set"} <= set(reg) and "style" in K.VIEW_OPTIONAL["plan"]      # 이전 origin/main 에는 이 명령·키가 없었다
    p = pv.eng.st.el[VE]["params"]
    assert "style" not in p                                                                              # 설정하지 않은 뷰는 키가 없다
    assert ok(pv.run("view.style.get", {"id": VE}))["style"] == "hidden"
    # 이전 main 의 기본 출력(선분·채움 수와 SVG·DXF 해시)이 그대로다: 이 값은 origin/main 15030de 에서 뽑았다
    want = {F.V1: ("40a98bc3fa02af2f", "85c9155925772e20", 36, 5, "43c1e3044ab64c96"),
            VE: ("9dfd00e96890683e", "5c8c08ea6e58a533", 7, 0, "cb6f2da96d572aa2"),
            VS_: ("2db0feac5d86d2d9", "0013c3ac532bc31f", 10, 1, "7a4fa8518cc9d890")}
    for v, (hs, hd, nl, nf, dg) in want.items():
        svg, r = export(pv, v)
        dxf, _ = export(pv, v, "dxf")
        assert (sha(svg), sha(dxf), r["segments"], r["fills"], r["digest"]) == (hs, hd, nl, nf, dg), v
        assert "shade" not in r and b'id="shade"' not in svg and b"lines-hid" not in svg                  # 기본 응답·SVG 에는 새 키·그룹이 없다


# ---------------------------------------------------------------- 2. 명령
def test_2_get_set_같은_값은_쓰지_않고_기본으로_되돌리면_키가_없다(pv):
    h0 = hashes(pv)
    g = ok(pv.run("view.style.get", {"id": VE}))
    assert g == {"id": VE, "kind": "view", "style": "hidden", "source": "view", "template": None, "own": "hidden", "styles": ["hidden", "wireframe", "shaded", "consistent"], "views": []}
    r = style(pv, VE, "hidden")                                                                          # 같은 값: 아무것도 쓰지 않는다
    assert r["changed"] is False and hashes(pv) == h0
    r = style(pv, VE, "wireframe")
    assert r == {"id": VE, "style": "wireframe", "changed": True, "previous": "hidden"} and pv.eng.st.el[VE]["params"]["style"] == "wireframe"
    assert hashes(pv) != h0
    assert style(pv, VE, "wireframe")["changed"] is False
    style(pv, VE, "shaded")
    assert ok(pv.run("view.style.get", {"id": VE}))["style"] == "shaded"
    style(pv, VE, "hidden")                                                                              # 정규형: 기본은 키를 두지 않는다
    assert "style" not in pv.eng.st.el[VE]["params"] and hashes(pv) == h0


def test_2_오류는_뷰_종류와_값을_알린다(pv):
    ok(pv.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))
    ok(pv.run("view.drafting", {"id": VD2, "name": "제도"}))
    err(pv.run("view.style.set", {"id": VE, "style": "realistic"}), "SCHEMA_INVALID")                       # 사실적 표시는 이번에 없다
    err(pv.run("view.style.set", {"id": VE, "style": "lit"}), "SCHEMA_INVALID")
    err(pv.run("view.style.set", {"id": F.W1, "style": "shaded"}), "NOT_FOUND")
    err(pv.run("view.style.set", {"id": "9" * 22, "style": "shaded"}), "NOT_FOUND")
    err(pv.run("view.style.get", {"id": F.W1}), "NOT_FOUND")
    err(pv.run("view.style.set", {"id": VE}), "SCHEMA_INVALID")
    err(pv.run("view.style.set", {"style": "shaded"}), "SCHEMA_INVALID")
    err(pv.run("view.style.set", {"id": F.VL1, "style": "shaded"}))                                       # 범례·제도 뷰는 모델이 없다
    err(pv.run("view.style.set", {"id": VD2, "style": "shaded"}))
    err(pv.run("view.style.get", {"id": F.VL1}))


def test_2_되돌리기_다시_하기_dry_run(pv):
    h0 = hashes(pv)
    r = pv.run("view.style.set", {"id": VE, "style": "shaded"}, dry_run=True)
    assert r["ok"] and hashes(pv) == h0 and "style" not in pv.eng.st.el[VE]["params"]
    style(pv, VE, "shaded")
    h1 = hashes(pv)
    assert pv.run("history.undo", {})["ok"] and hashes(pv) == h0
    assert pv.run("history.redo", {})["ok"] and hashes(pv) == h1 and pv.eng.st.el[VE]["params"]["style"] == "shaded"


def test_2_행_검사는_정규형만_받는다():
    base = {"name": "v", "type": "elevation", "dir": "S", "scale": 100}
    assert K.row_params_error("view", dict(base)) is None
    for good in ("wireframe", "shaded", "consistent"):
        assert K.row_params_error("view", dict(base, style=good)) is None
    for bad in ("hidden", "realistic", "", None, 1, True, ["shaded"]):                                   # 기본(hidden)은 키로 저장하지 않는다
        assert K.row_params_error("view", dict(base, style=bad)) is not None, bad
    assert K.row_params_error("view", {"name": "범례", "type": "legend", "legend": "symbols", "scale": 100, "style": "shaded"}) is not None   # 범례 뷰에는 키가 없다
    assert K.row_params_error("vtemplate", {"name": "t", "style": "shaded"}) is None
    assert K.row_params_error("vtemplate", {"name": "t", "style": "hidden"}) is not None


# ---------------------------------------------------------------- 3. 와이어프레임
def test_3_와이어프레임_입면은_숨은_선을_더하고_면_채움이_없다(pv):
    g0 = graph(pv)
    base_lines = g0.q(D.view_lines, VE)
    hid = g0.q(D.view_hidden_lines, VE)
    assert hid and len(base_lines) == 7
    style(pv, VE, "wireframe")
    svg, r = export(pv, VE)
    assert r["segments"] == len(base_lines) + len(hid) == 12 and r["fills"] == 0 and r["digest"] != "cb6f2da96d572aa2"
    s = svg.decode("utf-8")
    m = re.search(r'<g id="lines-hid" stroke="#000000" stroke-width="0.18" stroke-linecap="round" stroke-dasharray="2.4 1.2" fill="none">(.*?)</g>', s, re.S)
    assert m and len(re.findall(r"<line ", m.group(1))) == len(hid) == 5                                  # 숨은 선이 파선으로 나온다(문설주 등)
    assert 'id="shade"' not in s
    # 보이는 선은 그대로다: 숨은 선 그룹을 빼면 기본 SVG 에서 채움(없음)만 같다
    style(pv, VE, "hidden")
    assert export(pv, VE)[0].decode("utf-8") == s.replace(m.group(0) + "\n", "")


def test_3_와이어프레임_평면은_숨은_선이_없어_면_채움만_빠진다(pv):
    base = export(pv, F.V1)
    style(pv, F.V1, "wireframe")
    svg, r = export(pv, F.V1)
    assert r["segments"] == base[1]["segments"] == 36 and r["fills"] == 0 and base[1]["fills"] == 5 and r["digest"] == base[1]["digest"]
    assert b'id="fills"' in base[0] and b'id="fills"' not in svg and b"lines-hid" not in svg


def test_3_와이어프레임_단면과_PDF_DXF_시트에도_숨은_선이_따른다(pv):
    n_hid = len(graph(pv).q(D.view_hidden_lines, VS_))
    style(pv, VS_, "wireframe")
    style(pv, VE, "wireframe")
    svg, r = export(pv, VS_)
    assert r["fills"] == 0 and r["segments"] == 10 + n_hid
    pdf, _ = export(pv, VE, "pdf")
    assert b"[" in pdf and pdf != (style(pv, VE, "hidden") and export(pv, VE, "pdf")[0])                  # 파선 명령이 있고 기본 PDF 와 다르다
    style(pv, VE, "wireframe")
    dxf, _ = export(pv, VE, "dxf")
    assert dxf != (style(pv, VE, "hidden") and export(pv, VE, "dxf")[0])
    style(pv, VE, "wireframe")
    s = sheet(pv, [VE]).decode("utf-8")                                                                  # 시트도 숨은 선 그룹을 쓴다(profile.hidden_lines 를 주지 않아도)
    assert '<g id="hidden-lines" data-count="5">' in s and 'stroke-dasharray="2.4 1.2"' in s
    style(pv, VE, "hidden")
    plain = sheet(pv, [VE]).decode("utf-8")
    assert "hidden-lines" not in plain
    assert sheet(pv, [VE], profile={"hidden_lines": True}).decode("utf-8") == s                          # 스타일 없이 프로파일로 켠 것과 같은 출력(이미 있던 숨은 선 규칙 그대로)


# ---------------------------------------------------------------- 4. 음영
def shade_of(pv, vid, consistent=False):
    return graph(pv).q(VS.shade_items, vid, consistent)


def test_4_음영_입면은_앞면을_먼_것부터_요소_색으로_칠한다(pv):
    style(pv, VE, "shaded")
    sh = shade_of(pv, VE)
    svg, r = export(pv, VE)
    assert r["shade"] == len(sh) == 7 and r["fills"] == 0 and r["segments"] == 7 and r["digest"] == "cb6f2da96d572aa2"   # 선은 기본과 같고 면 7개를 칠한다
    s = svg.decode("utf-8")
    m = re.search(r'<g id="shade" stroke="none">(.*?)</g>', s, re.S)
    polys = re.findall(r'<polygon fill="(#[0-9a-f]{6})" points="([^"]+)"/>', m.group(1))
    assert len(polys) == 7 and {c for c, _ in polys} == {VS.CAT_COLOR["wall"]}                            # 벽은 범주 색(재료 Concrete 는 기본 재료 표에 없다)
    assert 'id="fills"' not in s and s.index('id="shade"') < s.index('id="lines-proj"')                    # 면이 선 아래에 깔린다
    # 앞뒤 순서: 먼 면이 먼저 칠해진다. 남측 입면에서 W1(남벽) 쪽이 가깝고 W3(북벽)이 멀다
    g = graph(pv)
    depth = {}
    for e in g.q(D.scope_walls, VE):
        for z0, z1, poly in g.q(D.vpieces, VE, e):
            depth.setdefault(e, []).append(min(p[1] for p in poly))
    assert depth[F.W1][0] < depth[F.W3][0]
    far_first = sorted(depth, key=lambda e: -min(depth[e]))
    assert far_first[0] != F.W1 and far_first[-1] == F.W1
    # 면은 개구부를 비운다: 가까운 벽 면이 문 높이 아래 구간을 덮지 않는다(면 수 = 벽 띠 수)
    assert len(sh) == sum(len(g.q(VS._element_faces, VE, D.vpieces, e)) for e in g.q(D.scope_walls, VE))


def test_4_음영_평면과_단면은_절단면_채움을_요소_색으로_칠하고_입면은_절단면이_없다(pv):
    style(pv, F.V1, "shaded")
    style(pv, VS_, "shaded")
    svg, r = export(pv, F.V1)
    assert r["shade"] == 5 == len(graph(pv).q(D.view_fills, F.V1)) and r["fills"] == 0 and r["segments"] == 36   # 평면: 이전 회색 채움 5개가 요소 색 5개로
    sh = shade_of(pv, F.V1)
    assert {c for c, _ in sh} == {VS.CAT_COLOR["wall"]}
    _, r = export(pv, VS_)
    g = graph(pv)
    cut = len(g.q(D.view_fills, VS_))
    faces = len(shade_of(pv, VS_)) - cut
    assert r["shade"] == cut + faces and cut == 1 and faces > 0                                           # 단면: 앞면이 먼저, 절단면이 맨 위
    last = shade_of(pv, VS_)[-cut:]
    assert [p for _, p in last] == [tuple((round(a, 3), round(b, 3)) for a, b in p) for p in g.q(D.view_fills, VS_)]


def test_4_음영은_범례에는_면이_없다(pv):
    ok(pv.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))
    assert shade_of(pv, F.VL1) == ()


def test_4_색_우선순위_재정의_색_재료_정의_기본_재료_표_범주_색_회색(pv):
    style(pv, VE, "shaded")
    wall = VS.CAT_COLOR["wall"]
    assert {c for c, _ in shade_of(pv, VE)} == {wall}                                                    # 범주 색(Concrete 는 기본 재료 표에 없다)
    ok(pv.run("material.set", {"id": F.W1, "name": "Brick"}))                                            # 기본 재료 표(벽돌)
    cols = {c for c, _ in shade_of(pv, VE)}
    assert "#a85640" in cols and wall in cols
    ok(pv.run("material.define", {"name": "Brick", "color": [10, 20, 30]}))                              # 재료 외관 정의가 기본 재료 표보다 우선
    cols = {c for c, _ in shade_of(pv, VE)}
    assert "#0a141e" in cols and "#a85640" not in cols
    ok(pv.run("view.vg.set", {"id": VE, "category": "wall", "color": "#00ff00"}))                        # 가시성 재정의 색이 재료 정의보다 우선
    assert {c for c, _ in shade_of(pv, VE)} == {"#00ff00"}
    ok(pv.run("view.vg.set", {"id": VE, "category": "wall", "halftone": True}))                          # 하프톤이면 흰색 쪽으로 절반
    assert {c for c, _ in shade_of(pv, VE)} == {"#7fff7f"}
    ok(pv.run("view.filter.set", {"id": VE, "name": "남벽", "cats": ["wall"], "rules": [{"field": "name", "op": "eq", "value": pv.eng.st.el[F.W1]["params"].get("name", "?")}], "color": "#0000ff"}))
    assert {c for c, _ in shade_of(pv, VE)} == {"#7f7fff", "#7fff7f"}                                    # 필터가 범주 재정의 위에 걸린다(하프톤은 범주 것이 남는다)
    ok(pv.run("view.vg.set", {"id": VE, "category": "wall", "hidden": True}))                            # 숨긴 요소는 면도 칠하지 않는다
    assert shade_of(pv, VE) == ()
    # 고정 회색: 범주 색이 없는 종류(예: 알 수 없는 종류) 는 회색
    assert VS.CAT_COLOR.get("nothing", VS.GRAY) == "#cfcfcf"


def test_4_음영_면은_PDF와_DXF_시트에서도_같은_색으로_나온다(pv):
    style(pv, F.V1, "shaded")
    pdf, _ = export(pv, F.V1, "pdf")
    assert b"0.847 0.824 0.769 rg" in pdf                                                                  # #d8d2c4
    dxf, _ = export(pv, F.V1, "dxf")
    d = dxf.decode("utf-8", "replace")
    assert d.count("HATCH") >= 5 and str(0xD8D2C4) in d                                                    # 트루컬러 420 으로 색을 싣는다
    s = sheet(pv, [F.V1]).decode("utf-8")
    assert '<g id="shaded-faces" data-count="5">' in s and s.count('fill="#d8d2c4"') >= 5 and 'fill="#cfcfcf"' not in s
    png, _ = export(pv, F.V1, "png")
    assert png[:4] == b"\x89PNG"
    style(pv, F.V1, "hidden")
    assert 'id="shaded-faces"' not in sheet(pv, [F.V1]).decode("utf-8")


def test_4_일관된_색상은_재료_색을_쓰지_않고_범주_색만_쓰며_재정의_색은_따른다(pv):
    ok(pv.run("material.set", {"id": F.W1, "name": "Brick"}))
    ok(pv.run("material.define", {"name": "Brick", "color": [10, 20, 30]}))
    wall = VS.CAT_COLOR["wall"]
    style(pv, VE, "shaded")
    assert "#0a141e" in {c for c, _ in shade_of(pv, VE)}
    style(pv, VE, "consistent")
    sh = shade_of(pv, VE, True)
    assert {c for c, _ in sh} == {wall} and len(sh) == len(shade_of(pv, VE)) == 7                         # 면 수는 같고 색만 범주 색이다
    svg, r = export(pv, VE)
    assert r["shade"] == 7 and r["fills"] == 0 and r["digest"] == "cb6f2da96d572aa2" and svg.count(f'<polygon fill="{wall}"'.encode()) == 7
    ok(pv.run("view.vg.set", {"id": VE, "category": "wall", "color": "#00ff00"}))
    assert {c for c, _ in shade_of(pv, VE, True)} == {"#00ff00"}
    style(pv, F.V1, "consistent")
    _, r = export(pv, F.V1)
    assert r["shade"] == 5 and r["fills"] == 0 and r["segments"] == 36


# ---------------------------------------------------------------- 5. 템플릿·복제·종속 뷰
def test_5_템플릿_스타일이_뷰_자신의_값보다_우선하고_뷰에서는_고칠_수_없다(pv):
    style(pv, VE, "wireframe")
    ok(pv.run("view.template.create", {"id": F.VT1, "name": "T", "from_view": VE}))                      # 뷰에서 만들면 스타일도 복사한다
    assert pv.eng.st.el[F.VT1]["params"]["style"] == "wireframe"
    style(pv, VE, "shaded")
    ok(pv.run("view.template.apply", {"view": VE, "template": F.VT1}))                                    # 적용하면 뷰 자신의 값은 템플릿이 덮는다
    assert "style" not in pv.eng.st.el[VE]["params"]
    g = ok(pv.run("view.style.get", {"id": VE}))
    assert g["style"] == "wireframe" and g["source"] == "template" and g["template"] == F.VT1 and g["own"] == "hidden"
    assert ok(pv.run("view.style.get", {"id": F.VT1}))["views"] == [VE]
    assert graph(pv).q(VS.view_style, VE) == "wireframe"
    assert export(pv, VE)[1]["fills"] == 0 and export(pv, VE)[1]["segments"] == 12
    err(pv.run("view.style.set", {"id": VE, "style": "shaded"}))                                         # 템플릿을 따르는 뷰는 뷰에서 고치지 못한다(가시성·필터와 같은 규칙)
    style(pv, F.VT1, "shaded")                                                                           # 템플릿을 고치면 따르는 뷰가 따라간다
    assert graph(pv).q(VS.view_style, VE) == "shaded" and export(pv, VE)[1]["shade"] == 7
    style(pv, F.VT1, "hidden")
    assert "style" not in pv.eng.st.el[F.VT1]["params"] and graph(pv).q(VS.view_style, VE) == "hidden"


def test_5_템플릿을_떼거나_지우면_그때의_스타일을_뷰에_복사한다(pv):
    ok(pv.run("view.template.create", {"id": F.VT1, "name": "T"}))
    style(pv, F.VT1, "shaded")
    ok(pv.run("view.template.apply", {"view": VE, "template": F.VT1}))
    ok(pv.run("view.template.apply", {"view": VE, "template": None}))                                    # 떼기: 지금 스타일이 뷰에 남는다(도면이 갑자기 바뀌지 않는다)
    assert pv.eng.st.el[VE]["params"]["style"] == "shaded" and "template" not in pv.eng.st.el[VE]["params"]
    ok(pv.run("view.template.apply", {"view": VS_, "template": F.VT1}))
    style(pv, F.VT1, "wireframe")
    ok(pv.run("view.template.delete", {"id": F.VT1}))                                                    # 지우기: 따르던 뷰에 복사
    assert pv.eng.st.el[VS_]["params"]["style"] == "wireframe" and "template" not in pv.eng.st.el[VS_]["params"]
    # 템플릿에 스타일이 없으면 뷰 자신의 값은 무시되고 hidden (가시성·필터와 같은 규칙)
    style(pv, F.V1, "shaded")
    ok(pv.run("view.template.create", {"id": F.VT1, "name": "T2"}))
    ok(pv.run("view.template.apply", {"view": F.V1, "template": F.VT1}))
    assert "style" not in pv.eng.st.el[F.V1]["params"] and graph(pv).q(VS.view_style, F.V1) == "hidden"


def test_5_복제와_종속_뷰는_스타일을_따른다(pv):
    style(pv, F.V1, "shaded")
    d = ok(pv.run("view.duplicate", {"id": F.V1}))["id"]
    assert pv.eng.st.el[d]["params"]["style"] == "shaded"                                                 # 복제는 설정을 그대로 가진다
    dep = ok(pv.run("view.duplicate", {"id": F.V1, "mode": "dependent", "new_id": VD_, "crop": [0, 0, 3000, 2000]}))["id"]
    assert pv.eng.st.el[dep]["params"]["style"] == "shaded"
    style(pv, F.V1, "wireframe")                                                                          # 부모를 고치면 종속 뷰 복사본도 맞춘다
    assert pv.eng.st.el[dep]["params"]["style"] == "wireframe"
    err(pv.run("view.style.set", {"id": dep, "style": "hidden"}))                                         # 종속 뷰는 부모에서 고친다
    style(pv, F.V1, "hidden")
    assert "style" not in pv.eng.st.el[dep]["params"]
    ok(pv.run("view.dependent.detach", {"id": dep}))
    assert ok(pv.run("view.style.set", {"id": dep, "style": "shaded"}))["changed"]                       # 독립 뷰로 굳히면 자기 값을 가진다


# ---------------------------------------------------------------- 6. 저장·IFC·병합
def test_6_저장하고_다시_열어도_스타일이_이어진다(tmp_path):
    s = kit.Session(tmp_path / "b.dobim")
    try:
        for n, a in F.SCRIPT:
            ok(s.run(n, a))
        ok(s.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}))
        style(s, VE, "shaded")
        h = hashes(s)
    finally:
        s.close()
    s = kit.Session(tmp_path / "b.dobim", create=False)
    try:
        assert hashes(s) == h and ok(s.run("view.style.get", {"id": VE}))["style"] == "shaded"
        assert ok(s.run("model.validate", {}))["errors"] == 0
    finally:
        s.close()


def _ifc_errors(f):
    import ifcopenshell.validate
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"] and "IfcSurfaceStyle" not in x["message"]]


def _defs(f, kind):
    return {p.Name: json.loads(p.NominalValue.wrappedValue) for p in f.by_type("IfcPropertySingleValue") if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str)
            and p.NominalValue.wrappedValue.startswith('{"check"') and json.loads(p.NominalValue.wrappedValue).get("kind") == kind}


def test_6_기본으로_돌리면_해시와_IFC_바이트가_처음과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}))
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        ok(b.run("view.style.set", {"id": VE, "style": "shaded"}))
        assert b.hashes() != h0
        ok(b.run("view.style.set", {"id": VE, "style": "wireframe"}))
        ok(b.run("view.style.set", {"id": VE, "style": "hidden"}))                                        # 기본으로 직접 돌린다
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"}
        assert b.export("t1.ifc").read_bytes() == out0                                                    # 저장·IFC 바이트가 처음과 같다
    finally:
        b.close()


def test_6_IFC는_정의로_왕복한다_IFC4_IFC2X3_검증_오류_0(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}))
        ok(b.run("view.template.create", {"id": F.VT1, "name": "T", "scale": 100}))
        f0 = ifcopenshell.open(str(b.export("t0.ifc")))
        d0 = _defs(f0, "view")[VE]["params"]
        assert "style" not in d0                                                                          # 설정하지 않은 뷰의 정의에는 키가 없다
        ok(b.run("view.style.set", {"id": VE, "style": "shaded"}))
        ok(b.run("view.style.set", {"id": F.VT1, "style": "wireframe"}))
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        assert _defs(f, "view")[VE]["params"] == dict(d0, style="shaded") and _defs(f, "vtemplate")[F.VT1]["params"]["style"] == "wireframe"
        assert _ifc_errors(f) == []                                                                       # IFC4 검증 오류 0
        r3 = b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"})
        assert b.run("ifc.export", {"path": "x1.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])["ok"]
        fx = ifcopenshell.open(str(tmp_path / "x1.ifc"))
        assert _ifc_errors(fx) == [] and _defs(fx, "view")[VE]["params"]["style"] == "shaded"            # IFC2X3 검증 오류 0
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert ok(b.run("view.style.get", {"id": VE}, project="imp.dobim"))["style"] == "shaded"
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()                           # 가져와 다시 내보내도 바이트가 같다
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_6_정의_검사_범위를_벗어난_값과_변조는_되살리지_않는다():
    good = {"name": "v", "type": "elevation", "dir": "S", "scale": 100, "style": "shaded"}

    def parse(p, eid=VE, kind="view", fam="view.basic"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good
    for bad in ("hidden", "realistic", 3, None, ["shaded"]):
        with pytest.raises(ValueError):
            parse(dict(good, style=bad))
    assert parse({"name": "t", "style": "wireframe"}, eid=F.VT1, kind="vtemplate", fam="view.template")["params"]["style"] == "wireframe"
    t = VD.def_text(VE, {"kind": "view", "family_id": "view.basic", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(VE, t.replace('"style":"shaded"', '"style":"wireframe"'))                          # 변조(check 불일치)


def test_6_병합은_같은_뷰를_양쪽이_다르게_고치면_충돌이고_한쪽만_고치면_받아들인다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("view.create", {"id": VE, "name": "남측 입면", "type": "elevation", "dir": "S"}, project="anc.dobim"))
    finally:
        b.close()
    for n in ("a.dobim", "b.dobim", "c.dobim", "d.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("view.style.set", {"id": VE, "style": "shaded"}, project="a.dobim"))                    # 양쪽이 각자 다른 스타일을 건다
        ok(b.run("view.style.set", {"id": VE, "style": "wireframe"}, project="b.dobim"))
        prev = b.run("merge.preview", {"other": "b.dobim"}, project="a.dobim")
        assert prev["ok"] and VE in json.dumps(prev["result"]), prev                                      # 같은 뷰의 같은 필드라 충돌로 나온다
        ok(b.run("view.style.set", {"id": VE, "style": "shaded"}, project="c.dobim"))                    # 한쪽만 고쳤다
        prev = b.run("merge.preview", {"other": "c.dobim"}, project="d.dobim")
        assert prev["ok"], prev
        assert b.run("merge.apply", {"other": "c.dobim"}, project="d.dobim")["ok"]
        assert ok(b.run("view.style.get", {"id": VE}, project="d.dobim"))["style"] == "shaded"
    finally:
        b.close()


# ---------------------------------------------------------------- 7. 증분 == 전체, 하위호환, 스키마
def test_7_증분_그래프와_전체_계산이_같다(pv):
    def check():
        g, rg = graph(pv), ref(pv)
        for v in (F.V1, VE, VS_):
            assert g.q(VS.view_style, v) == rg.q(VS.view_style, v)
            assert g.q(VS.shade_items, v) == rg.q(VS.shade_items, v), v
    for v in (F.V1, VE, VS_):
        style(pv, v, "shaded")
    check()
    ok(pv.run("material.set", {"id": F.W1, "name": "Brick"}))
    check()
    ok(pv.run("material.define", {"name": "Brick", "color": [10, 20, 30]}))
    check()
    ok(pv.run("wall.move", {"id": F.W1, "dx": 0, "dy": 300}))
    check()
    ok(pv.run("view.vg.set", {"id": VE, "category": "wall", "color": "#112233"}))
    check()
    style(pv, VE, "wireframe")
    check()
    assert pv.run("history.undo", {})["ok"]
    check()
    ok(pv.run("door.place", {"host": F.W3, "offset": 5000, "width": 700, "height": 2000}))
    check()


def test_7_스타일을_쓰지_않은_뷰는_켰다_꺼도_출력이_바이트까지_같다(pv):
    views = [F.V1, VE, VS_]
    a = {(v, ext): export(pv, v, ext)[0] for v in views for ext in ("svg", "pdf", "dxf")}
    sa = {ext: sheet(pv, views, ext, name="a") for ext in ("svg", "pdf")}
    for v in views:
        for sty in ("wireframe", "shaded", "consistent", "hidden"):
            style(pv, v, sty)
    assert {(v, ext): export(pv, v, ext)[0] for v in views for ext in ("svg", "pdf", "dxf")} == a
    assert {ext: sheet(pv, views, ext, name="b") for ext in ("svg", "pdf")} == sa
    assert sheet(pv, views, profile={"hidden_lines": True}) == sheet(pv, views, name="h2", profile={"hidden_lines": True})


def test_7_다른_뷰는_영향이_없고_모델_값은_그대로다(pv):
    before = {k: json.dumps(v, sort_keys=True) for k, v in pv.eng.st.el.items() if k not in (VE,)}
    base_ve = export(pv, VE)[0]
    style(pv, VE, "shaded")
    assert export(pv, F.V1)[0] == export(pv, F.V1, name="o2")[0]
    assert {k: json.dumps(v, sort_keys=True) for k, v in pv.eng.st.el.items() if k not in (VE,)} == before   # 뷰 한 행 말고는 요소 행이 바이트까지 같다
    assert export(pv, VE)[0] != base_ve
    ln = ok(pv.run("view.linework", {"id": VE}))
    assert ln["summary"]["digest"] == "cb6f2da96d572aa2"                                                  # view.linework 은 스타일과 무관(모델 선분)


def test_7_명령_스키마와_예시(pv):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("view.style.get", "query", "read"), ("view.style.set", "mutation", "write")):
        assert n in reg and reg[n].examples and reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "view.style"
    sch = json.dumps(reg["view.style.set"].args_model.model_json_schema())
    assert all(f'"{x}"' in sch for x in ("hidden", "wireframe", "shaded", "consistent"))
    for ex in reg["view.style.set"].examples:
        assert ok(pv.run("view.style.set", dict(ex, id=VE)))["style"] == ex["style"]
    assert ok(pv.run("commands.describe", {"name": "view.style.set"}))["name"] == "view.style.set"
    assert "view.style.get" in {c["name"] for c in ok(pv.run("commands.list", {"group": "view.style"}))["items"]} if "commands.list" in registry.load() else True
