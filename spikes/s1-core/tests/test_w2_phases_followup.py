# SPDX-License-Identifier: MPL-2.0
"""W2 예순한 번째 PR(위상 후속, baseline.md 120절).

1. 기능 1(위상 모델 열기 속도): 프로젝트를 열 때(투영 재구성) 속성 효과를 속성 하나마다 API 로 쓰던 것을 (요소, 속성셋) 묶음의 일괄 쓰기로 바꿨다.
   - 재현(이전 동작): 열 때 속성 효과 N 개가 `IfcModel.set_prop` 을 N 번 부른다(느린 경로 = 속성 하나마다 add_pset·edit_pset)
   - 같은 결과: 일괄 쓰기와 예전 경로가 만든 IFC(STEP 글자·엔티티 번호)·모델 해시·IFC4·IFC2X3 내보내기가 GlobalId·시각만 빼고 같다
   - 맡지 못하는 경우(템플릿 속성셋·이미 있는 속성셋·형식 모르는 값·타입 객체·소유자 기록이 생기는 파일)는 아무것도 바꾸지 않고 예전 경로로 간다
합성 데이터만 쓴다."""
import json
import re
import sys

import pytest

import kit
from conftest import ROOT
from dobim_core import annot as AN
from dobim_core import fixture as F
from dobim_core import ifc_model as M
from dobim_core import phases as PH
from dobim_core import viewdefs as VD
from dobim_core import viewphase as PHV

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

N_WALLS = 12


def ok(r):
    assert r["ok"], r
    return r["result"]


def wid(i: int) -> str:
    return "1" + f"{100 + i:021d}"


def mask(f) -> str:
    """IFC 파일(또는 STEP 글)에서 무작위(GlobalId 22자·파일 이름 줄의 시각)만 가린다. 엔티티 번호·속성 값은 그대로 둔다."""
    s = f if isinstance(f, str) else f.to_string()
    s = re.sub(r"'[0-9A-Za-z_$]{22}'", "'G'", s)
    s = re.sub(r"FILE_NAME\([^\n]*", "FILE_NAME", s)
    s = re.sub(r"\b1[78]\d{8}\b", "E", s)

    def srt(m):   # 집합을 훑는 순서가 실행마다 다른 참조 목록(단위·집합 관계 등: 속성 쓰기와 무관)은 정렬해 비교한다. 속성셋 줄(HasProperties 순서)은 그대로 둔다
        return "(" + ",".join(sorted(m.group(1).split(","))) + ")"
    out = []
    for ln in s.splitlines():
        if not re.search(r"=IFC(PROPERTYSET|PROPERTYSINGLEVALUE|RELDEFINESBYPROPERTIES)\(", ln):
            ln = re.sub(r"\(((?:#\d+,)+#\d+)\)", srt, ln)
        out.append(ln)
    return "\n".join(out)


def build(path):
    """벽 N_WALLS 개에 위상·여러 형식 속성·템플릿 속성셋·덮어쓰기·삭제를 섞은 프로젝트를 만들어 닫는다(로그에 속성 효과가 쌓인다)."""
    s = kit.Session(path)
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("phase.add", {"name": "철거"}))
    ids = [wid(i) for i in range(N_WALLS)]
    for i, e in enumerate(ids):
        ok(s.run("wall.create", {"id": e, "level": F.LV1, "axis": [0, 5000 + 400 * i, 3000, 5000 + 400 * i], "thickness": 200, "height": 3000}))
    ok(s.run("phase.set", {"ids": ids[0::2], "created": "신설"}))
    ok(s.run("phase.set", {"ids": ids[1::4], "created": "신설", "demolished": "철거"}))   # 한 요소에 속성 둘(생성·철거)
    ok(s.run("phase.set", {"ids": ids[3:6], "demolished": "신설", "created": "기존"}))
    for i, e in enumerate(ids):
        ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Label", "value": f"구역{i}"}))
        if i % 3 == 0:
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Count", "value": i}))
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Ratio", "value": 0.25 * i}))
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Flag", "value": i % 2 == 0}))
        if i % 4 == 1:
            ok(s.run("pset.set", {"id": e, "pset": "Pset_WallCommon", "prop": "FireRating", "value": "EI60"}))   # 템플릿이 있는 속성셋(예전 경로)
    ok(s.run("pset.set", {"id": ids[2], "pset": "Zone_Data", "prop": "Label", "value": "바뀜"}))   # 덮어쓰기(마지막 값만 남는다)
    ok(s.run("pset.delete", {"id": ids[0], "pset": "Zone_Data", "prop": "Label"}))                    # 삭제(빈 속성셋은 남지 않는다)
    s.close()


