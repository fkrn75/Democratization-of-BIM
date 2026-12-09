# SPDX-License-Identifier: MPL-2.0
"""W2 예순일곱 번째 PR 기능 1·2(문·창이 호스트 벽의 위상·옵션을 따른다 / 위상 필터 일람표의 판정 재사용, baseline.md 126절).

위상·옵션 속성이 없는 문·창은 늘 첫 위상·주 모델로 판정돼 호스트 벽과 따로 놀았다(125.4): 철거 벽의 문이 "기존+신설" 뷰에 남고 철거 물량에서 빠지고,
B안 벽에 놓인 문이 A안 구성에 남았다. 지금은 자기 속성이 없으면 호스트 벽의 판정을 따른다(위상·옵션 각각 따로: 문이 한쪽 속성만 가질 수 있다).
1. 재현(위상): 철거·신설·미래 벽의 속성 없는 문이 뷰·일람표에서 호스트와 따로 판정되는 것
2. 따르기(위상): 필터 4가지·회색·파선·GUI 장면·phase.status·일람표 필터·상태 열·위상별 비교·태그. 자기 속성이 있는 문은 자기 것
3. 재현·따르기(옵션): B안 벽의 속성 없는 문이 A안 뷰·일람표·dopt.status·간섭·IFC 내보내기에 남는 것. 자기 소속이 있으면 자기 것
4. 위상과 옵션은 따로 따른다(문이 한쪽 속성만 가진다)
5. 하위호환: 위상·옵션을 쓰지 않은 프로젝트·호스트가 속성이 없는 문은 이전과 같다
6. 증분 == 전체(위상·옵션·문·호스트를 고치고 실행 취소한 뒤)
7. 기능 2: 위상 필터를 건 일람표의 판정 함수 재사용과 무효화
합성 데이터만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F
from dobim_core import phases as PH
from dobim_core import schedopt as SOP
from dobim_core import scene as SC
from dobim_core import viewopt as OPV
from dobim_core import viewphase as PHV
from dobim_core import viewvg as VG

LV = F.LV1
P0, P1, P2 = "기존", "신설", "추후"
WE, WD, WN, WF = (kit.mkid("1", n) for n in (931, 932, 933, 934))     # 기존 벽(속성 없음) · 철거 벽(신설에서 철거) · 신설 벽 · 미래 벽(추후에 신설)
DE, DD, DN, DF = (kit.mkid("2", n) for n in (931, 932, 933, 934))     # 각 벽의 문(위상 속성 없음: 위상이 하나일 때 놓았다)
DX = kit.mkid("2", 935)                                               # 철거 벽 WD 에 놓았지만 자기 위상 속성(기존)이 있는 문
WIN = kit.mkid("3", 931)                                              # 철거 벽 WD 의 창(패밀리 인스턴스, 속성 없음)
VP, VE = kit.mkid("4", 931), kit.mkid("4", 932)
WM, WA, WB = (kit.mkid("1", n) for n in (941, 942, 943))              # 주 모델 벽 · A안 벽 · B안 벽(같은 자리)
DM, DA, DB, DBA = (kit.mkid("2", n) for n in (941, 942, 943, 944))    # 각 벽의 문(소속 없음). DBA: B안 벽에 놓았지만 자기 소속이 A안인 문
SET, A, B = "로비 배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
DOOR = {"offset": 1500, "width": 900, "height": 2100}
FILTERS = ("all", "new", "existing_new", "demolition")


def ok(r):
    assert r["ok"], r
    return r["result"]


def door(s, did, host, **kw):
    ok(s.run("door.place", {"id": did, "host": host, **DOOR, **kw}))


def mk_phase(path):
    """위상 [기존, 신설, 추후]. 기준 위상 '신설'에서: 기존 벽 WE·철거 벽 WD·신설 벽 WN·미래 벽 WF. 문은 위상이 하나일 때 놓아 속성이 없다(= 첫 위상)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y in ((WE, 0), (WD, 5000), (WN, 8000), (WF, 10000)):
        ok(s.run("wall.create", {"id": w, "axis": [0, y, 6000, y], **WALL}))
    for d, w in ((DE, WE), (DD, WD), (DN, WN), (DF, WF), (DX, WD)):
        door(s, d, w, **({"offset": 4000} if d == DX else {}))
    ok(s.run("family.place", {"id": WIN, "family": "window.fixed", "host": WD, "offset": 3000}))   # 철거 벽의 창(패밀리 인스턴스)
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("phase.set", {"ids": [WD], "demolished": P1}))
    ok(s.run("phase.set", {"ids": [WN], "created": P1}))
    ok(s.run("phase.set", {"ids": [WF], "created": P2}))
    ok(s.run("phase.set", {"ids": [DX], "created": P0}))                 # 자기 위상 속성(기존에서 지었고 철거 없음)을 준다: 호스트가 철거여도 이 문은 기존
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
    return s


