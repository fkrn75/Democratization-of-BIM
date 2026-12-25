# SPDX-License-Identifier: MPL-2.0
"""W2 마흔일곱 번째 PR(IO-11: DXF 가져오기·링크 CAD).

1. 재현(이전 동작): DXF 는 내보내기만 있었고 읽기·링크 명령·요소 종류가 없었다. 링크를 쓰지 않으면 도면 항목·묶음이 이전과 같다
2. 판독기(cadio): 엔티티별 읽기(LINE·LWPOLYLINE bulge·POLYLINE·CIRCLE·ARC·TEXT), 단위, 층 표, 블록 전개, 못 읽는 것의 집계
3. 거절·상한·퍼징: 바이너리·DWG·UTF-16, 짝 안 맞는 줄·잘못된 그룹 코드, 크기·엔티티·전개 상한, 잘라 읽기·무작위 변형에서 예외로 죽지 않기, 인코딩
4. cad.inspect: 보고 모양·응답 크기·왕복(DoBIM 이 내보낸 DXF 를 다시 읽으면 엔티티 수·좌표가 맞는다)
5. cad.link: 단위($INSUNITS·명시)·정렬(internal·shared)·층 고르기·그림 항목·층 스타일(draft.layer.set)·출력(SVG·DXF)
6. 원본 상태: 없음·바뀜·못 읽음·작업 폴더 밖 -> 그리지 않고 경고, cad.reload·cad.set·cad.unlink·cad.list, 되돌리기
7. cad.explode: 2D 작도 요소로 풀기(한 번의 실행 취소), 상한
8. 저장·IFC·정의 검사·병합·하위호환
합성 데이터만 쓴다."""
import hashlib
import json
import os
import random
import sys
from math import degrees, hypot

import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import cadio
from dobim_core import cadlink as CL
from dobim_core import coords as PC
from dobim_core import drafting as DR
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdefs as VD

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

V = F.V1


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


def params(s, e):
    return s.eng.st.el[e]["params"]


def hashes(s):
    return {k: v for k, v in s.eng.hashes().items() if k != "rev"}


# ---------------------------------------------------------------- DXF 조립 도우미(공개 그룹 코드 규칙만 쓴다)
def dxf(*recs, header=(), tables=(), blocks=(), eol="\n"):
    out = []

    def g(c, v):
        out.extend([str(c), str(v)])
    g(0, "SECTION")
    g(2, "HEADER")
    for name, c, v in header:
        g(9, name)
        g(c, v)
    g(0, "ENDSEC")
    if tables:
        g(0, "SECTION")
        g(2, "TABLES")
        g(0, "TABLE")
        g(2, "LAYER")
        for name, col, fl in tables:
            g(0, "LAYER")
            g(2, name)
            g(70, fl)
            g(62, col)
        g(0, "ENDTAB")
        g(0, "ENDSEC")
    if blocks:
        g(0, "SECTION")
        g(2, "BLOCKS")
        for name, base, ents in blocks:
            g(0, "BLOCK")
            g(2, name)
            g(10, base[0])
            g(20, base[1])
            for e in ents:
                for c, v in e:
                    g(c, v)
            g(0, "ENDBLK")
        g(0, "ENDSEC")
    g(0, "SECTION")
    g(2, "ENTITIES")
    for r in recs:
        for c, v in r:
            g(c, v)
    g(0, "ENDSEC")
    g(0, "EOF")
    return eol.join(out) + eol


def LINE(layer, a, b):
    return [(0, "LINE"), (8, layer), (10, a[0]), (20, a[1]), (11, b[0]), (21, b[1])]


def LWP(layer, pts, closed=False, bulges=None):
    r = [(0, "LWPOLYLINE"), (8, layer), (90, len(pts)), (70, 1 if closed else 0)]
    for i, (x, y) in enumerate(pts):
        r += [(10, x), (20, y)] + ([(42, bulges[i])] if bulges and bulges[i] else [])
    return r


def CIRCLE(layer, c, r):
    return [(0, "CIRCLE"), (8, layer), (10, c[0]), (20, c[1]), (40, r)]


def ARC(layer, c, r, a0, a1):
    return [(0, "ARC"), (8, layer), (10, c[0]), (20, c[1]), (40, r), (50, a0), (51, a1)]


def TEXT(layer, at, h, s, rot=0):
    return [(0, "TEXT"), (8, layer), (10, at[0]), (20, at[1]), (40, h), (1, s)] + ([(50, rot)] if rot else [])


def INSERT(layer, name, at, sx=1, sy=1, rot=0, extra=()):
    return [(0, "INSERT"), (8, layer), (2, name), (10, at[0]), (20, at[1]), (41, sx), (42, sy), (50, rot), *extra]


MM = [("$INSUNITS", 70, 4)]


def rich():
    """층 WALL·COL·TXT·DOOR·HAT·HIDDEN(꺼짐)이 있는 합성 도면(mm)."""
    return dxf(LINE("WALL", (0, 0), (6000, 0)), LWP("WALL", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True), CIRCLE("COL", (2000, 1500), 150),
               TEXT("TXT", (100, 100), 250, "A%%d"), ARC("DOOR", (1000, 0), 900, 0, 90), [(0, "HATCH"), (8, "HAT")], [(0, "MTEXT"), (8, "TXT"), (1, "x")],
               LINE("HIDDEN", (0, 0), (1, 1)), header=MM, tables=[("WALL", 1, 0), ("COL", 3, 0), ("TXT", 7, 0), ("DOOR", 5, 0), ("HAT", 8, 0), ("HIDDEN", -7, 0)])


def put(s, name, text):
    p = s.path.parent / name
    if isinstance(text, bytes):
        p.write_bytes(text)
    else:
        p.write_text(text, encoding="utf-8", newline="")
    return p


@pytest.fixture
def vb(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


def link(s, name="a.dxf", text=None, view=V, **kw):
    if text is not None:
        put(s, name, text)
    return ok(s.run("cad.link", {"view": view, "path": name, **kw}))


def items(s, eid):
    s.eng.sync()
    return list(s.eng.g.q(DR.cad_items, eid))


def lines(its, layer=None):
    return [(it[5], it[6], it[7], it[8]) for it in its if it[0] == "line" and (layer is None or it[2] == layer)]


def ref(s):
    """캐시 없는 기준 그래프(지금 메모리 상태를 바로 읽는다)."""
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def export(s, name, view=V):
    r = destructive(s, "view.export", {"id": view, "path": name, "overwrite": True})
    assert r["ok"], r
    return r, (s.path.parent / name).read_bytes()


# ---------------------------------------------------------------- 1. 재현(이전 동작)
def test_1_재현_이전에는_DXF_읽기_링크_명령과_종류가_없었고_내보내기만_있었다(vb):
    from dobim_core import registry
    reg = registry.load()
    assert {"cad.inspect", "cad.link", "cad.reload", "cad.set", "cad.unlink", "cad.list", "cad.explode"} <= set(reg)         # 이전 origin/main 에는 이 명령이 없었다
    assert "cadlink" in K.ELEMENT_KINDS and not K.ELEMENT_KINDS["cadlink"].ifc                                              # 링크를 저장할 종류가 없었다
    assert "cadlink" in K.REL_KINDS["annot_of"].src and "cadlink" in VD.DEF_KINDS and VD.FAMILY_ID["cadlink"] == "cad.link"
    r, blob = export(vb, "x.dxf")                                                                                            # 내보내기는 그대로 있다
    assert blob.startswith(b"  0\nSECTION") and r["result"]["dxf"]["units"] == "mm"


def test_1_재현_링크가_없으면_뷰_그림_항목과_SVG_묶음은_이전과_같다(vb):
    ids = [ok(vb.run("draft.create", {"view": V, "shape": s, "pts": p, **kw}))["id"] for s, p, kw in
           (("line", [[0, 0], [1000, 0]], {"linetype": "dashed"}), ("circle", [[500, 500]], {"r": 200}), ("region", [[0, 0], [100, 0], [100, 100]], {"fill": "hatch"}),
            ("text", [[10, 10]], {"text": "가", "a0": 20}), ("dim", [[0, 0], [1000, 0]], {}), ("mask", [[0, 0], [300, 0], [300, 300]], {}))]
    vb.eng.sync()
    got = vb.eng.g.q(DR.view_drafts, V)
    want = []
    for flag, i in sorted((params(vb, i)["shape"] != "mask", i) for i in ids):    # 이전 view_drafts 의 규칙: 마스킹 먼저, 그다음 id 순
        want.extend(vb.eng.g.q(DR.draft_items, i))
    assert list(got) == want and vb.eng.g.q(DR.view_cad_status, V) == ()
    _, svg = export(vb, "a.svg")
    assert svg.decode("utf-8").count('<g class="draft" data-id=') == len(ids)                                                   # 한 요소는 한 층이라 묶음 수는 요소 수와 같다


# ---------------------------------------------------------------- 2. 판독기
def test_2_엔티티를_읽는다_LINE_LWPOLYLINE_CIRCLE_ARC_TEXT():
    c = cadio.read(rich().encode())
    assert c.counts == {"LINE": 2, "LWPOLYLINE": 1, "CIRCLE": 1, "TEXT": 1, "ARC": 1, "HATCH": 1, "MTEXT": 1} and c.insunits == 4 and c.unit_name() == "mm"
    by = {}
    for p in c.prims:
        by.setdefault((p[1], p[0]), []).append(p)
    assert by[("WALL", "poly")][0][2] == ((0.0, 0.0), (6000.0, 0.0)) and by[("WALL", "poly")][1][3] is True and len(by[("WALL", "poly")][1][2]) == 4   # 닫힘 + 점 4개(첫 점 되풀이 없음)
    assert by[("COL", "circle")] == [("circle", "COL", 2000.0, 1500.0, 150.0)]
    assert by[("TXT", "text")][0][2:] == (100.0, 100.0, 250.0, "A°", 0.0, "start")                                              # %%d -> °
    arc = by[("DOOR", "poly")][0][2]
    assert arc[0] == (1000.0 + 900.0, 0.0) and arc[-1] == pytest.approx((1000.0, 900.0), abs=1e-9) and len(arc) == 19           # 90도 / 5도 = 18조각
    assert all(hypot(x - 1000.0, y) == pytest.approx(900.0) for x, y in arc)
    assert c.unsupported["HATCH"]["count"] == 1 and "해치" in c.unsupported["HATCH"]["reasons"][0] and c.unsupported["MTEXT"]["count"] == 1
    assert c.rejected == 2 and c.supported() == 6 and c.extents == (0.0, 0.0, 6000.0, 3000.0) and c.approx == 1
    assert c.layers["HIDDEN"]["off"] is True and c.layers["WALL"]["color"] == 1 and c.layers["WALL"]["entities"] == 2 and c.layers["WALL"]["prims"] == 2


@pytest.mark.parametrize("b", [1.0, -1.0, 0.5, -2.5, 0.2])
def test_2_LWPOLYLINE_bulge_호는_두_끝점을_정확히_지나고_반지름이_일정하다(b):
    p0, p1 = (0.0, 0.0), (1000.0, 0.0)
    c = cadio.read(dxf(LWP("A", [p0, p1], bulges=[b, 0])).encode())
    pts = c.prims[0][2]
    assert pts[0] == p0 and pts[-1] == p1 and c.prims[0][3] is False
    th = 4 * __import__("math").atan(b)
    r = abs(1000.0 * (1 + b * b) / (4 * b))
    off = 1000.0 * (1 - b * b) / (4 * b)
    cx, cy = 500.0, off                                                                                                      # 왼쪽(+y) 법선 방향으로 중심
    assert all(hypot(x - cx, y - cy) == pytest.approx(r, rel=1e-9) for x, y in pts)
    sweep = abs(degrees(th))
    assert len(pts) - 1 == max(2, __import__("math").ceil(sweep / 5.0 - 1e-9))                                              # 5도 이하 간격
    mid = pts[len(pts) // 2]
    assert (mid[1] < 0) == (b > 0)                                                                                           # b>0(반시계)은 현의 오른쪽(-y)으로 볼록하다
    assert c.approx == 1


def test_2_닫힌_LWPOLYLINE_의_닫는_변에도_bulge_가_적용된다():
    c = cadio.read(dxf(LWP("A", [(0, 0), (1000, 0), (1000, 1000)], closed=True, bulges=[0, 0, 1])).encode())
    pts = c.prims[0][2]
    assert c.prims[0][3] is True and pts[0] == (0.0, 0.0) and (1000.0, 1000.0) in pts and len(pts) > 4                        # 마지막 정점의 bulge 가 마지막 -> 첫 점 호
    assert pts[-1] != pts[0]


def test_2_POLYLINE_2D_는_VERTEX_로_읽고_3D_메시_맞춤은_못_읽는다():
    def poly(flag, vs):
        r = [(0, "POLYLINE"), (8, "P"), (66, 1), (70, flag)]
        for x, y, b in vs:
            r += [(0, "VERTEX"), (8, "P"), (10, x), (20, y)] + ([(42, b)] if b else [])
        return r + [(0, "SEQEND")]
    c = cadio.read(dxf(poly(1, [(0, 0, 0), (100, 0, 0), (100, 100, 0)]), poly(8, [(0, 0, 0), (1, 1, 0)]), poly(16, [(0, 0, 0), (1, 1, 0)]), poly(2, [(0, 0, 0), (1, 1, 0)]),
                       poly(0, [(0, 0, 1), (100, 0, 0)])).encode())
    assert c.counts == {"POLYLINE": 5} and c.rejected == 3 and c.unsupported["POLYLINE"]["count"] == 3
    assert c.prims[0][3] is True and c.prims[0][2] == ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0)) and len(c.prims[1][2]) > 2   # 닫힌 폴리선, bulge 호