def open_with(path, monkeypatch, fast: bool):
    """같은 파일을 일괄 쓰기(fast)·예전 경로로 열어 (세션, 일괄 쓰기 호출 수, set_prop 호출 수) 를 돌려준다."""
    calls = {"add": 0, "set_prop": 0}
    if not fast:
        monkeypatch.setattr(M.IfcModel, "pset_writer", lambda self: None)
    else:
        real_add = M.PsetWriter.add

        def add(self, *a):
            r = real_add(self, *a)
            calls["add"] += bool(r)
            return r

        monkeypatch.setattr(M.PsetWriter, "add", add)
    real_set = M.IfcModel.set_prop

    def set_prop(self, *a, **k):
        calls["set_prop"] += 1
        return real_set(self, *a, **k)

    monkeypatch.setattr(M.IfcModel, "set_prop", set_prop)
    return kit.Session(path, create=False), calls


# ---------------------------------------------------------------- 기능 1
def test_1_재현_이전에는_열_때_속성_효과마다_set_prop_을_불렀다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    s, calls = open_with(p, monkeypatch, fast=False)
    try:
        assert calls["set_prop"] >= 20 and calls["add"] == 0   # 속성 하나마다 느린 경로(위상 5만 요소 모델은 3만 번)
    finally:
        s.close()


def test_1_일괄_쓰기는_set_prop_을_거치지_않고_예전_경로와_같은_IFC를_만든다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    (tmp_path / "b.dobim").write_bytes(p.read_bytes())
    sa, ca = open_with(p, monkeypatch, fast=False)
    old, old_h = mask(sa.eng.ifc.f), {k: v for k, v in sa.eng.hashes().items() if k != "rev"}
    old_psets = {e: sa.eng.ifc.get_psets(e) for e in sa.eng.ifc.ents}
    sa.close()
    monkeypatch.undo()
    sb, cb = open_with(tmp_path / "b.dobim", monkeypatch, fast=True)
    try:
        new = mask(sb.eng.ifc.f)
        assert cb["add"] >= 12 and cb["set_prop"] < ca["set_prop"]     # 일괄이 맡은 묶음은 set_prop 을 거치지 않는다(템플릿 속성셋·덮어쓴 값 등만 남는다)
        assert new == old                                              # 엔티티 번호·글자까지 같다
        assert {k: v for k, v in sb.eng.hashes().items() if k != "rev"} == old_h
        assert {e: sb.eng.ifc.get_psets(e) for e in sb.eng.ifc.ents} == old_psets
        assert "Phasing" in old and "Zone_Data" in old and "EI60" in old
    finally:
        sb.close()


def test_1_일괄과_예전_경로가_내보낸_IFC4_IFC2X3가_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    (tmp_path / "b.dobim").write_bytes(p.read_bytes())
    outs = {}
    for tag, fast in (("old", False), ("new", True)):
        monkeypatch.undo()
        s, _ = open_with(tmp_path / ("a.dobim" if not fast else "b.dobim"), monkeypatch, fast)
        try:
            for schema, name in (("IFC4", f"{tag}4.ifc"), ("IFC2X3", f"{tag}3.ifc")):
                args = {"path": name, "schema": schema}
                r = s.run("ifc.export", args)
                if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
                    r = s.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"])
                assert r["ok"], r
                outs[(tag, schema)] = mask((tmp_path / name).read_bytes().decode("utf-8"))
        finally:
            s.close()
    assert outs[("old", "IFC4")] == outs[("new", "IFC4")]
    assert outs[("old", "IFC2X3")] == outs[("new", "IFC2X3")]
    assert "PHASECREATED" in outs[("new", "IFC4")].upper()