def set_view(s, phase, flt, views=(VP, VE)):
    for v in views:
        ok(s.run("view.phase.set", {"id": v, "phase": phase, "filter": flt}))
    s.eng.sync()


def shown(s, v=VP):
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(VG.shown_scene, v)}


def drawn(s, v=VP):
    """내보내기 그림(vg_view)에서 숨지 않은 요소(원본 장면의 요소 중 hidden 재정의가 없는 것)."""
    s.eng.sync()
    g = s.eng.g
    return {t[1] for t in g.q(SC.view_scene, v) if t[0] != "view" and not dict(g.q(VG.el_override, v, t[0], t[1]) or ()).get("hidden")}


def raw(s, v=VP):
    s.eng.sync()
    return {t[1] for t in s.eng.g.q(SC.view_scene, v)}


def ids(s, cat="doors", **kw):
    return {r[0] for r in ok(s.run("schedule.table", {"category": cat, "fields": ["id"], **kw}))["items"]}


# ================================================================ 1. 재현·따르기(위상)
def test_1_전제_속성_없는_문은_호스트와_따로_첫_위상으로_판정되던_자리다(tmp_path):
    """시험 전제: 문·창은 장면에 자기 행으로 그려지고 위상 표에는 호스트 벽만 있다(속성 없는 문은 표에 없다)."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "all")
    assert {DE, DD, DN, DF, DX, WIN} <= raw(s)
    pm = s.eng.g.q(PHV.phase_map)
    assert WD in pm and WN in pm and WF in pm and DX in pm
    assert not ({DE, DD, DN, DF, WIN} & set(pm))                              # 속성이 없는 문·창
    fo = s.eng.g.q(PHV.phase_followers)
    assert fo == {DD: WD, DN: WN, DF: WF, WIN: WD}                            # 호스트가 속성을 가진 속성 없는 문·창만(DE 의 호스트 WE 는 속성이 없고 DX 는 자기 속성이 있다)
    s.close()


def test_1_재현_기존_신설_뷰에서_철거_벽의_문이_남지_않는다(tmp_path):
    """이전: 철거 벽 WD 는 기존+신설 뷰에서 사라지지만 속성 없는 문 DD 와 창 WIN 은 기존이라 남았다."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "existing_new")
    assert WD not in shown(s) and WE in shown(s) and WN in shown(s)
    assert DD not in shown(s) and WIN not in shown(s), "철거 벽의 문·창이 기존+신설 뷰에 남았다(이전: 속성이 없어 기존)"
    assert DE in shown(s) and DN in shown(s)                                   # 기존 벽의 문·신설 벽의 문은 보인다
    assert DX in shown(s)                                                      # 자기 위상 속성(기존)이 있는 문은 호스트가 철거여도 자기 것대로 보인다
    assert not ({DD, WIN} & drawn(s)) and {DE, DN, DX} <= drawn(s)
    s.close()


