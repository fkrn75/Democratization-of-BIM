# SPDX-License-Identifier: MPL-2.0
"""W2 일흔 번째 PR 기능 1(숨은 요소를 참조하는 주석, baseline.md 129절).

#138~#144 로 위상·옵션·VG 로 숨은 요소는 그림·가림·절단선·장면·집기·스냅·치수에서 일관되게 빠졌다. 태그·연관 치수는 위상·옵션이 숨기는 요소에 붙은 것만 이미 그리지 않았고
(119.12·121), 뷰 VG(범주 숨김·필터 숨김)로 숨긴 요소의 태그·치수는 그대로 그려졌다. 그래서 그려지지 않는 벽에 태그·치수만 허공에 떠 있었다.
규약(Revit 관례): 태그는 대상이 숨으면 함께 숨고, 연관 치수는 참조 하나라도 숨으면 숨는다. 판정은 요소를 그리지 않는 같은 함수(위상·옵션 숨김 + viewvg.el_override 의 hidden)다.
대상이 없는 자유 주석(2D 작도 문자·선·치수)은 영향이 없다.
1. 재현·규약: VG(범주·필터) 숨김의 태그·치수 / 위상·옵션 숨김은 이미 그렇다(고정) / 세 숨김의 합집합
2. 같은 판정이 닿는 곳: 그림(vg_view 와 같은 view_annots)·장면(view.scene)·집기·스냅·SVG·annot.list
3. 자유 주석은 영향 없음  4. 하위호환(숨김 설정이 없으면 이전과 같음)  5. 증분 == 전체
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import annot as AN
from dobim_core import fixture as F
from dobim_core import scene as SC
from dobim_core import viewvg as VG

LV = F.LV1
WA, WB, WC = (kit.mkid("1", n) for n in (971, 972, 973))      # 굵은 벽(두께 300, VG 필터로 숨긴다) · 얇은 벽 · 얇은 벽
SL = kit.mkid("1", 974)                                         # 슬래브
DR = kit.mkid("2", 971)                                         # 굵은 벽 WA 의 문
WN_ = kit.mkid("3", 971)                                        # 굵은 벽 WA 의 창(패밀리 인스턴스)
VP, VS = kit.mkid("4", 971), kit.mkid("4", 972)                 # 평면 · 단면
THICK = {"name": "굵은 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "250"}]}   # 두께 300 인 WA 만 걸린다
P0, P1 = "기존", "신설"
SET, A, B = "로비 배치", "A안", "B안"


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WA, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 300, "height": 3000, "name": "굵은벽"}))
    ok(s.run("wall.create", {"id": WB, "level": LV, "axis": [0, 4000, 6000, 4000], "thickness": 200, "height": 3000, "name": "얇은벽B"}))
    ok(s.run("wall.create", {"id": WC, "level": LV, "axis": [0, 8000, 6000, 8000], "thickness": 200, "height": 3000, "name": "얇은벽C"}))
    ok(s.run("slab.create", {"id": SL, "level": LV, "boundary": [[8000, 0], [12000, 0], [12000, 3000], [8000, 3000]], "thickness": 200, "name": "슬래브"}))
    ok(s.run("door.place", {"id": DR, "host": WA, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("family.place", {"id": WN_, "family": "window.fixed", "host": WA, "offset": 4000}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000], "depth": 12000, "scale": 100}))
    return s


def mk_tag(s, target, view=VP, **kw):
    return ok(s.run("annot.tag.create", {"view": view, "target": target, "fields": ["name"], **kw}))["id"]


def mk_dim(s, a, b, view=VP):
    """두 벽 축선 사이 연관 치수."""
    return ok(s.run("annot.dim.create", {"view": view, "a": f"wall:{a}#axis", "b": f"wall:{b}#axis"}))["id"]


def drawn(s, view=VP) -> dict:
    """뷰가 그리는 주석 항목 {id: 항목}(고아·무효도 그린다)."""
    s.eng.sync()
    return {it[1]: it for it in s.eng.g.q(AN.view_annots, view)}


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def hide_thick(s, view=VP):
    ok(s.run("view.filter.set", {"id": view, **THICK, "hidden": True}))


def scene(s, view, **kw):
    return ok(s.run("view.scene", {"id": view, "decimals": 0, "limit": 1000, **kw}))


def scene_ids(s, view):
    return {it["id"] for it in scene(s, view)["items"]}


# ---------------------------------------------------------------- 1. VG 숨김의 태그·치수
def test_1_재현_VG_필터로_숨긴_벽의_태그는_대상과_함께_빠진다(tmp_path):
    """이전: WA 는 그려지지 않는데 WA 에 단 태그는 그대로 그려졌다."""
    s = mk(tmp_path / "a.dobim")
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    assert {ta, tb} <= set(drawn(s))
    hide_thick(s)
    got = set(drawn(s))
    assert tb in got and ta not in got                                           # 보이는 벽의 태그는 그대로, 숨은 벽의 태그는 빠진다
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))             # 숨김을 걷으면 돌아온다
    assert ta in drawn(s)
    s.close()


def test_1_재현_VG_범주로_숨긴_종류의_태그가_빠지고_다른_종류는_남는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    tw, ts, td, tf = mk_tag(s, WB), mk_tag(s, SL), mk_tag(s, DR), mk_tag(s, WN_)
    for cat, hidden in (("slab", {ts}), ("door", {td}), ("finst", {tf}), ("wall", {tw})):
        ok(s.run("view.vg.set", {"id": VP, "category": cat, "hidden": True}))
        got = set(drawn(s))
        assert hidden.isdisjoint(got), cat                                        # 숨긴 범주의 태그는 빠진다
        assert {tw, ts, td, tf} - hidden <= got, cat                              # 다른 범주의 태그는 남는다
        ok(s.run("view.vg.set", {"id": VP, "category": cat, "clear": True}))
        assert {tw, ts, td, tf} <= set(drawn(s)), cat                              # 걷으면 모두 돌아온다
    ok(s.run("view.vg.set", {"id": VP, "category": "slab", "hidden": True}))
    assert {tw, td, tf} <= set(drawn(s)) and ts not in drawn(s)                    # 슬래브만 숨기면 벽·문·창의 태그는 남는다
    s.close()


def test_1_재현_연관_치수는_참조_하나라도_숨으면_빠진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    d_ab, d_bc = mk_dim(s, WA, WB), mk_dim(s, WB, WC)
    assert {d_ab, d_bc} <= set(drawn(s))
    hide_thick(s)
    got = set(drawn(s))
    assert d_ab not in got and d_bc in got                                         # 한쪽(WA)이 숨은 치수는 빠지고 둘 다 보이는 치수는 남는다
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))
    assert d_ab in drawn(s)
    s.close()


def test_1_문_창_참조_치수도_범주를_숨기면_빠진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    dd = ok(s.run("annot.dim.create", {"view": VP, "a": f"door:{DR}#center", "b": f"wall:{WB}#axis"}))["id"]
    df = ok(s.run("annot.dim.create", {"view": VP, "a": f"finst:{WN_}#center", "b": f"wall:{WB}#axis"}))["id"]
    assert {dd, df} <= set(drawn(s))
    ok(s.run("view.vg.set", {"id": VP, "category": "door", "hidden": True}))
    assert dd not in drawn(s) and df in drawn(s)
    ok(s.run("view.vg.set", {"id": VP, "category": "finst", "hidden": True}))
    assert df not in drawn(s)
    s.close()


def test_1_통심선_범주를_숨기면_그_통심선을_참조하는_치수도_빠진다(tmp_path):
    """규약의 일관성: 연관 치수는 참조 하나라도 그려지지 않으면 그리지 않는다(통심선·참조 평면 같은 기준 요소도 VG 범주를 숨기면 같다). 위상·옵션은 기준 요소를 면제하므로 거르지 않는다."""
    s = mk(tmp_path / "a.dobim")
    g1, g2 = "g" + "0" * 20 + "2", "g" + "0" * 20 + "3"
    ok(s.run("grid.create", {"id": g1, "name": "G2", "line": [-1000, 2000, 7000, 2000]}))
    ok(s.run("grid.create", {"id": g2, "name": "G3", "line": [-1000, 6000, 7000, 6000]}))
    dg = ok(s.run("annot.dim.create", {"view": VP, "a": f"grid:{g1}#line", "b": f"grid:{g2}#line"}))["id"]   # 평행한 두 통심선 사이 치수
    dw = mk_dim(s, WB, WC)
    assert {dg, dw} <= set(drawn(s))
    ok(s.run("view.vg.set", {"id": VP, "category": "grid", "hidden": True}))
    assert dg not in drawn(s) and dw in drawn(s)
    ok(s.run("view.vg.set", {"id": VP, "category": "grid", "clear": True}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"}))       # 모든 모델 요소(기존)가 숨는 뷰
    assert dg in drawn(s)                                                         # 통심선은 위상 필터의 영향이 없다: 이전 규약 그대로(치수가 남는다)
    s.close()


def test_1_단면_뷰의_태그도_VG_로_숨긴_벽을_따른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("wall.create", {"id": kit.mkid("1", 980), "level": LV, "axis": [3000, 1000, 3000, 3000], "thickness": 300, "height": 3000}))
    tw = mk_tag(s, kit.mkid("1", 980), VS)
    assert tw in drawn(s, VS)
    ok(s.run("view.filter.set", {"id": VS, **THICK, "hidden": True}))
    assert tw not in drawn(s, VS)
    s.close()


def test_1_VG_로_숨긴_주석_범주는_이전처럼_그림에서_거른다(tmp_path):
    """범주 dim·tag 를 통째로 숨기는 것은 이번 PR 이전부터 그림·장면에서 거른다(주석 범주). 대상 숨김과 겹쳐도 같다."""
    s = mk(tmp_path / "a.dobim")
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    ok(s.run("view.vg.set", {"id": VP, "category": "tag", "hidden": True}))
    assert {"tag"} & {it["kind"] for it in scene(s, VP)["items"]} == set()
    hide_thick(s)
    ok(s.run("view.vg.set", {"id": VP, "category": "tag", "clear": True}))
    got = set(drawn(s))
    assert tb in got and ta not in got
    s.close()


# ---------------------------------------------------------------- 위상·옵션 숨김(이전부터 같은 규약: 시험으로 고정)
def mk_phase(path):
    """위상 [기존, 신설]. WA = 철거(신설에서 철거), WB = 신설, WC = 기존. 뷰는 신설 위상·신설만."""
    s = mk(path)
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.set", {"ids": [WA], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WB], "created": P1}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    return s


def test_1_위상_철거_벽의_태그와_치수는_신설만_뷰에서_빠진다_이미_그렇다(tmp_path):
    """요구의 재현 시험 중 위상: 철거 벽의 태그·연관 치수가 '신설만' 뷰에 남는가. 119.12(#135)부터 이미 빠진다: 규약을 고정한다."""
    s = mk_phase(tmp_path / "a.dobim")
    ta, tb, tc = mk_tag(s, WA), mk_tag(s, WB), mk_tag(s, WC)
    d_ab, d_bc = mk_dim(s, WA, WB), mk_dim(s, WB, WC)
    assert {ta, tb, tc, d_ab, d_bc} <= set(drawn(s))                              # 전체 보기: 철거도 그린다
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"}))
    got = set(drawn(s))
    assert got == {tb}, got                                                       # 신설 벽 WB 의 태그만(WC 는 기존이라 숨는다). 한쪽이라도 숨은 치수는 모두 빠진다
    s.close()


def test_1_옵션_숨긴_벽의_태그와_치수도_빠진다_이미_그렇다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": B, "hosted": False}))
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    d_ab, d_bc = mk_dim(s, WA, WB), mk_dim(s, WB, WC)
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": A}))
    got = set(drawn(s))
    assert got == {tb, d_bc}, got
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert {ta, tb, d_ab, d_bc} <= set(drawn(s))
    s.close()


def test_1_위상_옵션_VG_세_숨김은_합집합이다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WC], "set": SET, "option": B, "hosted": False}))
    ts = {w: mk_tag(s, w) for w in (WA, WB, WC)}
    ts[SL] = mk_tag(s, SL)
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": A}))               # WC 숨김(옵션)
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "existing_new"}))   # WA 숨김(철거)
    ok(s.run("view.vg.set", {"id": VP, "category": "slab", "hidden": True}))    # SL 숨김(VG)
    assert set(drawn(s)) == {ts[WB]}                                              # 신설 벽 WB 만 남는다
    s.close()