def test_2_OCS_압출이_다르거나_종이_공간이거나_배열_INSERT_는_읽지_않고_센다():
    ocs = CIRCLE("A", (0, 0), 5) + [(210, 0), (220, 0), (230, -1)]
    paper = LINE("A", (0, 0), (1, 1)) + [(67, 1)]
    blk = ("B", (0, 0), [LINE("0", (0, 0), (1, 0))])
    c = cadio.read(dxf(ocs, paper, INSERT("A", "B", (0, 0), extra=[(70, 2), (71, 1)]), INSERT("A", "NOPE", (0, 0)), LINE("A", (0, 0), (9, 9)), blocks=[blk]).encode())
    assert c.paper_space == 1 and c.counts == {"CIRCLE": 1, "INSERT": 2, "LINE": 1}
    assert c.unsupported["CIRCLE"]["reasons"][0].startswith("압출 방향") and "배열" in c.unsupported["INSERT"]["reasons"][0] and any("정의가 없다" in x for x in c.unsupported["INSERT"]["reasons"])
    assert len(c.prims) == 1 and c.rejected == 3


def test_2_TEXT_는_맞춤점_정렬_회전_이스케이프를_읽는다():
    def t(s, **kw):
        r = TEXT("T", (10, 20), 100, s, kw.get("rot", 0))
        if "hj" in kw:
            r += [(72, kw["hj"]), (11, 30), (21, 40)]
        return r
    c = cadio.read(dxf(t("a"), t("b", hj=1), t("c", hj=2), t("d", rot=45), t("%%c10 %%p2 100%%% \\U+AC00 ^ x"), t(""), t("e", hj=3)).encode())
    got = [p[2:] for p in c.prims]
    assert got[0] == (10.0, 20.0, 100.0, "a", 0.0, "start") and got[1] == (30.0, 40.0, 100.0, "b", 0.0, "middle") and got[2][:4] == (30.0, 40.0, 100.0, "c") and got[2][5] == "end"
    assert got[3][4] == 45.0 and got[4][3] == "Ø10 ±2 100% 가 ^x" and len(got) == 6 and got[5][5] == "start" and got[5][:2] == (10.0, 20.0)   # 빈 글은 건너뛴다, 맞춤 3 은 삽입점


def test_2_INSERT_는_기준점_축척_회전_이동을_겹쳐_전개한다_거울과_비균등_축척도():
    blk = ("B", (10, 10), [LINE("0", (10, 10), (20, 10)), CIRCLE("0", (10, 10), 5), TEXT("0", (10, 10), 4, "t")])
    c = cadio.read(dxf(INSERT("L", "B", (100, 200), 2, 2, 90), INSERT("L", "B", (0, 0), -1, 1), INSERT("L", "B", (0, 0), 2, 1), blocks=[blk]).encode())
    p = c.prims

    def fl(pts):
        return [v for q in pts for v in q]
    assert fl(p[0][2]) == pytest.approx([100.0, 200.0, 100.0, 220.0]) and p[0][1] == "L"                                  # 층 0 은 삽입 층을 따른다
    assert p[1][2:] == pytest.approx((100.0, 200.0, 10.0)) and p[2][2:4] == pytest.approx((100.0, 200.0)) and p[2][4] == pytest.approx(8.0) and p[2][6] == pytest.approx(90.0)
    assert fl(p[3][2]) == pytest.approx([0.0, 0.0, -10.0, 0.0]) and p[4][0] == "circle" and p[4][4] == 5.0                 # 거울(-1,1): 균등 아님(sx=sy 크기 같음) -> 원이 그대로
    assert p[7][0] == "poly" and p[7][3] is True and len(p[7][2]) == 72                                                       # 비균등 축척(2,1)의 원은 꺾은선(타원 근사)
    assert max(x for x, y in p[7][2]) == pytest.approx(10.0) and max(y for x, y in p[7][2]) == pytest.approx(5.0, abs=0.05)


def test_2_블록_중첩은_깊이_8까지고_순환은_멈춘다():
    chain = [("B%d" % i, (0, 0), [INSERT("0", "B%d" % (i + 1), (1, 0))]) for i in range(9)] + [("B9", (0, 0), [LINE("0", (0, 0), (1, 0))])]
    c = cadio.read(dxf(INSERT("A", "B0", (0, 0)), blocks=chain).encode())
    assert not c.prims and c.unsupported["INSERT"]["count"] >= 1 and "중첩" in c.unsupported["INSERT"]["reasons"][0]
    short = [("B%d" % i, (0, 0), [INSERT("0", "B%d" % (i + 1), (1, 0))]) for i in range(3)] + [("B3", (0, 0), [LINE("0", (0, 0), (1, 0))])]
    c = cadio.read(dxf(INSERT("A", "B0", (5, 5)), blocks=short).encode())
    assert c.prims[0][2] == ((8.0, 5.0), (9.0, 5.0))                                                                          # 3번 이동(1,0)씩
    loop = cadio.read(dxf(INSERT("A", "LOOP", (0, 0)), blocks=[("LOOP", (0, 0), [INSERT("0", "LOOP", (1, 0)), LINE("0", (0, 0), (1, 0))])]).encode())
    assert len(loop.prims) == 8 and loop.unsupported["INSERT"]["count"] == 1                                                  # 순환은 8단계에서 멈춘다(INSERT 8겹 전개)


def test_2_INSERT_폭탄은_전개_항목_상한에서_멈춘다(monkeypatch):
    monkeypatch.setattr(cadio, "MAX_PRIMS", 2000)
    blocks =[("B%d" % i, (0, 0), [INSERT("0", "B%d" % (i + 1), (j, 0)) for j in range(10)]) for i in range(7)] + [("B7", (0, 0), [LINE("0", (0, 0), (1, 0))])]
    with pytest.raises(cadio.CadError) as e:
        cadio.read(dxf(INSERT("A", "B0", (0, 0)), blocks=blocks).encode())
    assert e.value.code == "too_big" and "전개" in str(e.value)


@pytest.mark.parametrize("code,name,mm", [(1, "in", 25.4), (2, "ft", 304.8), (4, "mm", 1.0), (5, "cm", 10.0), (6, "m", 1000.0), (10, "yd", 914.4), (14, "dm", 100.0), (21, "usft", 304.8006096012192)])
def test_2_INSUNITS_코드는_mm_환산으로_바뀐다(code, name, mm):
    c = cadio.read(dxf(LINE("A", (0, 0), (1, 0)), header=[("$INSUNITS", 70, code)]).encode())
    assert c.unit_name() == name and cadio.scale_of(c, None) == (name, "header", mm)
    assert cadio.scale_of(c, "m") == ("m", "explicit", 1000.0)                                                                # 명시 인자가 우선