def test_1_재현_신설만_뷰에서_신설_벽의_문이_사라지지_않는다(tmp_path):
    """이전: 신설 벽 WN 의 속성 없는 문 DN 은 기존이라 신설만 뷰에서 호스트만 남고 문이 빠졌다."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "new")
    assert WN in shown(s) and DN in shown(s), "신설 벽의 문이 신설만 뷰에서 사라졌다(이전: 속성이 없어 기존으로 판정)"
    assert not ({WE, WD, DE, DD, WIN, DX} & shown(s))                         # 기존·철거 벽과 그 문·창은 신설만 뷰에 없다
    s.close()


def test_1_재현_미래_벽의_문이_남지_않는다(tmp_path):
    """이전: 미래(추후) 벽 WF 는 기준 위상 신설에서 안 보이지만 속성 없는 문 DF 는 기존이라 혼자 떠 있었다."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "all")
    assert WF not in shown(s) and DF not in shown(s), "미래 벽의 문이 혼자 남았다"
    assert {WE, WD, WN, DE, DD, DN} <= shown(s)
    s.close()


@pytest.mark.parametrize("flt", FILTERS)
def test_2_문의_위상_재정의는_호스트_벽과_같다(tmp_path, flt):
    """필터 4가지: 속성 없는 문·창의 보임·회색·파선이 호스트 벽과 같다. 자기 속성이 있는 문은 자기 것."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, flt)
    g = s.eng.g
    for host, d, kind in ((WE, DE, "door"), (WD, DD, "door"), (WN, DN, "door"), (WF, DF, "door"), (WD, WIN, "finst")):
        assert g.q(VG.el_override, VP, kind, d) == g.q(VG.el_override, VP, "wall", host), (flt, d)
    own = g.q(VG.el_override, VP, "door", DX)
    assert own == g.q(VG.el_override, VP, "wall", WE), flt                      # DX 는 기존에서 지은 문: 기존 벽(속성 없음)과 같다
    s.close()


def test_2_철거_표시_뷰에서_철거_벽의_문은_파선이다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "demolition")
    g = s.eng.g
    assert g.q(VG.el_override, VP, "wall", WD) == (("dash", True),)
    assert g.q(VG.el_override, VP, "door", DD) == (("dash", True),) and g.q(VG.el_override, VP, "finst", WIN) == (("dash", True),)   # 이전: 문은 회색(기존)
    assert g.q(VG.el_override, VP, "door", DX) == (("color", "#808080"),)                       # 자기 속성(기존)이 있는 문은 회색
    items = g.q(VG.vg_view, VP, False)[3]
    assert any(it[1] == DD and it[2] == "VG" for it in items)                                  # 파선 조각으로 그린다
    s.close()


def test_2_위상_상태_판정도_호스트를_따른다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "existing_new")
    st = ok(s.run("phase.status", {"view": VP, "ids": [DD, WD, DN, WN, DX, DE, WIN]}))
    by = {it["id"]: it for it in st["items"]}
    assert by[DD]["status"] == by[WD]["status"] == "demolished" and by[DD]["shown"] is False
    assert by[DD]["created"] == by[WD]["created"] == None and by[DD]["demolished"] == by[WD]["demolished"] == P1    # noqa: E711  문의 칸은 호스트의 것
    assert by[DN]["status"] == "new" and by[DN]["created"] == P1 and by[DN]["shown"] is True
    assert by[WIN]["status"] == "demolished" and by[WIN]["follows"] == WD
    assert by[DD]["follows"] == WD and by[DN]["follows"] == WN
    assert by[DX]["status"] == "existing" and "follows" not in by[DX]                          # 자기 속성이 있으면 따르지 않는다
    assert "follows" not in by[DE] and "follows" not in by[WD]                                  # 호스트가 속성이 없는 문·벽은 따를 것이 없다
    assert st["counts"]["demolished"] == 3 and st["counts"]["new"] == 2                         # 철거: 벽 WD·문 DD·창 WIN, 신설: 벽 WN·문 DN
    s.close()


def test_2_문에_단_태그도_호스트가_숨으면_그리지_않는다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    tg = ok(s.run("annot.tag.create", {"view": VP, "target": DD, "fields": ["name"]}))["id"]
    set_view(s, P1, "all")
    lst = {x["id"]: x for x in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert lst[tg].get("visible", True) is True                                                 # 철거 벽의 문도 전체 보기에서는 보인다
    set_view(s, P1, "existing_new")
    lst = {x["id"]: x for x in ok(s.run("annot.list", {"view": VP}))["items"]}
    assert lst[tg]["visible"] is False and lst[tg]["hidden_by"] == "phase"                      # 이전: 문이 기존이라 태그가 남았다
    s.close()


def test_2_GUI_장면은_철거_벽의_문을_집지_않는다(tmp_path):
    """view.pick·geom.snap 이 쓰는 shown_scene 에서 숨은 호스트의 문이 빠진다."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "existing_new")
    picks = ok(s.run("view.pick", {"id": VP, "x": 1500, "y": 5000, "tol": 600, "limit": 20}))
    hit = {h["id"] for h in picks["items"]} if isinstance(picks, dict) and "items" in picks else {h["id"] for h in picks}
    assert not ({WD, DD} & hit)
    s.close()