# ---------------------------------------------------------------- 2. 같은 판정이 닿는 곳
def test_2_장면_집기_스냅은_그림과_같은_주석을_쓴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    d_ab, d_bc = mk_dim(s, WA, WB), mk_dim(s, WB, WC)
    assert {ta, tb, d_ab, d_bc} <= scene_ids(s, VP)
    hide_thick(s)
    ids = scene_ids(s, VP)
    assert {tb, d_bc} <= ids and not ({ta, d_ab} & ids)                          # view.scene
    s.eng.sync()
    assert {t[1] for t in s.eng.g.q(VG.shown_scene, VP) if t[0] in ("tag", "dim")} == {tb, d_bc}
    row = next(t for t in s.eng.g.q(SC.view_scene, VP) if t[1] == ta) if any(t[1] == ta for t in s.eng.g.q(SC.view_scene, VP)) else None
    assert row is None                                                           # 원본 장면(view_scene)도 숨은 대상의 주석 행은 없다(그림과 같은 view_annots)
    r = drawn(s)
    px, py = r[tb][3]                                                            # 보이는 태그 글 자리를 집으면 나온다
    hit = {h["id"] for h in ok(s.run("view.pick", {"id": VP, "x": px, "y": py, "tol": 300}))["items"]}
    assert tb in hit
    s.close()