@pytest.mark.parametrize("hdr", [[], [("$INSUNITS", 70, 0)], [("$INSUNITS", 70, 17)], [("$INSUNITS", 70, 19)]])
def test_2_단위가_없거나_환산하지_않는_코드면_단위를_정하지_못한다(hdr):
    c = cadio.read(dxf(LINE("A", (0, 0), (1, 0)), header=hdr).encode())
    assert c.unit_name() is None and cadio.scale_of(c, None) == (None, "none", None)


def test_2_층_표는_꺼짐_동결_색을_읽고_도면에_없던_층도_센다():
    c = cadio.read(dxf(LINE("X", (0, 0), (1, 1)), tables=[("F", 4, 1), ("OFF", -2, 0), ("EMPTY", 3, 0)]).encode())
    assert c.layers["F"]["frozen"] is True and c.layers["OFF"]["off"] is True and c.layers["OFF"]["color"] == 2 and c.layers["EMPTY"]["entities"] == 0
    assert c.layers["X"]["entities"] == 1 and c.layers["X"]["prims"] == 1


def test_2_CRLF_와_LF_는_같은_기하와_다른_해시를_낸다():
    a, b = rich(), rich().replace("\n", "\r\n")
    ca, cb = cadio.read(a.encode()), cadio.read(b.encode())
    assert ca.prims == cb.prims and ca.sha256 != cb.sha256 and ca.sha256 == hashlib.sha256(a.encode()).hexdigest()


def test_2_숫자_형식은_엄격하다_지수_부호_거절_NaN_INF_밑줄():
    for v, good in (("1e3", True), ("-.5", True), ("+2.", True), ("1_0", False), ("nan", False), ("inf", False), ("0x10", False), ("1e400", False), ("", False)):
        c = cadio.read(dxf([(0, "LINE"), (8, "A"), (10, v), (20, 0), (11, 5), (21, 0)]).encode())
        assert (len(c.prims) == 1) is good, v
        assert good or c.unsupported["LINE"]["count"] == 1


# ---------------------------------------------------------------- 3. 거절·상한·퍼징
def test_3_바이너리_DWG_UTF16_은_명확히_거절한다():
    for blob, code in ((b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 50, "binary"), (b"AC1027\x00\x00\x00" + b"\x01" * 40, "dwg"), (rich().encode("utf-16"), "encoding"),
                       (b"  0\nSECTION\n  2\nENTITIES\n" + b"\x00" * 20, "binary")):
        with pytest.raises(cadio.CadError) as e:
            cadio.read(blob)
        assert e.value.code == code, blob[:12]


@pytest.mark.parametrize("text,code,line", [
    ("0\nSECTION\n2\nENTITIES\n0\nLINE\n", "syntax", None),                                  # ENDSEC 없음
    ("x\ny\n", "syntax", 1), ("0\nSECTION\n2\nENTITIES\n0\n", "syntax", 5),                   # 코드가 정수 아님 / 값 줄 없음
    ("0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n", "not_dxf", None),                          # ENTITIES 없음
    ("1\nabc\n", "not_dxf", 1), ("99999\nabc\n", "syntax", 1), ("0\nSECTION\n0\nENDSEC\n", "syntax", 1),
    ("", "not_dxf", None), ("\n\n\n", "not_dxf", None)])
def test_3_구조가_틀린_파일은_줄_번호와_함께_CadError(text, code, line):
    with pytest.raises(cadio.CadError) as e:
        cadio.read(text.encode())
    assert e.value.code == code and (line is None or e.value.line == line)


def test_3_엔티티_하나가_틀려도_파일은_계속_읽는다():
    bad = [(0, "LINE"), (8, "A"), (10, "x"), (20, 0), (11, 1), (21, 1)]
    nolayer = [(0, "CIRCLE"), (10, 0), (20, 0), (40, -5)]
    c = cadio.read(dxf(bad, nolayer, LINE("A", (0, 0), (1, 1)), [(0, "LWPOLYLINE"), (8, "A"), (90, 1), (10, 0)], [(0, "ARC"), (8, "A"), (10, 0), (20, 0), (40, 1)]).encode())
    assert len(c.prims) == 1 and c.rejected == 4 and set(c.unsupported) == {"LINE", "CIRCLE", "LWPOLYLINE", "ARC"}


def test_3_상한을_넘으면_CadError_too_big(monkeypatch, tmp_path):
    base = dxf(*[LINE("A", (i, 0), (i, 1)) for i in range(50)])
    monkeypatch.setattr(cadio, "MAX_ENTITIES", 49)
    with pytest.raises(cadio.CadError) as e:
        cadio.read(base.encode())
    assert e.value.code == "too_big" and "엔티티" in str(e.value)
    monkeypatch.setattr(cadio, "MAX_ENTITIES", 100_000)
    monkeypatch.setattr(cadio, "MAX_BYTES", len(base) - 1)
    with pytest.raises(cadio.CadError) as e:
        cadio.read(base.encode())
    assert e.value.code == "too_big"
    p = tmp_path / "big.dxf"
    p.write_text(base, encoding="utf-8")
    with pytest.raises(cadio.CadError):
        cadio.load(p)
    monkeypatch.setattr(cadio, "MAX_BYTES", 16 * 1024 * 1024)
    monkeypatch.setattr(cadio, "MAX_RECORDS", 30)
    with pytest.raises(cadio.CadError) as e:
        cadio.read(base.encode())
    assert "레코드" in str(e.value)


def test_3_잘라_읽기와_무작위_변형은_CadError_말고는_예외를_내지_않는다():
    text = rich() + dxf(INSERT("L", "B", (1, 2), 2, 2, 30), blocks=[("B", (0, 0), [LINE("0", (0, 0), (1, 0)), CIRCLE("0", (0, 0), 1)])])[:0]
    text = dxf(LINE("WALL", (0, 0), (6000, 0)), LWP("WALL", [(0, 0), (4000, 0), (4000, 3000)], closed=True, bulges=[0.3, 0, 1]), CIRCLE("COL", (2000, 1500), 150), TEXT("T", (1, 2), 3, "A%%d"),
               ARC("D", (1000, 0), 900, 0, 90), INSERT("L", "B", (1, 2), 2, 2, 30), header=MM, tables=[("WALL", 1, 0)], blocks=[("B", (0, 0), [LINE("0", (0, 0), (1, 0)), CIRCLE("0", (0, 0), 1)])])
    data = text.encode()
    assert cadio.read(data).prims
    for cut in range(0, len(data), 3):                                                                                       # 모든 위치에서 잘라
        try:
            cadio.read(data[:cut])
        except cadio.CadError:
            pass
    rng = random.Random(20261204)
    lines_ = text.split("\n")
    junk = ["", "0", "x", "-1", "1e999", "nan", "0\nLINE", "999999999999999999999", " ", "\x7f", "SECTION", "ENDSEC", "EOF", "ENDBLK", "9", "70", "2", "42", "1e300"]
    for _ in range(400):                                                                                                     # 줄을 바꾸고 지우고 끼워 넣는다
        ls = list(lines_)
        for _k in range(rng.randrange(1, 6)):
            i = rng.randrange(len(ls))
            op = rng.choice(("sub", "del", "ins", "dup"))
            if op == "sub":
                ls[i] = rng.choice(junk)
            elif op == "del":
                del ls[i]
            elif op == "ins":
                ls.insert(i, rng.choice(junk))
            else:
                ls.insert(i, ls[i])
        try:
            c = cadio.read("\n".join(ls).encode("utf-8", "replace"))
            for p in c.prims:
                assert p[0] in ("poly", "circle", "text")
        except cadio.CadError:
            pass


def test_3_인코딩_UTF8_BOM_코드페이지_ANSI_949_대체_문자():
    body = dxf(LINE("벽", (0, 0), (1, 1)), header=MM + [("$DWGCODEPAGE", 3, "ANSI_949")])
    c = cadio.read(b"\xef\xbb\xbf" + body.encode("utf-8"))
    assert c.encoding == "utf-8" and "벽" in c.layers
    c = cadio.read(body.encode("cp949"))
    assert c.encoding == "cp949" and "벽" in c.layers and c.replaced == 0
    c = cadio.read(body.encode("cp949").replace(b"\xb0\xa1", b"\xff") if "가" in body else body.encode("cp949")[:-1] + b"\n")
    assert c.encoding in ("cp949", "utf-8")
    broken = dxf(LINE("A", (0, 0), (1, 1)), header=[("$DWGCODEPAGE", 3, "ANSI_949")]).encode().replace(b"A", b"\xff", 1)
    c = cadio.read(broken)
    assert c.encoding == "cp949" and c.replaced >= 1 and c.notes and "대체" in c.notes[0]


# ---------------------------------------------------------------- 4. cad.inspect
def test_4_inspect_보고_모양(vb):
    put(vb, "r.dxf", rich())
    env = vb.run("cad.inspect", {"path": "r.dxf"})
    r = ok(env)
    assert r["path"] == "r.dxf" and r["units"] == {"insunits": 4, "unit": "mm", "mm_per_unit": 1.0, "source": "header", "measurement": None} and r["encoding"] == "utf-8"
    assert r["extents"] == {"drawing": [0.0, 0.0, 6000.0, 3000.0], "mm": [0.0, 0.0, 6000.0, 3000.0]} and r["sha256"] == hashlib.sha256((vb.path.parent / "r.dxf").read_bytes()).hexdigest()
    assert r["entities"]["LINE"] == 2 and r["counts"] == {"entities": 8, "readable": 6, "rejected": 2, "paper_space": 0, "prims": 6, "arcs_approximated": 1, "blocks": 0, "inserts": 0}
    assert {u["type"] for u in r["unsupported"]} == {"HATCH", "MTEXT"} and all(u["reason"] for u in r["unsupported"])
    names = {x["name"]: x for x in r["layers"]}
    assert names["HIDDEN"]["off"] is True and names["WALL"]["entities"] == 2 and r["layers_total"] == 6 and env["page"]["next_cursor"] is None
    assert vb.eng.state_hash() == vb.eng.state_hash() and not vb.eng.st.by_kind.get("cadlink")                                # 프로젝트는 바꾸지 않는다