# ---------------------------------------------------------------- 일람표(위상)
def test_2_일람표_위상_필터가_문을_호스트의_상태로_센다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    kw = {"phase": P1}
    assert ids(s, phase_filter="demolished", **kw) == {DD}                       # 이전: 철거 물량에 문이 빠졌다
    assert ids(s, phase_filter="new", **kw) == {DN}                              # 이전: 신설 벽의 문이 신설 물량에 빠졌다
    assert ids(s, phase_filter="existing", **kw) == {DE, DX}                     # DX 는 자기 속성(기존)
    assert ids(s, phase_filter="existing_new", **kw) == {DE, DN, DX}             # 철거 벽의 문은 기존+신설에서 빠진다
    assert ids(s, phase_filter="demolition", **kw) == {DE, DD, DX}
    assert ids(s, phase_filter="all", **kw) == {DE, DD, DN, DX}                  # 미래 벽의 문 DF 는 어느 필터에서도 세지 않는다
    assert ids(s) == {DE, DD, DN, DF, DX}                                         # 위상 인자를 주지 않으면 이전처럼 모두 센다
    assert ids(s, "windows", phase=P1, phase_filter="demolished") == {WIN} and ids(s, "windows", phase=P1, phase_filter="existing_new") == set()   # 창(패밀리 인스턴스)도 같다
    s.close()


def test_2_일람표_view_인자도_도면과_같다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    for flt in FILTERS:
        set_view(s, P1, flt)
        assert ids(s, view=VP) == {d for d in (DE, DD, DN, DF, DX) if d in shown(s)}, flt        # 일람표가 뷰에 보이는 문과 같다
    s.close()


def test_2_phase_status_열과_위상별_비교가_문을_호스트의_상태로_센다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    t = ok(s.run("schedule.table", {"category": "doors", "fields": ["id", "phase_status"], "phase": P1}))
    by = {r[0]: r[1] for r in t["items"]}
    assert by == {DE: "기존", DD: "철거", DN: "신설", DX: "기존"}                       # 미래 벽의 문 DF 는 위상만 주면(필터 전체 보기) 세지 않는다
    labeler = SOP.status_labeler(s.eng.g, P1, None)
    assert labeler(DF) == "미래" and labeler(DD) == "철거" and labeler(WIN) == "철거"        # 열 값 함수는 문·창을 호스트의 상태로 낸다
    cmp_ = ok(s.run("schedule.compare", {"by": "phases", "phase": P1, "table": {"category": "doors", "fields": ["id"]}}))
    n = {x["state"]: x["totals"]["count"] for x in cmp_["states"]}
    assert n == {"existing": 2, "demolished": 1, "new": 1}                        # DE·DX / DD / DN
    assert cmp_["before"]["totals"]["count"] == 3 and cmp_["after"]["totals"]["count"] == 3
    s.close()