def test_2_집기는_숨은_대상의_태그를_집지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ta = mk_tag(s, WA)
    px, py = drawn(s)[ta][3]
    assert ta in {h["id"] for h in ok(s.run("view.pick", {"id": VP, "x": px, "y": py, "tol": 300}))["items"]}
    hide_thick(s)
    assert ta not in {h["id"] for h in ok(s.run("view.pick", {"id": VP, "x": px, "y": py, "tol": 300}))["items"]}
    s.close()


def test_2_SVG_내보내기에서_숨은_대상의_태그_글이_빠진다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mk_tag(s, WA)
    mk_tag(s, WB)
    hide_thick(s)
    r = s.run("view.export", {"id": VP, "path": "p.svg"})
    ok(s.run("view.export", {"id": VP, "path": "p.svg"}, confirm=r["error"]["details"]["confirm_token"]))
    svg = (s.path.parent / "p.svg").read_text(encoding="utf-8")
    assert "얇은벽B" in svg and "굵은벽" not in svg
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))
    r = s.run("view.export", {"id": VP, "path": "q.svg"})
    ok(s.run("view.export", {"id": VP, "path": "q.svg"}, confirm=r["error"]["details"]["confirm_token"]))
    assert "굵은벽" in (s.path.parent / "q.svg").read_text(encoding="utf-8")
    s.close()


