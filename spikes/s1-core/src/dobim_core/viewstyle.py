# SPDX-License-Identifier: MPL-2.0
"""뷰 시각 스타일(Visual Style) (W2 마흔두 번째 PR, VIS-04).

Revit 의 시각 스타일은 뷰마다 와이어프레임·은선·음영 같은 표시 방식을 고른다. 모델 요소와 내부 값은 바뀌지 않고 그 뷰의 그리기 방식만 바뀐다.
DoBIM 의 값(`kinds.VIEW_STYLES`):
  - hidden    : 지금 방식(은선 처리된 선 + 절단면 회색 채움). **기본값이고 키를 저장하지 않는다**(설정하지 않은 뷰·프로젝트는 저장·도면·IFC 바이트가 이전과 같다).
  - wireframe : 가려진 선을 지우지 않는다(단면·입면은 숨은 선 "hid" 를 파선으로 더한다: 기존 LN-03 숨은 선 규칙 그대로) + 면 채움 없음.
  - shaded    : 면을 요소 색으로 채운다. 평면·단면은 절단면 채움을 요소 색으로, 단면·입면은 보이는 앞면(벽·슬래브·계단·지붕·기둥·보·기초·커튼월)도 칠한다.
  - consistent: 일관된 색상(Consistent Colors): 음영과 같되 재료 색을 쓰지 않고 범주 색만 쓴다(같은 범주는 어느 뷰에서나 같은 색: 조명·재료 차이 없음). 재정의 색은 따른다.
뷰가 템플릿을 따르면 템플릿의 style 을 쓴다(가시성·필터와 같은 규칙: 뷰 자신의 값은 무시, 템플릿에 없으면 hidden).

채움 색 우선순위(위가 이긴다): ① 뷰 가시성·그래픽 재정의(VG)의 색(하프톤이면 흰색 쪽으로 절반) ② 재료 외관 정의(matdef)의 색 ③ 기본 재료 표(appearance.material_rgb) ④ 범주 색 ⑤ 고정 회색(일관된 색상은 ②③ 을 건너뛴다).
면의 앞뒤 순서는 깊이(뷰 방향 가장 앞 w) 내림차순으로 칠하는 화가 알고리즘이다(가까운 것이 나중에 덮는다).

이 모듈은 ifcopenshell 을 import 하지 않는다. 질의는 그래프 질의(g.q)라 바뀐 요소·뷰만 다시 계산된다.
"""
from __future__ import annotations

from dobim_core import appearance as AP
from dobim_core import drawing as D
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core import scene as SC
from dobim_core import viewvg as VG

STYLES = K.VIEW_STYLES
DEFAULT = "hidden"
GRAY = "#cfcfcf"                                                   # 고정 회색(이전 절단면 채움 색)
CAT_COLOR = {"wall": "#d8d2c4", "door": "#b9936c", "finst": "#b4bac0", "slab": "#c9c9c4", "stair": "#bdb7aa", "railing": "#9aa0a6",
             "elevator": "#a4aab0", "roof": "#b07a6a", "solid": "#cdcdcd", "curtwall": "#b3cde0", "beam": "#b9b9b4",
             "foundation": "#b0a99b", "foreign": "#d3d3d3", "wallsweep": "#d0c8b8"}   # 범주 색(재료 색이 없을 때)
MERGE_EPS = 1.0                                                    # 같은 띠의 이웃 면을 잇는 s 방향 허용(mm)


def style_of(p, tp=None) -> str:
    """뷰 params(p) 와 그 뷰가 따르는 템플릿 params(tp, 없으면 None) -> 지금 적용되는 스타일. 템플릿이 있으면 템플릿 것이다."""
    src = p if tp is None else tp
    s = src.get("style")
    return s if s in K.STYLE_STORED else DEFAULT


