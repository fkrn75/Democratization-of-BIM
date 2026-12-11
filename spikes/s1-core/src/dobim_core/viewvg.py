# SPDX-License-Identifier: MPL-2.0
"""뷰 가시성·그래픽 재정의(VIEW-13)·뷰 필터(VIEW-14)·뷰 템플릿(VIEW-15)을 도면에 건다 (W1 1-C).

뷰(또는 뷰가 따르는 템플릿)에 vg·filters 가 없으면 이 모듈은 아무것도 하지 않는다(view_settings 가 None): 도면은 이전과 바이트까지 같다.
있으면 평면 GUI 장면(scene.view_scene)의 요소별 분해를 그대로 쓴다. 요소마다 재정의를 정하고
  - 숨김(hidden)이면 그 요소의 선분·채움·문자를 뺀다.
  - 색·굵기·하프톤이 있으면 그 요소의 선분을 굵기·색이 박힌 그림 항목("line", 요소 id, "VG", 굵기, 색, ...)으로 옮기고, 색·하프톤이면 채움도
    ("fill", 요소 id, "VG", 색, 다각형)으로 옮긴다. 이 항목은 2D 작도 항목과 같은 모양이라 SVG·PDF·PNG·DXF·시트가 그대로 그린다.
  - 재정의가 없는 요소는 이전처럼 등급 선분으로 남는다(merge_lines 로 다시 합친다).
재정의 = 범주 재정의(vg[종류]) 위에 걸리는 필터 재정의를 덮는다. 필터는 목록의 위가 우선이다(Revit 의 필터 순서와 같다).
숨긴 요소는 다른 요소의 가림·이웃 판정에서도 뺀다(drawing.occ_scope): 위상·디자인 옵션이 숨긴 요소는 W2 예순세 번째 PR 부터, 범주·필터(VG)로 숨긴 요소는
W2 예순여덟 번째 PR 부터(hide_kinds·vg_hidden_pred, baseline.md 127절). 색·굵기·하프톤처럼 그려지지만 모양만 바뀌는 재정의는 가림에 그대로 참여한다.
숨긴 요소는 GUI 장면(shown_scene: view.scene·view.pick·geom.snap)과 장면의 절단선 합집합(scene.view_scene)에서도 빠진다: W2 예순아홉 번째 PR 부터(row_hidden_pred, baseline.md 128절).
숨은 요소를 가리키는 주석(태그·연관 치수)도 그리지 않는다: 위상·옵션이 숨기는 요소는 W2 예순한·예순두 번째 PR 부터, 범주·필터(VG)로 숨긴 요소는 W2 일흔 번째 PR 부터
(annot_hidden, annot.view_annots, baseline.md 129절). 대상이 없는 자유 주석(2D 작도)은 영향이 없다.
단면·입면의 문 선분은 벽 선분에 섞여 있어 벽을 따른다.
모든 함수는 그래프 질의(g.q)라 바뀐 요소·뷰만 다시 계산된다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from dobim_core import annot as AN
from dobim_core import drawing as D
from dobim_core import kinds as K
from dobim_core import phases as PH
from dobim_core import queries as Q
from dobim_core import scene as SC
from dobim_core import viewopt as OPV
from dobim_core import viewphase as PHV

CLS_W = {"cut": 0.50, "cutn": 0.35, "proj": 0.18, "symbol": 0.25, "hatch": 0.09}   # 등급의 기본 굵기(drawing_export.STYLE 과 같다)
CLS_C = {"symbol": "#333333", "hatch": "#555555"}                                     # 등급의 기본 색(없으면 검정)
FILL_C = "#cfcfcf"                                                                    # 절단면 채움 기본 색(drawing_export 와 같다)
LAYER = "VG"                                                                          # 재정의 항목의 층 이름(DXF 층)
_STYLE_KEYS = frozenset(("color", "cut_weight", "proj_weight", "halftone", "dash"))   # dash: 위상(철거)만 만드는 내부 재정의(사용자 재정의 키가 아니다)
DASH_PATTERN = (3.0, 1.5)   # 파선 마디(용지 mm): 2D 작도의 dashed 선종류와 같다(drafting.LINETYPE_MM)


def view_settings(g, v):
    """뷰에 걸리는 (vg, filters) 또는 None(아무 설정도 없다). 템플릿이 있으면 템플릿 것을 쓴다(뷰 자신의 값은 무시)."""
    row = Q.el(g, v)
    if row is None or row["kind"] != "view":
        return None
    src = row["params"]
    t = src.get("template")
    if t is not None:
        tr = Q.el(g, t)
        if tr is not None and tr["kind"] == "vtemplate":   # 지워진 템플릿(병합이 남긴 끊긴 참조)은 없는 것으로 본다
            src = tr["params"]
    vg, fl = src.get("vg"), src.get("filters")
    if not vg and not fl:
        return None
    return (vg or {}, tuple(fl or ()))


def field_value(g, kind, eid, field):
    """필터 규칙이 묻는 요소 값(글). 값이 없으면 None. 태그 필드와 같은 계산을 쓴다(annot._field)."""
    row = Q.el(g, eid)
    if row is None:
        return None
    if field.startswith("pset:"):
        ps, _, pr = field[5:].partition(".")
        v = Q.psets(g, eid).get(ps, {}).get(pr)
        return None if v is None else str(v)
    if kind in AN.TAG_ALLOWED and field in AN.TAG_ALLOWED[kind]:
        try:
            v = AN._field(g, kind, eid, row, field)
        except (AN._NonFinite, KeyError, TypeError, IndexError, ValueError):
            return None
        return None if v in (None, "-") else str(v)
    if field == "name":
        n = row["params"].get("name")
        return n if isinstance(n, str) and n else None
    if field == "ifc_class":
        return K.FIXED_IFC_CLASS.get(kind) or row.get("ifc_class") or None
    return None


def rule_ok(val, op, want) -> bool:
    """규칙 하나. 값이 없는 요소는 has·missing·ne 밖에서는 맞지 않는다. 글 비교는 대소문자를 가리지 않는다."""
    if op == "has":
        return val is not None
    if op == "missing":
        return val is None
    if val is None:
        return op in ("ne", "not_contains")
    if op in K.VG_NUM_OPS:
        a, b = K.vg_num(val), K.vg_num(want)
        if a is None or b is None:
            return False
        return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]
    s, w = val.casefold(), want.casefold()
    if op in ("eq", "ne"):
        a, b = K.vg_num(val), K.vg_num(want)
        same = (a == b) if a is not None and b is not None else s == w
        return same if op == "eq" else not same
    if op == "contains":
        return w in s
    if op == "not_contains":
        return w not in s
    return s.startswith(w)   # begins


def filter_hits(g, kind, eid, f) -> bool:
    return kind in f["cats"] and all(rule_ok(g.q(field_value, kind, eid, r["field"]), r["op"], r["value"]) for r in f["rules"])


def el_override(g, v, kind, eid):
    """요소 하나의 재정의(정렬된 (키, 값) 튜플) 또는 None. 범주 재정의 위에 걸리는 필터를 아래에서 위로 덮는다(위가 이긴다).
    뷰에 위상 설정이 있으면(W2 예순 번째 PR, VIEW-22) 가장 아래에 위상의 기본 재정의(기존 회색·철거 파선)를 깔고 그 위에 범주·필터 재정의가 덮는다:
    같은 키(색)는 사용자 재정의가 이기고, 위상 필터가 보이지 않게 정한 요소는 사용자 재정의와 상관없이 숨긴다(재정의로 되살릴 수 없다)."""
    s = g.q(view_settings, v)
    if kind in PH.REFERENCE_KINDS:   # 기준·주석 요소(통심선·참조 평면·모델 선·문자)는 위상 필터·위상 그래픽·옵션 숨김을 받지 않는다(W2 예순네 번째 PR). 범주·필터 재정의(VG)는 이전처럼 받는다
        ph = ho = None
        he = eid
    else:
        he = PHV.follow(g, eid) if kind in PH.HOST_FOLLOW_KINDS else eid   # 벽 스윕·리빌 행은 호스트 벽의 위상·옵션으로 판정한다(W2 예순다섯 번째 PR). 범주·필터 재정의는 스윕 자신이 받는다
        ph = PHV.override_of(g, v, he)
        ho = g.q(OPV.hidden_set, v)   # 디자인 옵션(W2 예순두 번째 PR, VIEW-23): 이 뷰가 고르지 않은 옵션의 요소는 위상·재정의와 상관없이 숨긴다(재정의로 되살릴 수 없다). 숨길 요소가 없으면 None
    if s is None and ph is None and ho is None:
        return None
    if (ph is not None and not ph[0]) or (ho is not None and he in ho):
        return (("hidden", True),)
    vg, fl = s if s is not None else ({}, ())
    o = dict(ph[1]) if ph is not None else {}
    o.update(vg.get(kind, {}))
    if kind in K.VG_FILTER_CATS:
        for f in reversed(fl):
            if filter_hits(g, kind, eid, f):
                o.update({k: x for k, x in f.items() if k in K.VG_OVR_KEYS})
    return tuple(sorted(o.items())) or None


def _half(c: str) -> str:
    """하프톤: 색을 흰색 쪽으로 절반 옮긴다."""
    r, gg, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    return "#%02x%02x%02x" % ((r + 255) // 2, (gg + 255) // 2, (b + 255) // 2)


def line_style(o: dict, cls: str):
    """재정의 o 아래에서 등급 cls 선분의 (굵기 mm, 색)."""
    w = o.get("cut_weight") if cls in ("cut", "cutn") else o.get("proj_weight")
    w = CLS_W.get(cls, CLS_W["proj"]) if w is None else w
    c = o.get("color") or CLS_C.get(cls, "#000000")
    return w, (_half(c) if o.get("halftone") else c)


def annot_kind(it) -> str:
    """주석 그림 항목의 범주(scene.view_scene 과 같은 규칙)."""
    return "dim" if it[0] in ("dim", "adim") else (it[0] if it[0] == "tag" else it[2])


def hide_kinds(g, v):
    """뷰 VG(범주 숨김·필터 숨김)가 숨길 수 있는 요소 종류의 frozenset 또는 None(숨기는 설정이 없다)(W2 예순여덟 번째 PR, baseline.md 127절).
    범주 재정의에 hidden 이 있는 모델 범주와, hidden 이 있는 필터가 거는 범주를 모은다. 색·굵기·하프톤만 바꾸는 재정의는 요소를 그리므로 여기에 들지 않는다.
    가림 판정(drawing.occ_scope)이 이 종류의 요소만 el_override 로 묻는다: 숨기는 설정이 없는 뷰는 요소마다 묻는 일이 없다."""
    s = g.q(view_settings, v)
    if s is None:
        return None
    vg, fl = s
    kinds = {c for c, o in vg.items() if o.get("hidden") and c in K.VG_MODEL_CATS}
    for f in fl:
        if f.get("hidden"):
            kinds.update(f["cats"])
    return frozenset(kinds) or None


def vg_hidden_pred(g, v, kind):
    """뷰 VG 가 종류 kind 의 요소를 그리지 않는가 판정 함수 e -> bool, 또는 None(그 종류를 숨기는 설정이 없다)(W2 예순여덟 번째 PR).
    판정은 그림이 요소를 빼는 함수 el_override(vg_view 가 쓴다)의 hidden 이라 "그려지지 않는 것 = 가리지 않는 것"이 된다. 요소마다 부르는 질의 노드는
    el_override 가 이미 vg_view 용으로 만든 것을 같이 쓴다. 반투명·하프톤·색·굵기 재정의는 요소를 그리므로 숨김이 아니다."""
    ks = g.q(hide_kinds, v)
    if ks is None or kind not in ks:
        return None

    def hid(e):
        o = g.q(el_override, v, kind, e)
        return o is not None and ("hidden", True) in o
    return hid


def hide_annos(g, v):
    """뷰 VG 가 숨기는 주석 범주(dim·tag·draft)의 frozenset 또는 None(숨기는 주석 범주가 없다)(W2 예순아홉 번째 PR, baseline.md 128절)."""
    s = g.q(view_settings, v)
    if s is None:
        return None
    return frozenset(k for k in K.VG_ANNO_CATS if s[0].get(k, {}).get("hidden")) or None


def annot_hidden(g, v, a, ks) -> bool:
    """뷰 v 에서 주석 a(태그·치수)가 가리키는 요소 중 뷰 VG(범주·필터)가 숨기는 것이 있는가(W2 일흔 번째 PR, baseline.md 129절). ks = hide_kinds(g, v)(None 이 아닌 값).
    규약(Revit 관례): 태그는 대상이 숨으면 함께 숨고, 연관 치수는 참조 하나라도 숨으면 숨는다. 판정은 그림이 요소를 빼는 함수 el_override 의 hidden 이라 "그려지지 않는 요소의 주석은 그리지 않는다"가 된다.
    숨기는 종류가 아닌 대상(레벨·다른 범주 요소)은 묻지 않는다: 위상·옵션이 숨기는 요소의 주석 거르기(viewphase.annot_hidden·viewopt.annot_hidden)는 이전처럼 따로 거치고
    이 판정은 VG 숨김만 더한다. 질의 노드를 따로 만들지 않는 보통 함수다(부른 질의 view_annots 의 의존으로 기록된다)."""
    row = Q.el(g, a)
    if row is None or row["kind"] not in ("tag", "dim"):
        return False
    for e in PHV.annot_targets(row):
        t = Q.el(g, e)
        if t is None or t["kind"] not in ks:
            continue
        o = g.q(el_override, v, t["kind"], e)
        if o is not None and ("hidden", True) in o:
            return True
    return False


def row_hidden_pred(g, v):
    """장면 행 (종류, id) -> 그려지지 않는가 판정 함수, 숨기는 설정이 없으면 None(W2 예순아홉 번째 PR, baseline.md 128절).
    그림(vg_view)이 행을 빼는 판정과 같다: 위상 필터·디자인 옵션(drawing._hidden_pred: 기준 요소는 면제, 벽 스윕·리빌 행은 호스트 벽으로 판정)과
    뷰 VG(범주·필터 숨김: el_override 의 hidden, 숨기는 종류만 요소마다 묻는다)와 숨긴 주석 범주(dim·tag·draft 행). 뷰 단위 그림(종류 "view")은 늘 보인다.
    scene.view_scene(절단선 합집합)·shown_scene(GUI 장면)이 쓴다. 호출한 질의의 의존으로 기록된다."""
    hid = D._hidden_pred(g, v)
    ks = g.q(hide_kinds, v)
    ha = g.q(hide_annos, v)
    if hid is None and ks is None and ha is None:
        return None

    def f(kind, e):
        if kind == "view":
            return False
        if kind in K.VG_ANNO_CATS:
            return ha is not None and kind in ha
        if hid is not None and kind not in PH.REFERENCE_KINDS and hid(PHV.follow(g, e) if kind in PH.HOST_FOLLOW_KINDS else e):
            return True
        if ks is not None and kind in ks:
            o = g.q(el_override, v, kind, e)
            return o is not None and ("hidden", True) in o
        return False
    return f


def shown_scene(g, v):
    """GUI 가 쓰는 뷰 장면(view.scene·view.pick·geom.snap): scene.view_scene 에서 그려지지 않는 요소의 행을 뺀 것. 위상 필터·디자인 옵션이 숨기는 요소는 W2 예순세 번째 PR 부터,
    뷰 VG(범주 숨김·필터 숨김)와 숨긴 주석 범주(dim·tag·draft)는 W2 예순아홉 번째 PR 부터(baseline.md 128절): 보이지 않는 요소를 집거나 거기에 스냅하지 않는다.
    판정은 내보내기 그림(vg_view)과 같은 row_hidden_pred 다. 숨긴 치수 범주면 뷰 단위 행에 딸린 뷰 치수(배치도·계단·승강기)도 뺀다.
    색·굵기·하프톤 재정의는 요소를 그리므로 걸지 않는다(원본을 낸다). 숨길 것이 없으면 view_scene 값을 그대로 돌려준다(이전 경로와 같다)."""
    sc = g.q(SC.view_scene, v)
    hid = row_hidden_pred(g, v)
    if hid is None:
        return sc
    ha = g.q(hide_annos, v)
    out = []
    for t in sc:
        if hid(t[0], t[1]):
            continue
        if ha is not None and "dim" in ha and t[0] == "view" and t[5]:   # 뷰 단위 행에 붙은 치수만 뺀다(선·문자는 남는다)
            t = t[:5] + ((), SC._bbox(t[2], t[3], t[4]))
            if not (t[2] or t[3] or t[4]):
                continue
        out.append(t)
    return sc if len(out) == len(sc) and all(a is b for a, b in zip(out, sc)) else tuple(out)


def vg_view(g, v, hier=False):
    """재정의를 건 뷰 그림: (선분, 채움, 문자, 재정의 항목, 숨긴 주석 범주, 개수{"hidden", "styled"}) 또는 None(설정 없음).
    hier 이면 비내력벽 절단선을 "cutn" 으로 나눈다(view_lines_hier 와 같은 규칙)."""
    s = g.q(view_settings, v)
    ph = g.q(PHV.view_phase, v)
    if s is None and ph is None and g.q(OPV.hidden_set, v) is None:   # 디자인 옵션이 숨기는 요소가 있는 뷰도 재정의가 걸린 뷰로 본다(W2 예순두 번째 PR)
        return None
    vg = s[0] if s is not None else {}
    scale = Q.el(g, v)["params"]["scale"] if ph is not None else 1.0   # 철거 파선 마디는 뷰 축척을 곱한 모델 mm 다
    nb = frozenset(g.q(D.foreign_nonbearing)) if hier else frozenset()
    lines, fills, labels, items = [], [], [], []
    n_hidden = n_styled = 0
    for kind, e, ml, fl, tx, _its, _bb in g.q(SC.view_scene, v):
        if kind in K.VG_ANNO_CATS:   # 2D 작도·주석은 호출자가 원래 질의로 그리고 범주 숨김만 건다
            continue
        if kind == "view":   # 뷰 단위 그림(대지·표지판·지반선·치수 문자)
            lines.extend(ml)
            labels.extend(tx)
            continue
        oo = g.q(el_override, v, kind, e)
        o = dict(oo) if oo else {}
        if o.get("hidden"):
            n_hidden += 1
            continue
        if hier and ((kind == "wall" and g.q(D.is_nonbearing, e)) or (kind == "foreign" and e in nb)):
            ml = tuple(("cutn",) + ln[1:] if ln[0] == "cut" else ln for ln in ml)
        labels.extend(tx)
        if _STYLE_KEYS & set(o):
            n_styled += 1
            if o.get("dash"):   # 위상 철거(W2 예순 번째 PR): 외곽선만 파선 조각으로 나눠 그린다(채움·해치선은 그리지 않는다)
                from dobim_core import drafting as DRF
                for ln in ml:
                    if ln[0] == "hatch":
                        continue
                    w, c = line_style(o, ln[0])
                    for x0, y0, x1, y1 in DRF.dash_path([(ln[1], ln[2]), (ln[3], ln[4])], DASH_PATTERN, scale):
                        items.append(("line", e, LAYER, w, c, x0, y0, x1, y1))
                continue
            for ln in ml:
                w, c = line_style(o, ln[0])
                items.append(("line", e, LAYER, w, c, ln[1], ln[2], ln[3], ln[4]))
            if "color" in o or o.get("halftone"):
                fc = o.get("color") or FILL_C
                fc = _half(fc) if o.get("halftone") else fc
                items.extend(("fill", e, LAYER, fc, poly) for poly in fl)
            else:
                fills.extend(fl)
        else:
            lines.extend(ml)
            fills.extend(fl)
    hid = frozenset(k for k in K.VG_ANNO_CATS if vg.get(k, {}).get("hidden"))
    return (D.merge_lines(lines), tuple(fills), tuple(labels), tuple(items), hid, {"hidden": n_hidden, "styled": n_styled})


# 뷰를 지우면 뷰에 딸린 질의 노드를 치운다(drawing.forget_views 가 이 집합을 본다)
D.VIEW_SCOPED = D.VIEW_SCOPED | frozenset({view_settings, el_override, vg_view, shown_scene, hide_kinds, hide_annos})