# ================================================================ 3. 옵션
def mk_opt(path):
    """주 모델 벽 WM·A안 벽 WA·B안 벽 WB(같은 자리). 문은 소속을 정한 뒤에 놓아 소속이 없다. DBA 는 B안 벽에 놓고 자기 소속을 A안으로 한 문."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WM, "axis": [0, 0, 6000, 0], **WALL}))
    ok(s.run("wall.create", {"id": WA, "axis": [0, 4000, 6000, 4000], **WALL}))
    ok(s.run("wall.create", {"id": WB, "axis": [0, 4000, 6000, 4000], **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    for d, w in ((DM, WM), (DA, WA), (DB, WB), (DBA, WB)):
        door(s, d, w, **({"offset": 4000} if d == DBA else {}))
    ok(s.run("dopt.assign", {"ids": [DBA], "set": SET, "option": A, "hosted": False}))
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VE, "name": "북측", "type": "elevation", "dir": "N", "scale": 100}))
    s.eng.sync()
    return s


def test_3_재현_A안_뷰에서_B안_벽의_문이_남지_않는다(tmp_path):
    """이전: B안 벽 WB 에 소속 없이 놓은 문 DB 는 주 모델이라 A안 뷰에 혼자 남았다."""
    s = mk_opt(tmp_path / "a.dobim")
    assert WB not in shown(s) and WA in shown(s) and WM in shown(s)
    assert DB not in shown(s), "B안 벽의 문이 A안 뷰에 남았다(이전: 소속이 없어 주 모델)"
    assert {DM, DA} <= shown(s)
    assert DBA in shown(s)                                                    # 자기 소속(A안)이 있는 문은 호스트가 B안이어도 자기 것대로
    assert not ({WB, DB} & drawn(s)) and {DM, DA, DBA} <= drawn(s)
    ok(s.run("view.dopt.set", {"id": VP, "set": SET, "option": B}))
    assert {WB, DB} <= shown(s) and not ({WA, DA, DBA} & shown(s)) and DM in shown(s)
    s.close()


def test_3_dopt_status_와_일람표_옵션_인자가_문을_호스트의_소속으로_센다(tmp_path):
    s = mk_opt(tmp_path / "a.dobim")
    st = ok(s.run("dopt.status", {"view": VP, "ids": [DB, DM, DA, DBA, WB]}))
    by = {it["id"]: it for it in st["items"]}
    assert by[DB]["set"] == SET and by[DB]["option"] == B and by[DB]["shown"] is False and by[DB]["follows"] == WB
    assert by[DBA]["option"] == A and by[DBA]["shown"] is True and "follows" not in by[DBA]
    assert by[DM]["option"] is None and by[DM]["shown"] is True and "follows" not in by[DM]
    assert st["hidden"] == 2 and st["shown"] == 5                              # 숨는 것: 벽 WB·문 DB(보이는 것: 벽 WM·WA, 문 DM·DA·DBA)
    assert ids(s) == {DM, DA, DBA} and ids(s, options={SET: B}) == {DM, DB} and ids(s, options="all") == {DM, DA, DB, DBA}
    assert ids(s, view=VP) == {DM, DA, DBA}
    c = ok(s.run("schedule.compare", {"table": {"category": "doors", "fields": ["id"]}}))
    by_o = {x["option"]: x["totals"]["count"] for x in c["options"]}
    assert by_o == {A: 3, B: 2} and c["shared"]["totals"]["count"] == 1        # 공통은 주 모델 문 DM 하나
    s.close()


def test_3_간섭은_문을_호스트의_소속으로_본다(tmp_path):
    """함께 있을 수 없는 쌍: B안 벽에 속한 문 DB 와 A안 벽 WA(같은 세트의 다른 옵션)."""
    s = mk_opt(tmp_path / "a.dobim")
    g = s.eng.g
    conflict = SOP.coexist_conflict(g)
    assert conflict(DB, WA) and conflict(WA, DB) and not conflict(DB, WB) and not conflict(DM, WA)
    assert conflict(DB, DA) and not conflict(DBA, WA)                         # DBA 는 자기 소속(A안)이라 A안 벽과 함께 있을 수 있다
    mem = SOP.member_of(g)
    assert mem(DB) == (SET, B) and mem(DM) is None and mem(DBA) == (SET, A)
    s.close()


def test_3_ifc_내보내기는_소속_없는_문도_호스트를_따라_뺀다(tmp_path):
    import ifcopenshell
    s = mk_opt(tmp_path / "a.dobim")
    r = s.run("ifc.export", {"path": "o.ifc"})
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    r = s.run("ifc.export", {"path": "o.ifc"}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    assert r["result"]["design_options"]["elements"] == 2                       # B안 벽 WB·그 문 DB(이전: WB 하나)
    f = ifcopenshell.open(str(tmp_path / "o.ifc"))
    prods = {p.GlobalId for p in f.by_type("IfcProduct")}
    assert WB not in prods and DB not in prods and {WM, WA, DM, DA} <= prods   # 자기 소속이 A안인 문 DBA 는 B안 벽의 구멍을 채우는 문이라 벽과 함께 지워진다(이전부터 같다)
    s.close()


# ================================================================ 4. 위상과 옵션은 따로 따른다
def test_4_문이_위상_속성은_없고_옵션_소속만_있으면_위상은_호스트를_옵션은_자기_것을_쓴다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [DD], "set": SET, "option": A, "hosted": False}))     # DD: 위상 속성 없음(호스트 WD 를 따름), 옵션 A안(자기 것)
    ok(s.run("dopt.assign", {"ids": [WN], "set": SET, "option": B, "hosted": False}))     # DN 의 호스트 WN 만 B안: DN 은 소속이 없어 B안을 따른다
    set_view(s, P1, "all")
    fo_p, fo_o = s.eng.g.q(PHV.phase_followers), s.eng.g.q(OPV.option_followers)
    assert DD in fo_p and DD not in fo_o                                                   # DD: 위상은 따르고(속성 없음) 옵션은 자기 것
    assert DN in fo_p and DN in fo_o                                                       # DN: 둘 다 따른다
    assert DD in shown(s)                                                                  # 철거 벽의 문이지만 전체 보기라 보이고, 옵션 A안(주 옵션)이라 보인다
    set_view(s, P1, "existing_new")
    assert DD not in shown(s)                                                              # 위상: 호스트가 철거라 빠진다
    set_view(s, P1, "all")
    assert DN not in shown(s) and WN not in shown(s)                                       # 옵션: 호스트가 B안이라 A안 뷰에서 빠진다
    s.close()


# ================================================================ 5. 하위호환
def test_5_위상도_옵션도_없으면_문_재정의가_없다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s.run("wall.create", {"id": WE, "axis": [0, 0, 6000, 0], **WALL}))
    door(s, DE, WE)
    ok(s.run("view.create", {"id": VP, "name": "1F", "type": "plan", "level": LV}))
    s.eng.sync()
    g = s.eng.g
    assert g.q(VG.el_override, VP, "door", DE) is None and g.q(VG.vg_view, VP, False) is None
    assert g.q(PHV.phase_followers) == {} and g.q(OPV.option_followers) == {}
    assert g.q(PHV.phase_eff) is g.q(PHV.phase_map)                                        # 따를 개구가 없으면 표를 복사하지 않는다
    st = ok(s.run("phase.status", {"view": VP, "ids": [DE, WE]}))
    assert all("follows" not in it for it in st["items"])
    s.close()


def test_5_호스트가_속성이_없으면_문의_판정은_이전과_같다(tmp_path):
    """위상을 쓰지만 호스트 벽과 문 모두 속성이 없는 경우(기존 벽·기존 문)는 따를 것이 없다: 같은 기본 판정이다."""
    s = mk_phase(tmp_path / "a.dobim")
    set_view(s, P1, "existing_new")
    g = s.eng.g
    assert DE not in g.q(PHV.phase_followers) and g.q(VG.el_override, VP, "door", DE) == g.q(VG.el_override, VP, "wall", WE) == (("color", "#808080"),)
    s.close()


def test_5_기준_요소와_스윕_규약은_그대로다(tmp_path):
    """기준 요소(통심선 등)는 위상 필터를 받지 않고 스윕은 호스트 벽의 판정을 따른다(124·125절): 문 따르기가 이를 바꾸지 않는다."""
    s = mk_phase(tmp_path / "a.dobim")
    sw = kit.mkid("9", 931)
    ok(s.run("wall.sweep.create", {"id": sw, "host": WD, "face": "interior", "depth": 20, "height": 100, "z": 1000}))
    set_view(s, P1, "existing_new")
    g = s.eng.g
    assert PHV.follow(g, sw) == WD and PHV.follow(g, DD) == DD                              # follow 는 스윕만 호스트로 바꾼다(문은 phase_eff 가 한다)
    assert sw not in shown(s) and DD not in shown(s)
    s.close()


# ================================================================ 6. 증분 == 전체
def test_6_증분_그래프와_전체_계산이_같다(tmp_path):
    import sys
    from conftest import ROOT
    sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
    import s3lib
    s = mk_phase(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    set_view(s, P1, "existing_new")

    def same():
        s.eng.sync()
        s.eng._touch_pending()
        g = s.eng.g
        full = s3lib.RefGraph(s3lib._Inputs(s.eng))
        for v in (VP, VE):
            assert g.q(VG.shown_scene, v) == full.q(VG.shown_scene, v)
            assert g.q(VG.vg_view, v, False) == full.q(VG.vg_view, v, False)
            for kind, eid in (("door", DE), ("door", DD), ("door", DN), ("door", DF), ("door", DX), ("finst", WIN)):
                assert g.q(VG.el_override, v, kind, eid) == full.q(VG.el_override, v, kind, eid)
        assert g.q(PHV.phase_eff) == full.q(PHV.phase_eff) and g.q(OPV.option_eff) == full.q(OPV.option_eff)
        assert g.q(OPV.hidden_set, VP) == full.q(OPV.hidden_set, VP)
        assert ids(s, phase=P1, phase_filter="demolished") == {r[0] for r in ok(s.run("schedule.table", {"category": "doors", "fields": ["id"], "phase": P1, "phase_filter": "demolished"}))["items"]}
    same()
    ok(s.run("phase.set", {"ids": [WE], "demolished": P1}))                                 # 호스트가 철거가 되면 문이 따라 바뀐다
    same()
    ok(s.run("history.undo", {}))
    same()
    ok(s.run("phase.set", {"ids": [DD], "created": P0}))                                    # 문에 자기 속성을 주면 더는 따르지 않는다
    same()
    assert DD not in s.eng.g.q(PHV.phase_followers)
    ok(s.run("history.undo", {}))
    same()
    assert DD in s.eng.g.q(PHV.phase_followers)
    ok(s.run("dopt.assign", {"ids": [WN], "set": SET, "option": B, "hosted": False}))       # 옵션: 호스트만 B안으로 옮기면 문이 따라간다
    same()
    assert DN in s.eng.g.q(OPV.option_followers) and DN in s.eng.g.q(OPV.hidden_set, VP)
    ok(s.run("element.delete", {"id": DN}))
    same()
    ok(s.run("history.undo", {}))
    same()
    ok(s.run("element.delete", {"id": WF}))                                                    # 호스트를 지우면 문도 함께 지워진다
    same()
    s.close()


# ================================================================ 7. 기능 2: 위상 필터 일람표의 판정 재사용
def test_7_같은_상태_같은_인자면_판정_함수를_다시_만들지_않는다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    s.eng.sync()
    g = s.eng.g
    h1, i1 = SOP.phase_hidden(g, P1, "all")
    h2, i2 = SOP.phase_hidden(g, P1, "all")
    assert h1 is h2 and i1 == i2 == {"phase": P1, "filter": "all"}
    h3, _ = SOP.phase_hidden(g, P1, "new")
    assert h3 is not h1                                                                      # 필터가 다르면 다른 판정
    h4, _ = SOP.phase_hidden(g, None, "all")
    assert h4 is SOP.phase_hidden(g, None, "all")[0]                                         # 위상을 안 주면 마지막 위상(추후)
    # 일람표를 부르는 사이 문서가 바뀌지 않으면 같은 함수다
    ids(s, phase=P1, phase_filter="all")
    ids(s, phase=P1, phase_filter="all")
    assert SOP.phase_hidden(s.eng.g, P1, "all")[0] is h1
    # 위상과 무관한 편집(벽 이동)은 판정 함수를 흔들지 않는다
    ok(s.run("wall.move", {"id": WE, "dx": 100, "dy": 0}))
    s.eng.sync()
    assert SOP.phase_hidden(s.eng.g, P1, "all")[0] is h1
    s.close()


def test_7_문서가_바뀌면_판정_함수가_새로_만들어진다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    s.eng.sync()
    h1, _ = SOP.phase_hidden(s.eng.g, P1, "demolished")
    assert h1(WD) is False and h1(DD) is False and h1(WE) is True                            # 철거만 세는 필터: 철거 벽·문은 센다(= 빼지 않는다)
    ok(s.run("phase.set", {"ids": [WE], "demolished": P1}))                                  # 기존 벽도 철거로
    s.eng.sync()
    h2, _ = SOP.phase_hidden(s.eng.g, P1, "demolished")
    assert h2 is not h1 and h2(WE) is False
    assert ids(s, phase=P1, phase_filter="demolished") == {DE, DD}                           # DE 는 호스트 WE 가 철거가 돼 따라 센다
    ok(s.run("phase.add", {"name": "추후2"}))                                                # 위상 목록이 바뀌어도 새로 만든다
    s.eng.sync()
    assert SOP.phase_hidden(s.eng.g, P1, "demolished")[0] is not h2
    ok(s.run("history.undo", {}))
    ok(s.run("history.undo", {}))
    assert ids(s, phase=P1, phase_filter="demolished") == {DD}                               # 실행 취소 뒤 처음 결과로 돌아온다
    s.close()


def test_7_없는_위상은_질의_노드를_만들기_전에_거절한다(tmp_path):
    s = mk_phase(tmp_path / "a.dobim")
    s.eng.sync()
    r = s.run("schedule.table", {"category": "doors", "fields": ["id"], "phase": "없는위상", "phase_filter": "new"})
    assert not r["ok"] and r["error"]["code"] == "PHASE_UNKNOWN"
    assert not any(k[0] is SOP._phase_pred_q for k in s.eng.g.nodes if isinstance(k, tuple) and k and k[1:2] == ("없는위상",))
    s.close()


def test_7_옵션_숨김_집합도_같은_선택이면_재사용한다(tmp_path):
    s = mk_opt(tmp_path / "a.dobim")
    g = s.eng.g
    ch = {SET: B}
    assert SOP.option_hidden(g, ch) is SOP.option_hidden(g, dict(ch))
    assert SOP.option_hidden(g, {SET: B}) == {WA, DA, DBA}
    assert SOP.option_hidden(g, {SET: A}) == {WB, DB}
    s.close()