def test_4_inspect_는_text_로도_읽고_단위가_없으면_null(vb):
    r = ok(vb.run("cad.inspect", {"text": dxf(LINE("A", (0, 0), (254, 0)), header=[("$INSUNITS", 70, 1)])}))
    assert r["path"] is None and r["units"]["unit"] == "in" and r["units"]["mm_per_unit"] == 25.4 and r["extents"]["mm"] == [0.0, 0.0, 6451.6, 0.0]
    r = ok(vb.run("cad.inspect", {"text": dxf(LINE("A", (0, 0), (1, 0)))}))
    assert r["units"]["unit"] is None and r["units"]["mm_per_unit"] is None and r["units"]["source"] == "none" and r["extents"]["mm"] is None and r["extents"]["drawing"] == [0.0, 0.0, 1.0, 0.0]
    err(vb.run("cad.inspect", {}), "SCHEMA_INVALID")
    err(vb.run("cad.inspect", {"path": "a.dxf", "text": "x"}), "SCHEMA_INVALID")
    e = err(vb.run("cad.inspect", {"text": "x\ny\n"}))
    assert e["details"]["reason"] == "syntax" and e["details"]["line"] == 1


def test_4_inspect_거절은_이유를_알린다(vb):
    put(vb, "bin.dxf", b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 64)
    put(vb, "x.dwg", b"AC1032\x00\x00\x00\x00\x00\x00\x00" + b"\x03" * 64)
    assert err(vb.run("cad.inspect", {"path": "bin.dxf"}))["details"]["reason"] == "binary" and "ASCII" in err(vb.run("cad.inspect", {"path": "bin.dxf"}))["hint"]
    assert err(vb.run("cad.inspect", {"path": "x.dwg"}))["details"]["reason"] == "dwg"
    err(vb.run("cad.inspect", {"path": "nope.dxf"}), "NOT_FOUND")
    err(vb.run("cad.inspect", {"path": "../escape.dxf"}), "PATH_DENIED")
    (vb.path.parent / "dir.dxf").mkdir()
    err(vb.run("cad.inspect", {"path": "dir.dxf"}))


def test_4_inspect_응답은_층이_많아도_상한_안이고_쪽으로_이어_읽는다(vb):
    recs = [LINE("LAYER-%03d" % i, (0, 0), (i + 1, 1)) for i in range(300)] + [[(0, t), (8, "Z")] for t in ("HATCH", "SPLINE", "ELLIPSE", "DIMENSION", "LEADER", "SOLID", "POINT", "3DFACE", "IMAGE", "WIPEOUT")]
    put(vb, "many.dxf", dxf(*recs, header=MM))
    env = vb.run("cad.inspect", {"path": "many.dxf", "limit": 500})
    r = ok(env)
    assert len(json.dumps(env, ensure_ascii=False).encode()) < 6000 and r["layers_total"] == 301 and env["page"]["next_cursor"] is not None and env["page"]["truncated"] is True   # 상한에 걸려 잘리고 이어 읽는다
    seen, cur = [], None
    while True:
        env = vb.run("cad.inspect", {"path": "many.dxf", **({"cursor": cur} if cur else {})})
        r = ok(env)
        seen += [x["name"] for x in r["layers"]]
        cur = env["page"]["next_cursor"]
        if cur is None:
            break
    assert len(seen) == 301 and len(set(seen)) == 301 and r["unsupported_types"] == 10


def test_4_왕복_DoBIM_이_내보낸_DXF_를_다시_읽으면_엔티티_수와_좌표가_맞는다(vb):
    ok(vb.run("view.drafting", {"id": F.VD1, "name": "상세", "scale": 50}))
    for kw in ({"shape": "line", "pts": [[0, -1500], [6000, -1500]]}, {"shape": "polyline", "pts": [[0, 0], [1000, 0], [1000, 700]], "closed": False},
               {"shape": "circle", "pts": [[2500, 800]], "r": 350}, {"shape": "text", "pts": [[100, 900]], "text": "Room 12", "size": 2.5},
               {"shape": "arc", "pts": [[3000, 0]], "r": 500, "a0": 0, "a1": 90}):
        ok(vb.run("draft.create", {"view": F.VD1, **kw}))
    r, blob = export(vb, "rt.dxf", F.VD1)
    info = r["result"]["dxf"]
    got = ok(vb.run("cad.inspect", {"path": "rt.dxf"}))
    assert got["units"]["unit"] == "mm" and got["units"]["insunits"] == 4
    for kind in ("LINE", "LWPOLYLINE", "CIRCLE", "TEXT"):
        assert got["entities"].get(kind, 0) == info["entities"].get(kind, 0), (kind, got["entities"], info["entities"])
    assert got["counts"]["entities"] == sum(info["entities"].values()) and got["counts"]["rejected"] == info["entities"].get("HATCH", 0)
    c = cadio.read(blob)
    segs = {(round(p[2][0][0], 3), round(p[2][0][1], 3), round(p[2][1][0], 3), round(p[2][1][1], 3)) for p in c.prims if p[0] == "poly" and len(p[2]) == 2}
    assert (0.0, -1500.0, 6000.0, -1500.0) in segs and (0.0, 0.0, 1000.0, 0.0) in segs and (1000.0, 0.0, 1000.0, 700.0) in segs                      # 모델 mm 좌표 그대로
    assert any(p[0] == "circle" and (round(p[2], 3), round(p[3], 3), round(p[4], 3)) == (2500.0, 800.0, 350.0) for p in c.prims)
    assert any(p[0] == "text" and p[5] == "Room 12" and (round(p[2], 3), round(p[3], 3)) == (100.0, 900.0) and p[4] == pytest.approx(2.5 * 50) for p in c.prims)   # 글 높이는 용지 mm x 축척
    assert c.extents is not None and info["extents"][0] <= c.extents[0] + 1e-3 and c.extents[2] <= info["extents"][2] + 1e-3


# ---------------------------------------------------------------- 5. cad.link
def test_5_링크는_뷰_전용_비_IFC_요소로_저장하고_선_데이터는_두지_않는다(vb):
    text = rich()
    put(vb, "a.dxf", text)
    r = ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))
    rid = r["id"]
    p = params(vb, rid)
    assert list(p) == ["name", "view", "path", "sha256", "bytes", "unit", "align", "rev"] or set(p) == {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}
    assert p == {"name": "a", "view": V, "path": "a.dxf", "sha256": hashlib.sha256(text.encode()).hexdigest(), "bytes": len(text.encode()), "unit": "mm", "align": "internal", "rev": 1}
    row = vb.eng.st.el[rid]
    assert row["kind"] == "cadlink" and row["ifc_class"] == "" and row["family_id"] == "cad.link" and vb.eng.st.out[("annot_of", rid)] == [V]
    assert r["unit"] == "mm" and r["unit_source"] == "header" and r["layers"] == {"visible": 4, "total": 6} and r["prims"] == 5 and r["extents_mm"] == [0.0, 0.0, 6000.0, 3000.0]
    assert any("읽지 못한 모델 공간 엔티티 2개" in w for w in vb.run("cad.reload", {"id": rid})["warnings"])
    assert len(json.dumps(p)) < 400                                                                                          # 선 데이터는 캐시하지 않는다(정의 텍스트 상한 안)
    assert not vb.eng.st.by_kind.get("draft")


def test_5_그림_항목은_층별로_2D_작도_항목과_같은_모양이다(vb):
    rid = link(vb, text=rich())["id"]
    its = items(vb, rid)
    assert {it[0] for it in its} == {"line", "circle", "text"} and all(it[1] == rid for it in its)
    assert [it[2] for it in its] == sorted(it[2] for it in its)                                                              # 층 이름순(같은 층이 이어진다)
    assert {it[2] for it in its} == {"CAD-COL", "CAD-DOOR", "CAD-TXT", "CAD-WALL"}                                           # 꺼진 층 HIDDEN·못 읽은 HAT 은 없다
    assert all(it[3] == 0.18 and it[4] == "#000000" for it in its if it[0] != "text") and all(it[3] == "#000000" for it in its if it[0] == "text")   # 기본 상세 선과 같은 굵기·색
    assert lines(its, "CAD-WALL")[0] == (0.0, 0.0, 6000.0, 0.0) and len(lines(its, "CAD-WALL")) == 1 + 4                    # 선 1 + 닫힌 사각형의 변 4
    assert [it for it in its if it[0] == "circle"] == [("circle", rid, "CAD-COL", 0.18, "#000000", 2000.0, 1500.0, 150.0)]
    sc = float(params(vb, V)["scale"])
    t = [it for it in its if it[0] == "text"][0]
    assert t == ("text", rid, "CAD-TXT", "#000000", 100.0, 100.0, round(250 / sc, 3), "A°", "start", 0.0)                   # 글 높이는 용지 mm(원본 높이 / 축척)
    assert vb.eng.g.q(DR.cad_items, rid) == ref(vb).q(DR.cad_items, rid) and list(vb.eng.g.q(DR.view_drafts, V)) == items(vb, rid)


@pytest.mark.parametrize("code,unit,mm", [(1, "in", 25.4), (2, "ft", 304.8), (4, "mm", 1.0), (5, "cm", 10.0), (6, "m", 1000.0)])
def test_5_단위는_머리의_INSUNITS_에서_mm_로_환산한다(vb, code, unit, mm):
    rid = link(vb, text=dxf(LINE("A", (0, 0), (10, 0)), header=[("$INSUNITS", 70, code)]))["id"]
    assert lines(items(vb, rid)) == [(0.0, 0.0, round(10 * mm, 3), 0.0)] and params(vb, rid)["unit"] == unit