def test_2_annot_list_가_VG_가_숨긴_주석을_알린다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    d_ab = mk_dim(s, WA, WB)
    hide_thick(s)
    items = {i["id"]: i for i in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert "visible" not in items[tb] and "hidden_by" not in items[tb]
    assert items[ta]["visible"] is False and items[ta]["hidden_by"] == "vg"
    assert items[d_ab]["visible"] is False and items[d_ab]["hidden_by"] == "vg"
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))
    items = {i["id"]: i for i in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert "visible" not in items[ta] and "hidden_by" not in items[ta]
    s.close()


def test_2_hidden_by_는_위상_옵션_VG_순이다(tmp_path):
    """같은 주석이 여러 숨김에 걸리면 이전 키(phase → design_option)가 먼저다: 이전 응답은 그대로이고 VG 는 그 둘이 아닐 때만 나온다."""
    s = mk_phase(tmp_path / "a.dobim")
    ta = mk_tag(s, WA)
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "existing_new"}))
    hide_thick(s)
    it = next(i for i in ok(s.run("annot.list", {"view": VP}))["items"] if i["id"] == ta)
    assert it["visible"] is False and it["hidden_by"] == "phase"
    s.close()


# ---------------------------------------------------------------- 3. 자유 주석은 영향 없음
def test_3_대상이_없는_자유_주석은_숨김의_영향이_없다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("draft.create", {"view": VP, "shape": "text", "pts": [[3000, 2000]], "text": "자유 메모"}))
    ok(s.run("draft.create", {"view": VP, "shape": "line", "pts": [[0, -1500], [6000, -1500]]}))
    ok(s.run("draft.create", {"view": VP, "shape": "dim", "pts": [[0, -2500], [6000, -2500]]}))
    ok(s.run("draft.create", {"view": VP, "shape": "spot_elev", "pts": [[1000, 1000], [1500, 1500]]}))
    before = scene(s, VP)
    kinds0 = [it["kind"] for it in before["items"] if it["kind"] == "draft"]
    assert len(kinds0) == 4
    hide_thick(s)
    ok(s.run("view.vg.set", {"id": VP, "category": "wall", "hidden": True}))
    ok(s.run("view.vg.set", {"id": VP, "category": "slab", "hidden": True}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"}))       # 모든 모델 요소(기존)가 숨는 뷰
    after = scene(s, VP)
    assert [it for it in after["items"] if it["kind"] == "draft"] == [it for it in before["items"] if it["kind"] == "draft"]   # 자유 주석 그림은 그대로
    s.close()


# ---------------------------------------------------------------- 4. 하위호환
def test_4_숨김_설정이_없는_뷰의_주석은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mk_tag(s, WA)
    mk_tag(s, WB)
    mk_dim(s, WA, WB)
    s.eng.sync()
    assert s.eng.g.q(VG.hide_kinds, VP) is None
    ok(s.run("view.vg.set", {"id": VP, "category": "wall", "color": "#c00000"}))   # 색만 건 설정도 숨김이 아니다
    s.eng.sync()
    assert s.eng.g.q(VG.hide_kinds, VP) is None and len(drawn(s)) == 3
    s.close()


def test_4_다른_종류를_숨기는_뷰의_주석은_영향이_없다(tmp_path):
    """벽 태그·치수는 슬래브만 숨기는 뷰에서 그대로다(숨기는 종류만 요소마다 묻는다)."""
    s = mk(tmp_path / "a.dobim")
    ids = {mk_tag(s, WA), mk_tag(s, WB), mk_dim(s, WA, WB)}
    ok(s.run("view.vg.set", {"id": VP, "category": "slab", "hidden": True}))
    assert ids <= set(drawn(s))
    s.close()


def test_4_숨은_대상이_없는_뷰는_새_판정_질의를_만들지_않는다(tmp_path):
    """VG 숨김이 없는 뷰는 주석마다 el_override 를 묻지 않는다(비용이 이전과 같다)."""
    s = mk(tmp_path / "a.dobim")
    mk_tag(s, WA)
    mk_dim(s, WA, WB)
    s.eng.sync()
    assert s.eng.g.q(VG.hide_kinds, VP) is None                                   # 숨기는 설정이 없다: 주석마다 판정하지 않는다
    calls = []
    orig = VG.annot_hidden
    VG.annot_hidden = lambda *a, **k: calls.append(1) or orig(*a, **k)            # 호출 횟수만 센다
    try:
        assert len(s.eng.g.q(AN.view_annots, VP)) == 2 and AN.view_annots(ref(s), VP) == s.eng.g.q(AN.view_annots, VP)
    finally:
        VG.annot_hidden = orig
    assert calls == []
    s.close()


# ---------------------------------------------------------------- 5. 증분 == 전체
def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    mk_tag(s, WA)
    mk_tag(s, WB)
    mk_tag(s, SL)
    mk_dim(s, WA, WB)
    mk_dim(s, WB, WC)
    steps = (lambda: hide_thick(s), lambda: ok(s.run("view.vg.set", {"id": VP, "category": "slab", "hidden": True})),
             lambda: ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]})), lambda: ok(s.run("history.undo", {})),
             lambda: ok(s.run("wall.set", {"id": WB, "thickness": 400})), lambda: ok(s.run("history.undo", {})),
             lambda: ok(s.run("view.vg.set", {"id": VP, "category": "slab", "clear": True})),
             lambda: ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"})))
    for st in steps:
        st()
        s.eng.sync()
        g = s.eng.g
        assert g.q(AN.view_annots, VP) == AN.view_annots(ref(s), VP)
        assert g.q(VG.shown_scene, VP) == VG.shown_scene(ref(s), VP)
    s.close()


def test_5_종속_뷰는_자기_VG_로_부모_주석을_거른다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ta, tb = mk_tag(s, WA), mk_tag(s, WB)
    n = kit.mkid("4", 979)
    ok(s.run("view.duplicate", {"id": VP, "mode": "dependent", "crop": [-1000, -1000, 7000, 5000], "new_id": n}))
    assert {ta, tb} <= set(drawn(s, n))
    hide_thick(s)                                                                 # 종속 뷰는 부모 설정의 복사본을 따른다(같은 트랜잭션에서 맞춘다)
    assert ta not in drawn(s, n) and tb in drawn(s, n)
    s.close()