def view_style(g, v) -> str:
    """뷰에 적용되는 시각 스타일(템플릿을 따르면 템플릿 것). 뷰가 아니거나 설정이 없으면 hidden."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return DEFAULT
    tp = None
    t = row["params"].get("template")
    if t is not None:
        tr = Q.el(g, t)
        if tr is not None and tr["kind"] == "vtemplate":   # 지워진 템플릿(병합이 남긴 끊긴 참조)은 없는 것으로 본다(viewvg.view_settings 와 같다)
            tp = tr["params"]
    return style_of(row["params"], tp)


def all_matdefs(g):
    """재료 외관 정의 행 id(정렬)."""
    out = []
    for b in range(Q.NB):
        out.extend(Q.bucket_ids(g, "matdef", b))
    return tuple(sorted(out))


def matdef_colors(g):
    """{재료 이름: "#rrggbb"} 를 정렬한 튜플. 정의가 없으면 빈 값(기본 재료 표를 쓴다)."""
    out = []
    for i in g.q(all_matdefs):
        r = Q.el(g, i)
        if r is not None and r["kind"] == "matdef":
            c = r["params"]["color"]
            out.append((r["params"]["name"], "#%02x%02x%02x" % (int(c[0]), int(c[1]), int(c[2]))))
    return tuple(sorted(out))


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(x) for x in rgb)


def face_color(g, v, kind, e, mats, consistent=False) -> str | None:
    """요소 하나의 채움 색(우선순위는 모듈 설명). 가시성 재정의로 숨긴 요소는 None. consistent 이면 재료 색을 건너뛴다."""
    o = dict(g.q(VG.el_override, v, kind, e) or ())
    if o.get("hidden"):
        return None
    c = o.get("color")
    if c is None and not consistent:
        name = g.q(_material_name, e)
        c = mats.get(name) if isinstance(name, str) else None
        if c is None and isinstance(name, str):
            rgb = AP.material_rgb(name)
            c = _hex(rgb) if rgb is not None else None
    if c is None:
        c = CAT_COLOR.get(kind, GRAY)
    return VG._half(c) if o.get("halftone") else c


def _material_name(g, e):
    row = Q.el(g, e)
    if row is None or row["kind"] in Q.NON_IFC_KINDS:
        return None
    return g.q(Q.material, e)


# 단면·입면에서 앞면을 칠할 요소: (scene 종류, 범위 질의, 가림 조각 질의). 조각 = (z0, z1, 다각형(s, w)) 의 속이 찬 수직 기둥 조각이다.
_FACE_SOURCES = (("wall", D.scope_walls, D.vpieces), ("fam", D.scope_fams, D._fam_vpieces), ("slab", D.scope_slabs, D._slab_vpieces),
                 ("stair", D.scope_stairs, D._stair_vpieces), ("roof", D.scope_roofs, D._roof_solid_vpieces), ("solid", D.scope_solids, D._solid_vpieces),
                 ("curtwall", D.scope_curtains, D.curtain_vpieces), ("beam", D.scope_beams, D._beam_vpieces), ("foundation", D.scope_found, D._found_vpieces))


def _element_faces(g, v, fn, e):
    """요소의 앞면 사각형들 [(깊이, z0, s0, s1)]: 같은 높이 띠의 조각은 s 범위를 합치고(이웃이 맞닿으면 이음), 깊이는 가장 앞 w 다."""
    bands: dict = {}
    for z0, z1, poly in g.q(fn, v, e):
        ss = [p[0] for p in poly]
        bands.setdefault((z0, z1), []).append((min(ss), max(ss), min(p[1] for p in poly)))
    out = []
    for (z0, z1), ivs in sorted(bands.items()):
        ivs.sort()
        cur = None
        for s0, s1, w in ivs:
            if cur is not None and s0 <= cur[1] + MERGE_EPS:
                cur = [cur[0], max(cur[1], s1), min(cur[2], w)]
            else:
                if cur is not None:
                    out.append((cur[2], z0, z1, cur[0], cur[1]))
                cur = [s0, s1, w]
        if cur is not None:
            out.append((cur[2], z0, z1, cur[0], cur[1]))
    return out


def _round_poly(poly):
    return tuple((round(p[0], 3), round(p[1], 3)) for p in poly)


def shade_items(g, v, consistent=False):
    """음영 뷰(consistent 이면 일관된 색상)의 채움 목록: ((색, 다각형), ...)을 칠하는 순서로. 먼저 보이는 앞면(단면·입면: 깊이가 먼 것부터), 그다음 절단면 채움(요소 색, 평면·단면).
    배치도·범례·제도 뷰는 면이 없어 빈 값이다. 잘라내기(crop)가 있으면 같은 함수(_crop_polys)로 자른다."""
    cfg = g.q(D.view_cfg, v)
    if cfg is None or cfg[0] == "site":
        return ()
    mats = dict(g.q(matdef_colors))
    crop = g.q(D.view_opts, v).get("crop")
    faces = []   # (깊이, 순번, 색, 다각형)
    if cfg[0] != "plan":
        n = 0
        for kind, scope, fn in _FACE_SOURCES:
            for e in g.q(scope, v):
                col = face_color(g, v, Q.el(g, e)["kind"], e, mats, consistent)
                if col is None:
                    continue
                for depth, z0, z1, s0, s1 in g.q(_element_faces, v, fn, e):
                    poly = _round_poly(((s0, z0), (s1, z0), (s1, z1), (s0, z1)))
                    if crop is not None:
                        cl = D._crop_polys((poly,), crop)
                        if not cl:
                            continue
                        poly = cl[0]
                    faces.append((depth, n, col, poly))
                    n += 1
    faces.sort(key=lambda f: (-f[0], f[1]))   # 먼 것부터(깊이 내림차순), 같으면 만든 순서
    out = [(c, p) for _d, _n, c, p in faces]
    for kind, e, _ml, fl, _tx, _its, _bb in g.q(SC.view_scene, v):   # 절단면 채움: scene 이 요소별 채움(잘라내기 적용 뒤)을 이미 갖고 있다
        if not fl or kind in K.VG_ANNO_CATS or kind == "view":
            continue
        col = face_color(g, v, kind, e, mats, consistent)
        if col is None:
            continue
        out.extend((col, poly) for poly in fl)
    return tuple(out)


def styled(ctx, vid, style, plain, detail, hidden, hier):
    """기본이 아닌 스타일의 내보내기 데이터. plain 은 commands._render_view_plain(이전 경로 그대로)이다."""
    if style == "wireframe":
        data = plain(ctx, vid, detail, True, hier)   # 가려진 선을 지우지 않는다: 숨은 선(hid)을 더한다
        return dict(data, fills=())                  # 면 채움 없음
    data = plain(ctx, vid, detail, hidden, hier)
    return dict(data, fills=(), shade=ctx.g.q(shade_items, vid, style == "consistent"))


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_style, _element_faces, shade_items})