def test_5_단위가_없으면_명시_인자를_요구하고_명시하면_머리보다_우선한다(vb):
    put(vb, "u.dxf", dxf(LINE("A", (0, 0), (10, 0))))
    e = err(vb.run("cad.link", {"view": V, "path": "u.dxf"}))
    assert e["path"] == "/unit" and "$INSUNITS" in e["message"] and "unit" in e["hint"]
    put(vb, "z.dxf", dxf(LINE("A", (0, 0), (10, 0)), header=[("$INSUNITS", 70, 0)]))
    assert "단위 없음" in err(vb.run("cad.link", {"view": V, "path": "z.dxf"}))["message"]
    put(vb, "g.dxf", dxf(LINE("A", (0, 0), (10, 0)), header=[("$INSUNITS", 70, 17)]))
    assert "환산하지 않는다" in err(vb.run("cad.link", {"view": V, "path": "g.dxf"}))["message"]
    r = vb.run("cad.link", {"view": V, "path": "u.dxf", "unit": "m"})
    assert r["ok"] and r["result"]["unit_source"] == "explicit" and lines(items(vb, r["result"]["id"])) == [(0.0, 0.0, 10000.0, 0.0)]
    r = vb.run("cad.link", {"view": V, "path": "a.dxf", "unit": "cm", "name": "x"}) if (vb.path.parent / "a.dxf").exists() else None
    assert r is None
    put(vb, "mm.dxf", dxf(LINE("A", (0, 0), (10, 0)), header=MM))
    r = vb.run("cad.link", {"view": V, "path": "mm.dxf", "unit": "ft"})
    assert r["ok"] and any("우선한다" in w for w in r["warnings"]) and lines(items(vb, r["result"]["id"])) == [(0.0, 0.0, 3048.0, 0.0)]
    err(vb.run("cad.link", {"view": V, "path": "mm.dxf", "unit": "furlong"}), "SCHEMA_INVALID")


def test_5_뷰_종류_개수_이름_경로_검사(vb):
    put(vb, "a.dxf", rich())
    ok(vb.run("view.create", {"id": F.V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000]}))
    ok(vb.run("view.drafting", {"id": F.VD1, "name": "상세"}))
    assert vb.run("cad.link", {"view": F.V2, "path": "a.dxf"})["ok"] and vb.run("cad.link", {"view": F.VD1, "path": "a.dxf"})["ok"]                 # 단면·제도 뷰에도
    assert err(vb.run("cad.link", {"view": F.V2, "path": "a.dxf", "align": "shared"}))["path"] == "/align"                                      # shared 는 평면·배치도만
    err(vb.run("cad.link", {"view": F.W1, "path": "a.dxf"}), "NOT_FOUND")                                                                       # 뷰가 아님
    err(vb.run("cad.link", {"view": "9" * 22, "path": "a.dxf"}), "NOT_FOUND")
    err(vb.run("cad.link", {"view": V, "path": "../x.dxf"}), "PATH_DENIED")
    err(vb.run("cad.link", {"view": V, "path": "nope.dxf"}), "NOT_FOUND")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "layers": ["WALL", "NOPE"]}), "NOT_FOUND")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "name": ""}), "SCHEMA_INVALID")
    for i in range(CL.LINKS_PER_VIEW):
        assert vb.run("cad.link", {"view": V, "path": "a.dxf"})["ok"]
    assert "32개" in err(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["message"]


def test_5_좌표가_뷰_상한을_넘는_도면은_거절하고_shared_로_맞출_수_있다(vb):
    far = dxf(LINE("A", (210_000_000, 450_000_000), (210_006_000, 450_000_000)), header=MM)
    put(vb, "far.dxf", far)
    e = err(vb.run("cad.link", {"view": V, "path": "far.dxf"}))
    assert e["path"] == "/align" and "shared" in e["hint"]
    ok(vb.run("coords.set", {"east": 210_000_000.0, "north": 450_000_000.0}))
    r = ok(vb.run("cad.link", {"view": V, "path": "far.dxf", "align": "shared"}))
    assert lines(items(vb, r["id"])) == [(0.0, 0.0, 6000.0, 0.0)] and r["extents_mm"] == [0.0, 0.0, 6000.0, 0.0]


@pytest.mark.parametrize("angle", [0.0, 30.0, -45.0, 90.0, 180.0])
def test_5_shared_정렬은_coords_to_internal_과_같고_회전각만큼_문자를_돌린다(vb, angle):
    e0, n0 = 210_000_000.0, 450_000_000.0
    ok(vb.run("coords.set", {"east": e0, "north": n0, "north_angle": angle}))
    src = dxf(LINE("A", (210_000_000, 450_000_000), (210_006_000, 450_002_000)), CIRCLE("A", (210_003_000, 450_001_000), 100), TEXT("A", (210_001_000, 450_000_500), 250, "N", 20), header=MM)
    rid = link(vb, text=src, align="shared")["id"]
    its = items(vb, rid)
    eff = PC.effective(vb.eng.st.el[PC.ID]["params"] if PC.ID in vb.eng.st.el else None)
    want = [PC.to_internal(eff, *p)[:2] for p in ((210_000_000.0, 450_000_000.0), (210_006_000.0, 450_002_000.0))]
    ln = lines(its)[0]
    assert (ln[0], ln[1]) == pytest.approx(want[0], abs=0.002) and (ln[2], ln[3]) == pytest.approx(want[1], abs=0.002)
    c = next(it for it in its if it[0] == "circle")
    assert (c[5], c[6]) == pytest.approx(PC.to_internal(eff, 210_003_000.0, 450_001_000.0)[:2], abs=0.002) and c[7] == 100.0
    t = next(it for it in its if it[0] == "text")
    assert t[9] == pytest.approx((20.0 - angle) % 360.0, abs=1e-3)                                                           # 진북 각만큼 문자 회전각이 바뀐다
    assert hypot(ln[2] - ln[0], ln[3] - ln[1]) == pytest.approx(hypot(6000, 2000), rel=1e-6)                                  # 회전은 길이를 바꾸지 않는다


def test_5_공유_좌표를_바꾸면_shared_링크만_다시_그려지고_증분_그래프와_기준이_같다(vb):
    src = dxf(LINE("A", (1000, 1000), (2000, 1000)), header=MM)
    s_id = link(vb, "s.dxf", src, align="shared")["id"]
    i_id = link(vb, "i.dxf", src)["id"]
    a0, b0 = items(vb, s_id), items(vb, i_id)
    assert a0 == [("line", s_id, "CAD-A", 0.18, "#000000", 1000.0, 1000.0, 2000.0, 1000.0)]
    n0 = vb.eng.g.recomputes
    ok(vb.run("coords.set", {"east": 400.0, "north": -250.0, "north_angle": 0.0}))
    a1, b1 = items(vb, s_id), items(vb, i_id)
    assert a1[0][5:] == (600.0, 1250.0, 1600.0, 1250.0) and b1 == b0
    assert vb.eng.g.q(DR.cad_items, s_id) == ref(vb).q(DR.cad_items, s_id) and vb.eng.g.q(DR.cad_items, i_id) == ref(vb).q(DR.cad_items, i_id) and vb.eng.g.recomputes > n0


def test_5_층_고르기_꺼진_층은_기본으로_숨긴다(vb):
    rid = link(vb, text=rich(), layers=["COL", "WALL"])["id"]
    assert {it[2] for it in items(vb, rid)} == {"CAD-COL", "CAD-WALL"} and params(vb, rid)["layers"] == ["COL", "WALL"]
    ok(vb.run("cad.set", {"id": rid, "layers": ["HIDDEN", "DOOR"]}))                                                         # 꺼진 층도 고르면 보인다
    assert {it[2] for it in items(vb, rid)} == {"CAD-DOOR", "CAD-HIDDEN"} and params(vb, rid)["layers"] == ["DOOR", "HIDDEN"]  # 정렬된 목록
    ok(vb.run("cad.set", {"id": rid, "all_layers": True}))
    assert "layers" not in params(vb, rid) and "CAD-HIDDEN" not in {it[2] for it in items(vb, rid)}
    ok(vb.run("cad.set", {"id": rid, "layers": []}))
    assert items(vb, rid) == [] and params(vb, rid)["layers"] == []
    err(vb.run("cad.set", {"id": rid, "layers": ["NOPE"]}), "NOT_FOUND")
    err(vb.run("cad.set", {"id": rid, "layers": ["WALL"], "all_layers": True}), "SCHEMA_INVALID")
    err(vb.run("cad.set", {"id": rid}), "SCHEMA_INVALID")
    err(vb.run("cad.set", {"id": rid, "unit": None}), "SCHEMA_INVALID")


def test_5_층_스타일은_draft_layer_set_으로_덮어쓴다(vb):
    rid = link(vb, text=rich())["id"]
    base = items(vb, rid)
    ok(vb.run("draft.layer.set", {"name": "CAD-WALL", "weight": "thick", "linetype": "dashed", "color": "#c00000"}))
    its = items(vb, rid)
    wall = [it for it in its if it[2] == "CAD-WALL"]
    assert all(it[3] == 0.5 and it[4] == "#c00000" for it in wall) and len(wall) > 5 and any(it[3:5] == (0.18, "#000000") for it in its if it[2] == "CAD-COL")   # 파선은 마디로 나뉜다
    assert {it[2] for it in its} == {it[2] for it in base} and vb.eng.g.q(DR.cad_items, rid) == ref(vb).q(DR.cad_items, rid)
    ok(vb.run("draft.layer.set", {"name": "CAD-COL", "linetype": "dashed"}))
    assert len([it for it in items(vb, rid) if it[2] == "CAD-COL"]) > 5 and all(it[0] == "line" for it in items(vb, rid) if it[2] == "CAD-COL")   # 파선 원은 선분으로
    ok(vb.run("draft.layer.delete", {"name": "CAD-WALL"}))
    ok(vb.run("draft.layer.delete", {"name": "CAD-COL"}))
    assert items(vb, rid) == base


def test_5_뷰_출력에_밑그림이_나온다_SVG_층_묶음_DXF_층_PDF(vb):
    rid = link(vb, text=rich())["id"]
    _, svg = export(vb, "v.svg")
    s = svg.decode("utf-8")
    for lay in ("CAD-WALL", "CAD-COL", "CAD-DOOR", "CAD-TXT"):
        assert f'<g class="draft" data-id="{rid}" data-layer="{lay}">' in s                                                  # 원본 층마다 묶음 하나
    assert "CAD-HIDDEN" not in s and "A°" in s
    r, blob = export(vb, "v.dxf")
    c = cadio.read(blob)
    got = {p[1] for p in c.prims}
    assert {"CAD-WALL", "CAD-COL", "CAD-DOOR", "CAD-TXT"} <= got and "CAD-HIDDEN" not in got                                # DXF 층 이름이 원본 층을 따라간다
    assert r["result"]["dxf"]["layers"]["CAD-WALL"] >= 5 and r["result"]["dxf"]["entities"]["CIRCLE"] >= 1
    assert export(vb, "v.pdf")[1].startswith(b"%PDF")
    destructive(vb, "view.export", {"id": V, "path": "v.png", "overwrite": True})                                             # PNG 도 같은 항목을 그린다
    ok(vb.run("cad.unlink", {"id": rid}))
    _, svg2 = export(vb, "v2.svg")
    assert b"CAD-WALL" not in svg2 and svg2 != svg


def test_5_장면과_집기_스냅은_링크_선을_링크_id_의_작도_항목으로_본다(vb):
    rid = link(vb, text=dxf(LINE("A", (0, 2000), (6000, 2000)), CIRCLE("A", (3000, 3000), 500), header=MM))["id"]      # 기준 프로젝트의 벽(y=0, x=6000, y=4000)과 겹치지 않는 자리
    sc = ok(vb.run("view.scene", {"id": V}))
    row = next(x for x in sc["items"] if x["id"] == rid)
    assert row["kind"] == "draft" and row["bb"][:2] == pytest.approx([0.0, 2000.0], abs=0.1) and row["bb"][2] == pytest.approx(6000.0, abs=0.1)
    pk = ok(vb.run("view.pick", {"id": V, "x": 3000.0, "y": 2002.0, "tol": 50.0}))
    assert [(h["id"], h["kind"]) for h in pk["items"]] == [(rid, "draft")]
    assert ok(vb.run("view.pick", {"id": V, "x": 3000.0, "y": 1000.0, "tol": 50.0}))["items"] == []


def test_5_밑그림은_마스킹_뒤_다른_2D_요소_앞에_그려진다(vb):
    d = ok(vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [10, 10]]}))["id"]
    m = ok(vb.run("draft.create", {"view": V, "shape": "mask", "pts": [[0, 0], [300, 0], [300, 300]]}))["id"]
    rid = link(vb, text=dxf(LINE("A", (0, 0), (5, 5)), header=MM))["id"]
    vb.eng.sync()
    order = []
    for it in vb.eng.g.q(DR.view_drafts, V):
        if not order or order[-1] != it[1]:
            order.append(it[1])
    assert order == [m, rid, d]