def test_1_일괄과_예전_경로가_닫고_다시_열어도_같다(tmp_path, monkeypatch):
    """일괄 쓰기로 연 프로젝트를 저장하고 다시 열어도(새 효과 하나 뒤) 같은 IFC 다."""
    p = tmp_path / "a.dobim"
    build(p)
    (tmp_path / "b.dobim").write_bytes(p.read_bytes())
    res = []
    for fast in (False, True):
        monkeypatch.undo()
        s, _ = open_with(tmp_path / ("b.dobim" if fast else "a.dobim"), monkeypatch, fast)
        ok(s.run("phase.set", {"ids": [wid(7)], "demolished": "철거"}))
        s.close()
        monkeypatch.undo()
        s2 = kit.Session(tmp_path / ("b.dobim" if fast else "a.dobim"), create=False)
        res.append(mask(s2.eng.ifc.f))
        s2.close()
    assert res[0] == res[1]


# ---------------------------------------------------------------- 기능 3: 태그·치수의 위상 거르기
V = F.V1
ELEV = F.V2
FUT, GONE, NEW = wid(50), wid(51), wid(52)   # 미래(철거 위상에서 지음)·이미 철거(기존에서 철거, 뷰는 신설)·신설


def tview(base):
    """위상 [기존, 신설, 철거] + 평면 뷰(신설 위상·전체 보기) + 벽 3개(미래·이미 철거·신설). 기준 벽 W1~W3 은 모두 기존이다."""
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    ok(base.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(base.run("phase.add", {"name": "신설"}))
    ok(base.run("phase.add", {"name": "철거"}))
    for e, y, nm in ((FUT, 5000, "미래벽"), (GONE, 5600, "철거된벽"), (NEW, 6200, "신설벽")):
        ok(base.run("wall.create", {"id": e, "level": F.LV1, "axis": [0, y, 3000, y], "thickness": 200, "height": 3000, "name": nm}))
    ok(base.run("phase.set", {"ids": [FUT], "created": "철거"}))
    ok(base.run("phase.set", {"ids": [GONE], "created": "기존", "demolished": "기존"}))
    ok(base.run("phase.set", {"ids": [NEW], "created": "신설"}))
    ok(base.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    return base


def mk_tag(s, target, view=V, **kw):
    return ok(s.run("annot.tag.create", {"view": view, "target": target, "fields": ["name"], **kw}))["id"]


def mk_dim(s, a, b, view=V):
    return ok(s.run("annot.dim.create", {"view": view, "a": f"wall:{a}#axis", "b": f"wall:{b}#axis"}))["id"]


def drawn(s, view=V) -> dict:
    """뷰가 그리는 주석 항목 {id: 항목}(고아·무효도 그린다)."""
    s.eng.sync()
    return {it[1]: it for it in s.eng.g.q(AN.view_annots, view)}


def full_graph(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def test_3_재현_위상_설정이_없으면_숨길_요소의_태그도_이전처럼_그린다(base):
    """이전 동작(#135, 119.12): 태그·치수는 위상으로 거르지 않아 미래·이미 철거한 요소의 태그도 그려졌다. 위상 설정이 없는 뷰는 지금도 그렇다."""
    tview(base)
    ts = {e: mk_tag(base, e) for e in (F.W1, FUT, GONE, NEW)}
    ok(base.run("view.phase.set", {"id": V, "clear": True}))
    assert set(ts.values()) <= set(drawn(base))                 # 설정 없음: 모두 그린다(이전과 같다)
    ok(base.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    got = set(drawn(base))
    assert ts[F.W1] in got and ts[NEW] in got                    # 보이는 요소(기존·신설)의 태그는 그대로
    assert ts[FUT] not in got and ts[GONE] not in got            # 미래·이미 철거는 요소도 안 그리므로 태그도 안 그린다


def test_3_위상_필터별로_숨은_요소의_태그를_거른다(base):
    tview(base)
    ts = {e: mk_tag(base, e) for e in (F.W1, FUT, GONE, NEW)}
    ok(base.run("phase.set", {"ids": [F.W2], "demolished": "신설"}))
    t_dem = mk_tag(base, F.W2)                                    # 신설 위상에서 철거(= 철거 표시 요소)
    shown = {}
    for flt in ("all", "new", "existing_new", "demolition"):
        ok(base.run("view.phase.set", {"id": V, "phase": "신설", "filter": flt}))
        got = set(drawn(base))
        shown[flt] = {n for n, t in (("existing", ts[F.W1]), ("new", ts[NEW]), ("demolished", t_dem), ("future", ts[FUT]), ("gone", ts[GONE])) if t in got}
    assert shown == {"all": {"existing", "new", "demolished"}, "new": {"new"}, "existing_new": {"existing", "new"}, "demolition": {"existing", "demolished"}}
    ok(base.run("view.phase.set", {"id": V, "phase": "철거", "filter": "all"}))   # 뷰 위상을 뒤로 옮기면 미래였던 벽이 보인다
    assert ts[FUT] in drawn(base) and ts[GONE] not in drawn(base)


def test_3_치수는_가리키는_요소_중_하나라도_숨으면_그리지_않는다(base):
    tview(base)
    d_ok = mk_dim(base, F.W1, F.W3)
    d_new = mk_dim(base, F.W1, NEW)
    d_fut = mk_dim(base, F.W1, FUT)
    d_gone = mk_dim(base, GONE, NEW)
    got = set(drawn(base))
    assert d_ok in got and d_new in got and d_fut not in got and d_gone not in got
    ok(base.run("phase.set", {"ids": [FUT], "unset": ["created"]}))   # 미래 벽을 첫 위상(기존)으로 되돌리면 치수가 돌아온다
    assert d_fut in drawn(base)


def test_3_annot_list_가_위상이_숨긴_주석을_알린다(base):
    tview(base)
    t_ok, t_fut = mk_tag(base, F.W1), mk_tag(base, FUT)
    items = {i["id"]: i for i in ok(base.run("annot.list", {"view": V}))["items"]}
    assert "visible" not in items[t_ok] and items[t_fut]["visible"] is False and items[t_fut]["hidden_by"] == "phase"
    ok(base.run("view.phase.set", {"id": V, "clear": True}))
    items = {i["id"]: i for i in ok(base.run("annot.list", {"view": V}))["items"]}
    assert "visible" not in items[t_fut] and "hidden_by" not in items[t_fut]


def test_3_내보낸_SVG_에서_숨은_요소의_태그_글이_빠진다(base):
    tview(base)
    mk_tag(base, FUT)
    mk_tag(base, NEW)
    r = base.run("view.export", {"id": V, "path": "p.svg"})
    ok(base.run("view.export", {"id": V, "path": "p.svg"}, confirm=r["error"]["details"]["confirm_token"]))
    svg = (base.path.parent / "p.svg").read_text(encoding="utf-8")
    assert "신설벽" in svg and "미래벽" not in svg
    ok(base.run("view.phase.set", {"id": V, "clear": True}))
    r = base.run("view.export", {"id": V, "path": "q.svg"})
    ok(base.run("view.export", {"id": V, "path": "q.svg"}, confirm=r["error"]["details"]["confirm_token"]))
    assert "미래벽" in (base.path.parent / "q.svg").read_text(encoding="utf-8")


def test_3_증분_그래프와_전체_계산이_같다(base):
    tview(base)
    mk_tag(base, FUT)
    mk_tag(base, NEW)
    mk_dim(base, F.W1, FUT)
    for step in (lambda: ok(base.run("phase.set", {"ids": [FUT], "created": "신설"})), lambda: ok(base.run("view.phase.set", {"id": V, "filter": "new"})),
                 lambda: ok(base.run("phase.rename", {"name": "철거", "new_name": "해체"})), lambda: ok(base.run("history.undo", {})),
                 lambda: ok(base.run("view.phase.set", {"id": V, "clear": True}))):
        step()
        base.eng.sync()
        assert base.eng.g.q(AN.view_annots, V) == full_graph(base).q(AN.view_annots, V)


def test_3_종속_뷰는_부모_뷰의_위상으로_거른다(base):
    tview(base)
    t_fut = mk_tag(base, FUT)
    n = F.VX1
    ok(base.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-1000, -1000, 4000, 7000], "new_id": n}))
    assert t_fut not in drawn(base, n)
    ok(base.run("view.phase.set", {"id": V, "clear": True}))
    assert t_fut in drawn(base, n)


def test_3_위상을_쓰지_않는_프로젝트의_주석은_그대로다(base):
    ok(base.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    t = mk_tag(base, F.W1)
    mk_dim(base, F.W1, F.W3)
    items = drawn(base)
    assert t in items and len(items) == 2
    assert base.eng.st.ph is None or not base.eng.st.ph   # 위상 목록 행이 없다(위상을 건드리지 않았다)


# ---------------------------------------------------------------- 기능 2: 뷰 템플릿의 뷰 위상·위상 필터
VT = F.VT1


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def vph(s, view=V, full=False):
    """뷰에 지금 적용되는 (위상 번호, 위상 필터) 또는 None."""
    s.eng.sync()
    g = full_graph(s) if full else s.eng.g
    return g.q(PHV.view_phase, view)


def tmpl(s, **kw):
    ok(s.run("view.template.create", {"id": VT, "name": "위상 템플릿", **kw}))


def test_2_재현_템플릿은_위상_키를_갖지_못했고_뷰_자신의_위상이_템플릿과_무관했다(base):
    """이전 동작(119.2): 위상 키는 뷰 자신의 값이다. 위상 키가 없는 템플릿(이전 템플릿 전부)은 지금도 뷰의 위상 설정에 영향이 없고 저장 형식도 그대로다."""
    tview(base)
    tmpl(base, scale=100)
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    assert vph(base) == (1, "all") and base.eng.st.el[V]["params"]["phase"] == "신설"
    assert base.eng.st.el[VT]["params"] == {"name": "위상 템플릿", "scale": 100}                      # 위상을 쓰지 않는 템플릿의 저장 형식(키 없음)
    ok(base.run("view.phase.set", {"id": V, "phase": "철거"}))                                         # 템플릿이 정하지 않은 키는 따르는 뷰에서도 고칠 수 있다
    assert vph(base) == (2, "all")
    assert not any(k in ok(base.run("view.template.list", {}))["items"][0] for k in ("phase", "phase_filter"))


def test_2_템플릿이_위상을_정하면_따르는_뷰는_그_값을_쓴다(base):
    tview(base)
    tmpl(base)
    r = ok(base.run("view.phase.set", {"id": VT, "phase": "철거", "filter": "demolition"}))
    assert r["views"] == [] and base.eng.st.el[VT]["params"]["phase"] == "철거"
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    assert vph(base) == (2, "demolition")                                                              # 뷰 자신의 위상(신설·전체)은 템플릿 값이 덮었다
    assert "phase" not in base.eng.st.el[V]["params"] and "phase_filter" not in base.eng.st.el[V]["params"]
    ok(base.run("view.phase.set", {"id": VT, "filter": "new"}))                                        # 템플릿을 고치면 따르는 뷰가 따라온다(뷰 행은 그대로)
    row = base.eng.st.el[V]
    assert vph(base) == (2, "new") and base.eng.st.el[V] == row
    items = ok(base.run("view.template.list", {}))["items"]
    assert items[0]["phase"] == "철거" and items[0]["phase_filter"] == "new" and items[0]["views"] == [V]
    st = ok(base.run("phase.status", {"view": V}))
    assert st["phase"] == "철거" and st["phase_source"] == "template" and st["filter"] == "new" and st["filter_source"] == "template"
    assert ok(base.run("view.phase.set", {"id": VT, "clear": True}))["active"] is False
    assert vph(base) is None                                                                           # 템플릿이 지우면 뷰는 위상 설정이 없다


def test_2_템플릿이_정한_키는_따르는_뷰에서_고칠_수_없고_정하지_않은_키는_고칠_수_있다(base):
    tview(base)
    tmpl(base)
    ok(base.run("view.phase.set", {"id": VT, "filter": "existing_new"}))                              # 필터만 정한 템플릿
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    assert vph(base) == (1, "existing_new")                                                            # 위상(신설)은 뷰 자신의 값, 필터는 템플릿 값
    e = err(base.run("view.phase.set", {"id": V, "filter": "all"}))
    assert "view.template.apply" in e["hint"] and "phase_filter" in e["message"]
    err(base.run("view.phase.set", {"id": V, "clear": True}))                                          # 지우기는 템플릿이 정한 키가 있어 거절
    ok(base.run("view.phase.set", {"id": V, "phase": "철거"}))                                         # 위상은 템플릿이 정하지 않아 된다
    assert vph(base) == (2, "existing_new")
    ok(base.run("view.phase.set", {"id": VT, "phase": "기존"}))                                        # 템플릿이 위상도 정하면 뷰의 위상 설정은 막힌다
    err(base.run("view.phase.set", {"id": V, "phase": "철거"}))
    assert vph(base) == (0, "existing_new")


def test_2_템플릿을_떼거나_지우면_그때의_위상을_뷰에_복사해_도면이_그대로다(base):
    tview(base)
    t_ex = mk_tag(base, F.W1)
    tmpl(base)
    ok(base.run("view.phase.set", {"id": VT, "phase": "철거", "filter": "demolition"}))
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    before = (vph(base), set(drawn(base)))
    ok(base.run("view.template.apply", {"view": V, "template": None}))                                 # 뗀다
    p = base.eng.st.el[V]["params"]
    assert p["phase"] == "철거" and p["phase_filter"] == "demolition" and "template" not in p
    assert (vph(base), set(drawn(base))) == before
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    ok(base.run("view.template.delete", {"id": VT}))                                                   # 지운다
    p = base.eng.st.el[V]["params"]
    assert p["phase"] == "철거" and p["phase_filter"] == "demolition"
    assert (vph(base), set(drawn(base))) == before and t_ex in drawn(base)                             # 철거 도면(기존+철거)이라 기존 벽의 태그는 보인다
    ok(base.run("history.undo", {}))                                                                   # 한 번의 되돌리기로 템플릿과 따르던 상태가 돌아온다
    assert base.eng.st.el[V]["params"]["template"] == VT and vph(base) == (2, "demolition")


def test_2_뷰에서_템플릿을_만들면_지금_적용되는_위상을_복사한다(base):
    tview(base)
    ok(base.run("view.template.create", {"id": VT, "name": "복사", "from_view": V}))
    assert base.eng.st.el[VT]["params"]["phase"] == "신설" and base.eng.st.el[VT]["params"]["phase_filter"] == "all"
    v2 = F.V2
    ok(base.run("view.create", {"id": v2, "name": "위상 없음", "type": "elevation", "dir": "S"}))        # 위상 설정이 없는 뷰에서 만들면 키가 없다(이전과 같다)
    ok(base.run("view.template.create", {"id": F.VT1.replace("3", "4", 1), "name": "없음", "from_view": v2}))
    t2 = F.VT1.replace("3", "4", 1)
    assert base.eng.st.el[t2]["params"] == {"name": "없음", "scale": base.eng.st.el[v2]["params"]["scale"]}
    ok(base.run("view.template.apply", {"view": V, "template": VT}))                                   # 따르는 뷰에서 다시 만들어도 템플릿의 값이 복사된다
    t3 = F.VT1.replace("3", "5", 1)
    ok(base.run("view.template.create", {"id": t3, "name": "재복사", "from_view": V}))
    assert base.eng.st.el[t3]["params"]["phase"] == "신설"


def test_2_위상_이름을_바꾸거나_지울_때_템플릿도_함께_다룬다(base):
    tview(base)
    tmpl(base)
    ok(base.run("view.phase.set", {"id": VT, "phase": "철거"}))
    e = err(base.run("phase.delete", {"name": "철거"}), "PHASE_IN_USE")
    assert e["details"]["templates"] == 1 and "뷰 템플릿 1개" in e["message"]
    r = ok(base.run("phase.rename", {"name": "철거", "new_name": "해체"}))
    assert r["templates"] == 1 and base.eng.st.el[VT]["params"]["phase"] == "해체"
    ok(base.run("phase.add", {"name": "임시"}))
    ok(base.run("view.phase.set", {"id": VT, "phase": "임시"}))
    err(base.run("phase.delete", {"name": "임시"}), "PHASE_IN_USE")
    ok(base.run("view.phase.set", {"id": VT, "clear": True}))
    ok(base.run("phase.delete", {"name": "임시"}))                                                     # 쓰는 곳이 없으면 지워진다
    assert "templates" not in ok(base.run("phase.rename", {"name": "신설", "new_name": "증축"}))      # 템플릿이 쓰지 않으면 응답 키도 없다


def test_2_종속_뷰와_새_요소_기준_뷰도_템플릿_값을_따른다(base):
    tview(base)
    tmpl(base)
    ok(base.run("view.phase.set", {"id": VT, "phase": "철거", "filter": "all"}))
    ok(base.run("view.template.apply", {"view": V, "template": VT}))
    dep = F.VX1
    ok(base.run("view.duplicate", {"id": V, "mode": "dependent", "crop": [-1000, -1000, 4000, 7000], "new_id": dep}))
    assert vph(base, dep) == (2, "all") == vph(base)
    ok(base.run("view.phase.set", {"id": VT, "phase": "신설"}))
    assert vph(base, dep) == (1, "all") == vph(base)
    ok(base.run("phase.work.set", {"view": V}))                                                        # 새 요소는 기준 뷰가 따르는 템플릿의 위상을 받는다
    assert ok(base.run("phase.list", {}))["new"]["phase"] == "신설"
    ok(base.run("view.phase.set", {"id": VT, "phase": "철거"}))
    assert ok(base.run("phase.list", {}))["new"]["phase"] == "철거"


def test_2_증분_그래프와_전체_계산이_같다(base):
    tview(base)
    tmpl(base)
    mk_tag(base, FUT)
    for step in (lambda: ok(base.run("view.phase.set", {"id": VT, "phase": "철거", "filter": "new"})), lambda: ok(base.run("view.template.apply", {"view": V, "template": VT})),
                 lambda: ok(base.run("view.phase.set", {"id": VT, "filter": "all"})), lambda: ok(base.run("phase.rename", {"name": "철거", "new_name": "해체"})),
                 lambda: ok(base.run("history.undo", {})), lambda: ok(base.run("view.template.apply", {"view": V, "template": None})),
                 lambda: ok(base.run("history.undo", {}))):
        step()
        assert vph(base) == vph(base, full=True)
        base.eng.sync()
        assert base.eng.g.q(AN.view_annots, V) == full_graph(base).q(AN.view_annots, V)


def test_2_정의_검사와_IFC_왕복(tmp_path):
    from dobim_core import kinds as K
    t = {"name": "t", "phase": "신설", "phase_filter": "new", "scale": 100}
    assert K.row_params_error("vtemplate", t) is None
    assert K.row_params_error("vtemplate", {**t, "phase_filter": "x"}) is not None and K.row_params_error("vtemplate", {**t, "phase": ""}) is not None
    assert K.row_params_error("vtemplate", {"name": "t", "phase_x": 1}) is not None
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        ok(b.run("view.create", {"id": V, "name": "1F 평면", "type": "plan", "level": F.LV1, "cut_height": 1200}))
        ok(b.run("phase.rename", {"name": "신설", "new_name": "기존"}))
        ok(b.run("phase.add", {"name": "신설"}))
        ok(b.run("view.template.create", {"id": VT, "name": "위상 템플릿"}))
        ok(b.run("view.phase.set", {"id": VT, "phase": "기존", "filter": "existing_new"}))
        ok(b.run("view.template.apply", {"view": V, "template": VT}))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert {k: v for k, v in b.hashes("imp.dobim").items() if k != "rev"} == {k: v for k, v in h.items() if k != "rev"}
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        eng = b.env.engine("imp.dobim")
        assert eng.st.el[VT]["params"]["phase"] == "기존" and eng.st.el[VT]["params"]["phase_filter"] == "existing_new"

        def other_id(f):   # 위상 목록 정의를 못 되살리게 한 파일: 템플릿의 위상 이름이 목록에 없다
            prop = next(p for p in f.by_type("IfcPropertySingleValue") if p.Name == PH.ID)
            d = json.loads(prop.NominalValue.wrappedValue)
            other = "9" * 22
            d["check"] = VD.check_of(other, d["kind"], d["params"])
            prop.Name = other
            prop.NominalValue = f.createIfcText(VD.canon(d))
        import ifcopenshell
        f = ifcopenshell.open(str(tmp_path / "t.ifc"))
        other_id(f)
        f.write(str(tmp_path / "t_other.ifc"))
        r = b.import_ifc("t_other.ifc", "other.dobim")
        assert r["ok"], r
        assert any("템플릿의 위상 이름이 위상 목록에 없어" in x for x in r["result"]["warnings"])
        eng = b.env.engine("other.dobim")
        assert "phase" not in eng.st.el[VT]["params"] and eng.st.el[VT]["params"]["phase_filter"] == "existing_new"
    finally:
        b.close()


# ---------------------------------------------------------------- 쓰기기 단위: 맡지 못하는 경우는 False + 아무것도 안 바꿈
@pytest.fixture
def writer(tmp_path):
    s = kit.Session(tmp_path / "w.dobim")
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    w = s.eng.ifc.pset_writer()
    assert w is not None
    yield s, w
    s.close()


def n_entities(s) -> int:
    return len(s.eng.ifc.f.by_type("IfcRoot")) + len(s.eng.ifc.f.by_type("IfcProperty"))


def test_1_쓰기기_새_속성셋을_만든다(writer):
    s, w = writer
    assert w.add(F.W2, "Zone_Data", [("Count", 3), ("Flag", True), ("Label", "가"), ("Ratio", 1.5)])
    assert s.eng.ifc.get_psets(F.W2)["Zone_Data"] == {"Count": 3, "Flag": True, "Label": "가", "Ratio": 1.5}


def test_1_쓰기기_이미_있는_속성셋은_맡지_않는다(writer):
    s, w = writer
    ok(s.run("pset.set", {"id": F.W2, "pset": "Zone_Data", "prop": "Label", "value": "x"}))
    before = n_entities(s)
    assert w.add(F.W2, "Zone_Data", [("Label", "y")]) is False
    assert n_entities(s) == before and s.eng.ifc.get_psets(F.W2)["Zone_Data"] == {"Label": "x"}


def test_1_쓰기기_템플릿_속성셋과_모르는_형식과_타입_객체는_맡지_않는다(writer):
    s, w = writer
    before = n_entities(s)
    assert w.add(F.W2, "Pset_WallCommon", [("FireRating", "EI30")]) is False     # buildingSMART 템플릿: 속성 형식이 템플릿을 따른다
    assert w.add(F.W2, "Zone_Data", [("Label", [1, 2])]) is False                 # 목록 값
    assert w.add(F.W2, "Zone_Data", [("Label", None)]) is False                   # 삭제
    assert w.add(F.W2, "Zone_Data", [("Label", "ok"), ("Bad", None)]) is False    # 일부만 안 되면 전부 거절(반쯤 만들지 않는다)
    tid = next(iter(s.eng.ifc.types)) if getattr(s.eng.ifc, "types", None) else None
    if tid is not None:
        assert w.add(tid, "Zone_Data", [("Label", "t")]) is False
    assert n_entities(s) == before


def test_1_쓰기기_값_검사는_예전과_같다(writer):
    from dobim_core.errors import DobimError
    s, w = writer
    with pytest.raises(DobimError):
        w.add(F.W2, "Zone_Data", [("Ratio", float("nan"))])
    with pytest.raises(DobimError):
        w.add(F.W2, "Zone_Data", [("Label", "a\x00b")])


def test_1_소유자_기록이_생기는_파일은_쓰기기를_쓰지_않는다(tmp_path):
    s = kit.Session(tmp_path / "w.dobim")
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    f = s.eng.ifc.f
    f.create_entity("IfcPersonAndOrganization")
    f.create_entity("IfcApplication")
    assert s.eng.ifc.pset_writer() is None   # API 는 속성셋마다 IfcOwnerHistory 를 만든다: 같은 결과를 못 보장하므로 예전 경로
    s.close()