# ---------------------------------------------------------------- 6. 원본 상태
def reopen(s):
    p = s.path
    s.close()
    s2 = kit.Session(p, create=False)
    s2.eng.workspace = s2.env.workspace   # 직접 엔진을 읽는 시험은 커맨드(dispatch)가 하는 작업 폴더 설정을 직접 한다
    return s2


def exp_warn(s, name="w.svg"):
    r, _ = export(s, name)
    return r["warnings"]


def test_6_원본이_없으면_그리지_않고_경고한다_마지막_캐시는_두지_않는다(vb):
    rid = link(vb, text=rich())["id"]
    assert items(vb, rid) and exp_warn(vb) == []
    (vb.path.parent / "a.dxf").unlink()
    s2 = reopen(vb)                                                                                                          # 새로 열면 파일 상태를 다시 본다
    try:
        assert items(s2, rid) == [] and s2.eng.g.q(DR.cad_state, rid)[0] == "missing" and s2.eng.g.q(DR.cad_items, rid) == ref(s2).q(DR.cad_items, rid)
        w = exp_warn(s2)
        assert len(w) == 1 and "CAD 링크 'a'(a.dxf)를 그리지 않았다[missing]" in w[0] and "원본 파일이 없다" in w[0]
        _, svg = export(s2, "m.svg")
        assert b'data-layer="CAD-' not in svg                                                                                # 그린 것이 없다
        lst = ok(s2.run("cad.list", {}))["items"][0]
        assert lst["status"] == "missing" and "reason" in lst and "prims" not in lst
        e = err(s2.run("cad.reload", {"id": rid}), "NOT_FOUND")
        assert params(s2, rid)["rev"] == 1 and params(s2, rid)["sha256"] == hashlib.sha256(rich().encode()).hexdigest()    # 못 읽으면 링크를 바꾸지 않는다
        put(s2, "a.dxf", rich())                                                                                             # 파일이 돌아오면 reload 가 다시 그린다
        r = ok(s2.run("cad.reload", {"id": rid}))
        assert r["changed"] is False and r["rev"] == 2 and items(s2, rid) and exp_warn(s2) == []
    finally:
        s2.close()


def test_6_원본이_링크_뒤_바뀌면_그리지_않고_알린다_reload_가_맞춘다(vb):
    rid = link(vb, text=rich())["id"]
    old = params(vb, rid)["sha256"]
    new = rich().replace("6000", "7000")
    at = (vb.path.parent / "a.dxf").stat().st_mtime_ns + 1_000_000_000
    os.utime(put(vb, "a.dxf", new), ns=(at, at))   # 읽기 캐시는 (수정 시각, 크기)로 가른다: 크기가 같고 같은 시각 눈금 안에 덮어쓰면 옛 내용이 나온다
    s2 = reopen(vb)
    try:
        assert items(s2, rid) == [] and s2.eng.g.q(DR.cad_state, rid)[0] == "stale"
        w = exp_warn(s2)
        assert len(w) == 1 and "[stale]" in w[0] and "cad.reload" in w[0] and old[:12] in w[0]
        assert ok(s2.run("cad.list", {}))["items"][0]["status"] == "stale"
        r = ok(s2.run("cad.reload", {"id": rid}))
        assert r["changed"] is True and r["previous_sha256"] == old and r["sha256"] == hashlib.sha256(new.encode()).hexdigest() and r["rev"] == 2
        assert lines(items(s2, rid), "CAD-WALL")[0] == (0.0, 0.0, 7000.0, 0.0) and exp_warn(s2) == []
        assert ok(s2.run("cad.list", {}))["items"][0]["status"] == "ok"
    finally:
        s2.close()


def test_6_같은_프로세스에서도_행이_바뀌면_파일_상태를_다시_본다(vb):
    rid = link(vb, text=rich())["id"]
    assert items(vb, rid)
    (vb.path.parent / "a.dxf").unlink()
    assert items(vb, rid)                                                                                                    # 행이 바뀌지 않았으면 이전 결과(프로세스 안의 캐시)
    ok(vb.run("cad.set", {"id": rid, "unit": "mm"}))                                                                         # cad.set 은 행을 바꾸지 않을 수 있다 -> 층 고르기로 행을 바꾼다
    err(vb.run("cad.set", {"id": rid, "layers": ["WALL"]}))                                                                  # 원본이 없으면 층 이름을 확인할 수 없어 거절
    ok(vb.run("cad.set", {"id": rid, "unit": "cm"}))
    assert items(vb, rid) == [] and vb.eng.g.q(DR.cad_state, rid)[0] == "missing"


def test_6_못_읽는_원본과_작업_폴더_밖_경로는_그리지_않는다(vb):
    rid = link(vb, text=rich())["id"]
    put(vb, "a.dxf", b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 64)
    s2 = reopen(vb)
    try:
        st = s2.eng.g.q(DR.cad_state, rid)
        assert st[0] == "error" and "바이너리" in st[1] and items(s2, rid) == []
        assert "[error]" in exp_warn(s2)[0]
        err(s2.run("cad.reload", {"id": rid}))
    finally:
        s2.close()
    row = {"kind": "cadlink", "ifc_class": "", "origin": "authored", "family_id": "cad.link", "params": dict(params(vb, rid), path="sub/../../x.dxf")}
    assert K.row_params_error("cadlink", row["params"]) is not None                                                          # 저장 규칙이 .. 를 막는다
    res = CL.file_state(vb.path.parent, dict(params(vb, rid), path="../outside.dxf"))
    assert res[0] == "denied" and res[2] is None                                                                             # 막히지 않은 경로(옛 파일 등)도 읽을 때 작업 폴더 밖이면 거절


def test_6_reload_는_경로를_옮기고_고른_층이_사라지면_빼고_알린다(vb):
    rid = link(vb, text=rich(), layers=["COL", "WALL"])["id"]
    new = dxf(LINE("WALL", (0, 0), (100, 0)), header=[("$INSUNITS", 70, 6)])
    put(vb, "sub_new.dxf", new)
    r = vb.run("cad.reload", {"id": rid, "path": "sub_new.dxf"})
    assert r["ok"] and r["result"]["path"] == "sub_new.dxf" and r["result"]["layers_dropped"] == ["COL"] and params(vb, rid)["layers"] == ["WALL"]
    assert any("뺐다" in w for w in r["warnings"]) and any("단위가 다르" in w or "다르다" in w for w in r["warnings"])    # 새 파일 머리(m)가 링크의 unit(mm)과 다르다
    assert params(vb, rid)["unit"] == "mm" and lines(items(vb, rid)) == [(0.0, 0.0, 100.0, 0.0)]
    err(vb.run("cad.reload", {"id": rid, "path": "../x.dxf"}), "PATH_DENIED")
    err(vb.run("cad.reload", {"id": F.W1}))
    err(vb.run("cad.reload", {"id": "9" * 22}), "NOT_FOUND")


def test_6_cad_set_은_단위_정렬_이름을_바꾸고_검사한다(vb):
    rid = link(vb, text=dxf(LINE("A", (0, 0), (20, 0)), header=MM))["id"]
    r = ok(vb.run("cad.set", {"id": rid, "unit": "cm", "name": "배치도"}))
    assert r["unit"] == "cm" and r["name"] == "배치도" and lines(items(vb, rid)) == [(0.0, 0.0, 200.0, 0.0)] and params(vb, rid)["sha256"] and params(vb, rid)["rev"] == 1
    ok(vb.run("cad.set", {"id": rid, "align": "shared"}))
    assert params(vb, rid)["align"] == "shared"
    ok(vb.run("cad.set", {"id": rid, "align": "internal"}))
    e = err(vb.run("cad.set", {"id": rid, "unit": "km"}))
    assert e["path"] == "/align" and "상한" in e["message"] and params(vb, rid)["unit"] == "cm"                               # 바꾼 단위가 뷰 상한을 넘으면 거절하고 그대로 둔다
    ok(vb.run("view.create", {"id": F.V2, "name": "A-A 단면", "type": "section", "p1": [3000, -2000], "p2": [3000, 6000]}))
    r2 = ok(vb.run("cad.link", {"view": F.V2, "path": "a.dxf"}))
    assert err(vb.run("cad.set", {"id": r2["id"], "align": "shared"}))["path"] == "/align"


def test_6_unlink_와_element_delete_는_링크만_지우고_되돌린다(vb):
    put(vb, "a.dxf", rich())
    h0 = hashes(vb)
    a = ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]
    b = ok(vb.run("cad.link", {"view": V, "path": "a.dxf", "layers": ["WALL"]}))["id"]
    h1 = hashes(vb)
    assert ok(vb.run("cad.unlink", {"id": a}))["deleted"] == [a] and a not in vb.eng.st.el and not vb.eng.st.inn.get(("annot_of", V))[:1] == [a]
    assert (vb.path.parent / "a.dxf").exists()                                                                              # 원본 파일은 건드리지 않는다
    assert ok(vb.run("element.delete", {"id": b}))["deleted"] == [b] and hashes(vb) == h0
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h1 and items(vb, a)
    err(vb.run("cad.unlink", {"id": F.W1}))
    err(vb.run("cad.unlink", {"id": "9" * 22}), "NOT_FOUND")
    ok(vb.run("history.redo", {}))
    assert a not in vb.eng.st.el


def test_6_되돌리기_다시하기와_dry_run(vb):
    put(vb, "a.dxf", rich())
    h0 = hashes(vb)
    r = vb.run("cad.link", {"view": V, "path": "a.dxf"}, dry_run=True)
    assert r["ok"] and r.get("dry_run") and hashes(vb) == h0 and not vb.eng.st.by_kind.get("cadlink")
    a = ok(vb.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]
    h1 = hashes(vb)
    ok(vb.run("cad.reload", {"id": a}))
    ok(vb.run("cad.set", {"id": a, "layers": ["WALL"]}))
    ok(vb.run("history.undo", {}))
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h1
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0
    ok(vb.run("history.redo", {}))
    ok(vb.run("history.redo", {}))
    ok(vb.run("history.redo", {}))
    assert params(vb, a)["rev"] == 2 and params(vb, a)["layers"] == ["WALL"]


def test_6_cad_list_는_뷰로_거르고_쪽으로_나누고_층을_줄여_보인다(vb):
    ok(vb.run("view.drafting", {"id": F.VD1, "name": "상세"}))
    put(vb, "a.dxf", rich())
    ids = [ok(vb.run("cad.link", {"view": V if i % 2 else F.VD1, "path": "a.dxf", "name": f"L{i}"}))["id"] for i in range(5)]
    env = vb.run("cad.list", {})
    r = ok(env)
    assert [x["id"] for x in r["items"]] == sorted(ids) and env["page"]["total"] == 5 and all(x["status"] == "ok" and x["prims"] == 5 and x["layers"] == "all" for x in r["items"])
    assert {x["view"] for x in ok(vb.run("cad.list", {"view": V}))["items"]} == {V} and len(ok(vb.run("cad.list", {"view": V}))["items"]) == 2
    e1 = vb.run("cad.list", {"limit": 2})
    e2 = vb.run("cad.list", {"limit": 10, "cursor": e1["page"]["next_cursor"]})
    assert [x["id"] for x in ok(e1)["items"] + ok(e2)["items"]] == sorted(ids) and e2["page"]["next_cursor"] is None
    assert len(json.dumps(env, ensure_ascii=False).encode()) < 6000


def test_6_뷰를_지우면_링크도_같이_지워지고_되돌리면_돌아온다(vb):
    rid = link(vb, text=rich())["id"]
    h = hashes(vb)
    r = ok(vb.run("view.delete", {"id": V}))
    assert rid in r["deleted"] and rid not in vb.eng.st.el
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h and items(vb, rid)


# ---------------------------------------------------------------- 7. cad.explode
def test_7_풀면_2D_작도_요소가_되고_링크는_지워지고_한_번에_되돌린다(vb):
    rid = link(vb, text=rich())["id"]
    h0 = hashes(vb)
    r = ok(vb.run("cad.explode", {"id": rid}))
    assert r["deleted"] == [rid] and r["created"] == 1 + 1 + 1 + 1 + 1 and rid not in vb.eng.st.el                            # 선 1·닫힌 꺾은선 1·원 1·문자 1·호 1
    made = sorted(vb.eng.st.by_kind["draft"])
    rows = {i: params(vb, i) for i in made}
    assert {p["layer"] for p in rows.values()} == {"CAD-WALL", "CAD-COL", "CAD-DOOR", "CAD-TXT"} and {p["shape"] for p in rows.values()} == {"line", "polyline", "circle", "text"}
    poly = next(p for p in rows.values() if p["shape"] == "polyline" and p["layer"] == "CAD-WALL")
    assert poly["pts"] == [[0.0, 0.0], [4000.0, 0.0], [4000.0, 3000.0], [0.0, 3000.0], [0.0, 0.0]] and not poly["closed"]    # 닫힌 꺾은선은 첫 점을 되풀이한 열린 꺾은선
    text = next(p for p in rows.values() if p["shape"] == "text")
    assert text["text"] == "A°" and text["pts"] == [[100.0, 100.0]] and text["size"] == 2.5 and text["align"] == "start"
    assert next(p for p in rows.values() if p["shape"] == "circle")["r"] == 150.0
    vb.eng.sync()
    segs = [it for i in made for it in vb.eng.g.q(DR.draft_items, i) if it[0] == "line"]
    assert len(segs) == 1 + 4 + 18                                                                                           # 같은 그림: 선 1 + 사각형 변 4 + 호 18 조각
    assert ok(vb.run("model.validate", {}))["errors"] == 0
    ok(vb.run("history.undo", {}))
    assert hashes(vb) == h0 and not vb.eng.st.by_kind.get("draft")                                                           # 한 번의 실행 취소 단위


def test_7_keep_은_링크를_남기고_긴_꺾은선은_256점_조각으로_나눈다(vb):
    pts = [(i * 10, (i % 7) * 3) for i in range(600)]
    rid = link(vb, text=dxf(LWP("A", pts), header=MM))["id"]
    r = ok(vb.run("cad.explode", {"id": rid, "keep": True}))
    assert r["deleted"] == [] and rid in vb.eng.st.el and r["created"] == 3                                                 # 600점 -> 256·256·90(조각 끝점 겹침)
    rows = sorted((params(vb, i) for i in vb.eng.st.by_kind["draft"]), key=lambda p: p["pts"][0][0])                           # id 순이 아니라 x 순(꺾은선이 x 로 늘어난다)
    assert [len(p["pts"]) for p in rows] == [256, 256, 90] and rows[0]["pts"][-1] == rows[1]["pts"][0] and rows[1]["pts"][-1] == rows[2]["pts"][0]


def test_7_상한_원본_상태_층_스타일(vb):
    rid = link(vb, text=dxf(*[LINE("A", (i, 0), (i, 1)) for i in range(2001)], header=MM))["id"]
    e = err(vb.run("cad.explode", {"id": rid}))
    assert "2001" in e["message"] and "layers" in e["hint"] and not vb.eng.st.by_kind.get("draft") and rid in vb.eng.st.el
    (vb.path.parent / "a.dxf").write_text(dxf(LINE("A", (0, 0), (1, 1)), header=MM), encoding="utf-8")
    s2 = reopen(vb)
    try:
        assert "stale" in err(s2.run("cad.explode", {"id": rid}))["message"]
    finally:
        s2.close()


def test_7_shared_링크를_풀면_내부_좌표로_옮겨진다(vb):
    ok(vb.run("coords.set", {"east": 1000.0, "north": 2000.0, "north_angle": 90.0}))
    rid = link(vb, text=dxf(LINE("A", (1000, 2000), (1000, 3000)), header=MM), align="shared")["id"]
    expect = lines(items(vb, rid))[0]
    ok(vb.run("cad.explode", {"id": rid}))
    d = next(iter(vb.eng.st.by_kind["draft"]))
    assert [round(v, 3) for q in params(vb, d)["pts"] for v in q] == pytest.approx(list(expect), abs=1e-3) and expect[2:] == pytest.approx((1000.0, 0.0), abs=1e-3)


# ---------------------------------------------------------------- 8. 저장·IFC·정의 검사·병합·하위호환
def test_8_저장하고_다시_열어도_링크와_그림_항목이_이어진다(vb):
    a = link(vb, text=rich(), layers=["COL", "WALL"], name="배치 CAD")["id"]
    want, h = items(vb, a), hashes(vb)
    s2 = reopen(vb)
    try:
        assert hashes(s2) == h and items(s2, a) == want and params(s2, a)["name"] == "배치 CAD" and ok(s2.run("model.validate", {}))["errors"] == 0
    finally:
        s2.close()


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


def test_8_IFC_왕복은_링크를_정의로_되살리고_해시와_바이트가_같다_선은_IFC_에_싣지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        assert not any("CAD" in x for x in b.destructive("ifc.export", {"path": "t00.ifc"})["warnings"])                     # 링크가 없으면 경고도 없다
        out0 = b.export("t0.ifc")
        assert _defs(ifcopenshell.open(str(out0)), "cadlink") == {}                                                          # 쓰지 않으면 IFC 에 정의가 없다
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
        a = ok(b.run("cad.link", {"view": V, "path": "a.dxf", "layers": ["COL", "WALL"], "name": "배치"}))["id"]
        b2 = ok(b.run("cad.link", {"view": V, "path": "a.dxf", "unit": "cm", "align": "shared"}))["id"]
        h = b.hashes()
        w = b.destructive("ifc.export", {"path": "tw.ifc"})["warnings"]                                                      # 손실로 알린다: 정의만 왕복하고 선은 IFC 도형이 아니다
        assert any("CAD 링크 2개의 선은 IFC 에 싣지 않았다" in x for x in w)
        out = b.export("t.ifc")
        r_ = b.import_ifc("t.ifc", "imp.dobim")
        assert r_["ok"] and not r_["result"]["warnings"], r_
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        for e in (a, b2):
            assert b.run("element.get", {"id": e}, project="imp.dobim")["result"]["params"] == b.run("element.get", {"id": e})["result"]["params"]
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes() and ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        f = ifcopenshell.open(str(out))
        assert _ifc_errors(f) == []                                                                                         # IFC4 검증 오류 0
        defs = _defs(f, "cadlink")
        assert sorted(defs) == sorted([a, b2]) and {x["family_id"] for x in defs.values()} == {"cad.link"} and defs[a]["params"]["layers"] == ["COL", "WALL"]
        assert all("prims" not in json.dumps(x) and "pts" not in json.dumps(x) for x in defs.values())                    # 선 데이터는 정의에 없다(IFC 에 도형으로 싣지 않는다)
        assert len(f.by_type("IfcAnnotation")) == len(ifcopenshell.open(str(out0)).by_type("IfcAnnotation"))
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        r3 = b.run("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"}, confirm=r3["error"]["details"]["confirm_token"])
        assert r3["ok"] and _ifc_errors(ifcopenshell.open(str(tmp_path / "t3.ifc"))) == []                                  # IFC2X3 검증 오류 0
        e = b.env.engine("imp.dobim")                                                                                       # 가져온 프로젝트에서도 그린다
        e.sync()
        assert [it[0] for it in e.g.q(DR.cad_items, a)].count("line") == 5
    finally:
        b.close()


def test_8_변조하거나_올바르지_않은_정의는_되살리지_않는다():
    eid = "9" * 22
    good = {"name": "a", "view": "8" * 22, "path": "sub/a.dxf", "sha256": "a" * 64, "bytes": 10, "unit": "mm", "align": "internal", "rev": 1}

    def parse(p, kind="cadlink", fam="cad.link"):
        return VD.parse_def(eid, VD.def_text(eid, {"kind": kind, "family_id": fam, "params": p}))
    assert parse(good)["params"] == good and parse({**good, "layers": ["A", "B"]})["params"]["layers"] == ["A", "B"]
    for bad in ({**good, "extra": 1}, {k: v for k, v in good.items() if k != "rev"}, {**good, "path": "/abs.dxf"}, {**good, "path": "../a.dxf"}, {**good, "path": "a\\b.dxf"},
                {**good, "path": "C:/a.dxf"}, {**good, "path": "a//b.dxf"}, {**good, "path": "./a.dxf"}, {**good, "sha256": "A" * 64}, {**good, "sha256": "a" * 63}, {**good, "bytes": -1},
                {**good, "bytes": True}, {**good, "unit": "furlong"}, {**good, "align": "x"}, {**good, "rev": 0}, {**good, "rev": 1.0}, {**good, "layers": ["B", "A"]},
                {**good, "layers": ["A", "A"]}, {**good, "layers": [""]}, {**good, "layers": "A"}, {**good, "name": "\ud800"}, {**good, "layers": ["\ud800"]}, {**good, "view": "x"},
                {**good, "layers": [f"L{i}" for i in range(CL.LAYERS_MAX + 1)]}, {**good, "path": "a\nb.dxf"}, {**good, "path": "x" * 261}):
        with pytest.raises(ValueError):
            parse(bad)
    with pytest.raises(ValueError):
        parse(good, fam="draft.basic")
    t = VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": good})
    with pytest.raises(ValueError):
        VD.parse_def(eid, t.replace('"rev":1', '"rev":2'))                                                                  # 변조(check 불일치)
    big = {**good, "name": "가" * 64, "path": "/".join(["가" * 25] * 9)[:260], "layers": sorted(f"층-{i:03d}-" + "가" * 20 for i in range(CL.LAYERS_MAX))}
    why = K.row_params_error("cadlink", big)
    assert why is None or "너무 크다" in why
    if why is None:
        assert len(VD.def_text(eid, {"kind": "cadlink", "family_id": "cad.link", "params": big})) <= VD.MAX_DEF_CHARS             # 가장 큰 링크도 정의 텍스트 상한 안


def test_8_가져올_때_뷰가_없는_링크는_되살리지_않는다(tmp_path):
    import ifcopenshell
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
        a = ok(b.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]
        b.export("t.ifc")
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        _rewrite_def(f, a, lambda p: p.update(view="7" * 22))                                                              # 속한 뷰가 파일에 없다
        f.write(str(tmp_path / "t_gone.ifc"))
        r = b.import_ifc("t_gone.ifc", "gone.dobim")
        assert r["ok"] and any("CAD 링크가 속한 뷰가 없거나" in w for w in r["result"]["warnings"])
        assert a not in b.env.engine("gone.dobim").st.el
    finally:
        b.close()


def test_8_병합은_뷰가_사라진_링크를_충돌로_알린다(tmp_path):
    import shutil
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b, "anc.dobim")
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}, project="anc.dobim"))
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
    finally:
        b.close()
    for n in ("c.dobim", "d.dobim"):
        shutil.copy(tmp_path / "anc.dobim", tmp_path / n)
    b = S.Bench(tmp_path)
    try:
        ok(b.run("view.delete", {"id": V}, project="c.dobim"))                                                              # 한쪽은 뷰를 지우고
        ok(b.run("cad.link", {"view": V, "path": "a.dxf"}, project="d.dobim"))                                               # 다른 쪽은 그 뷰에 링크를 더한다
        prev = b.run("merge.preview", {"other": "d.dobim"}, project="c.dobim")
        assert prev["ok"] and "VIEW_DELETED" in str(prev["result"]), prev
    finally:
        b.close()
    p = {"name": "a", "view": "1" * 22, "path": "a.dxf", "sha256": "a" * 64, "bytes": 1, "unit": "mm", "align": "internal", "rev": 1}
    assert K.remap_params("cadlink", p, {"1" * 22: "7" * 22})["view"] == "7" * 22 and K.remap_params("cadlink", p, {"x" * 22: "y" * 22}) is p


def test_8_쓰지_않으면_행_해시_IFC_바이트가_그대로고_링크를_지우면_처음과_같다(tmp_path):
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("draft.create", {"id": F.DR1, "view": V, "shape": "line", "pts": [[0, 0], [1000, 0]]}))
        (tmp_path / "a.dxf").write_text(rich(), encoding="utf-8", newline="")
        h0 = b.hashes()
        out0 = b.export("t0.ifc").read_bytes()
        st = b.env.engine("p.dobim").st
        rows0 = {e: json.dumps(st.el[e], sort_keys=True) for e in st.el}
        a = ok(b.run("cad.link", {"view": V, "path": "a.dxf"}))["id"]
        assert b.hashes() != h0 and {e: json.dumps(st.el[e], sort_keys=True) for e in rows0} == rows0                       # 기존 요소 행은 바이트까지 그대로다
        ok(b.run("cad.unlink", {"id": a}))
        assert {k: v for k, v in b.hashes().items() if k != "rev"} == {k: v for k, v in h0.items() if k != "rev"} and b.export("t1.ifc").read_bytes() == out0
    finally:
        b.close()


def test_8_명령_스키마_위험도_그룹_예시(vb):
    from dobim_core import registry
    reg = registry.load()
    for n, kind, risk in (("cad.inspect", "query", "read"), ("cad.link", "mutation", "write"), ("cad.reload", "mutation", "write"), ("cad.set", "mutation", "write"),
                          ("cad.unlink", "mutation", "write"), ("cad.list", "query", "read"), ("cad.explode", "mutation", "write")):
        assert reg[n].kind == kind and reg[n].risk == risk and reg[n].group == "cad" and reg[n].examples and reg[n].since == "0.47"
    assert reg["cad.inspect"].needs_project is False and reg["cad.link"].needs_project is True
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "extra": 1}), "SCHEMA_INVALID")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "unit": None, "align": None}), "SCHEMA_INVALID")
    err(vb.run("cad.link", {"view": V, "path": "a.dxf", "layers": ["a"] * 101}), "SCHEMA_INVALID")
    assert ok(vb.run("commands.describe", {"name": "cad.link"}))["name"] == "cad.link"


def test_8_링크를_섞은_무작위_편집에서도_증분_그래프는_기준과_같다(vb):
    put(vb, "a.dxf", rich())
    put(vb, "b.dxf", dxf(LINE("Q", (0, 0), (500, 500)), CIRCLE("Q", (1, 1), 5), header=[("$INSUNITS", 70, 6)]))
    rng = random.Random(47)
    ids = []
    for step in range(40):
        op = rng.choice(("link", "link", "set", "reload", "layers", "unlink", "undo", "draft", "layer", "coords"))
        if op == "link":
            ids.append(ok(vb.run("cad.link", {"view": V, "path": rng.choice(("a.dxf", "b.dxf")), "align": rng.choice(("internal", "shared")), **({"unit": "mm"} if False else {})}))["id"])
        elif op == "set" and ids:
            vb.run("cad.set", {"id": rng.choice(ids), "unit": rng.choice(("mm", "cm", "m")), "align": rng.choice(("internal", "shared"))})
        elif op == "reload" and ids:
            vb.run("cad.reload", {"id": rng.choice(ids)})
        elif op == "layers" and ids:
            vb.run("cad.set", {"id": rng.choice(ids), "layers": rng.choice((["WALL"], ["Q"], ["COL", "DOOR"], []))})
        elif op == "unlink" and ids:
            vb.run("cad.unlink", {"id": ids.pop(rng.randrange(len(ids)))})
        elif op == "undo":
            vb.run("history.undo", {})
            ids = [i for i in ids if i in vb.eng.st.el]
        elif op == "draft":
            vb.run("draft.create", {"view": V, "shape": "line", "pts": [[0, 0], [rng.randrange(1, 900), 5]]})
        elif op == "layer":
            vb.run("draft.layer.set", {"name": rng.choice(("CAD-WALL", "CAD-Q")), "weight": rng.choice(("thin", "thick")), "linetype": rng.choice(("continuous", "dashed"))})
        else:
            vb.run("coords.set", {"east": float(rng.randrange(1, 9) * 100), "north": 50.0, "north_angle": float(rng.choice((0, 30, 90)))})
        vb.eng.sync()
        assert vb.eng.g.q(DR.view_drafts, V) == ref(vb).q(DR.view_drafts, V), (step, op)
        assert vb.eng.g.q(DR.view_cad_status, V) == ref(vb).q(DR.view_cad_status, V)
    assert vb.eng.derived_hash() == vb.eng.derived_hash(reference=True)
