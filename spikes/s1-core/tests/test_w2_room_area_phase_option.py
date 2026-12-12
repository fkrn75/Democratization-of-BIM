# SPDX-License-Identifier: MPL-2.0
"""W2 일흔세 번째 PR(실·면적 평면 경계의 위상·옵션 반영, 선택 일람표 phase_filter 의 사용자 필터 이름, baseline.md 132절).

121.13·128.11·131.10 은 "실 경계와 면적 평면(gross·rooms·legal)은 위상·옵션과 무관하게 모든 벽을 경계로 쓴다"를 남겼다. 철거 벽이 신설 위상의 실을 나누고,
비기본 옵션 벽이 실 면적을 바꾸고, 미래 벽이 기존 위상 면적에 들어갔다. 규약(Revit 관례): 경계에 드는 것은 "그 위상이 끝났을 때 남아 있는 요소"(기존·신설)이고
그 위상에서 철거되는 것·임시·미래·이미 철거는 뺀다. 옵션은 주 모델 + 고른 옵션(생략하면 세트마다 주 옵션). 위상 필터(보이기 설정)와 VG 는 걸지 않는다(128.4).
판정은 그림·일람표와 같은 함수(phase_eff·hidden_of·phases.status·option_eff)를 쓴다.
1. space.from_walls(재현 3종 + 임시·이미 철거 + 옵션 + 중복 건너뛰기 + 하위호환)  2. 면적 평면 gross·legal·rooms(뷰의 위상·옵션)  3. area.legal 의 phase·options
4. 응답 키(phase·options_used)  5. 증분 == 전체  6. 일람표 phase_filter 의 사용자 필터 이름
합성 데이터만 쓴다."""
import kit
import pytest

from dobim_core import fixture as F
from dobim_core import viewplans as VPL

LV = F.LV1
P0, P1 = "기존", "신설"
SET, OA, OB = "배치", "A안", "B안"
WALL = {"level": LV, "thickness": 200, "height": 3000}
MB, MR, MT, ML, PW, AB, AR, AT = (kit.mkid("1", n) for n in range(970, 978))
# 본관 6000 x 4000(MB·MR·MT·ML) + 칸막이 PW(x=3000) + 별관 4000 x 4000(AB·AR·AT, MR 을 함께 쓴다)
AX = {MB: [0, 0, 6000, 0], MR: [6000, 0, 6000, 4000], MT: [6000, 4000, 0, 4000], ML: [0, 4000, 0, 0], PW: [3000, 0, 3000, 4000],
      AB: [6000, 0, 10000, 0], AR: [10000, 0, 10000, 4000], AT: [10000, 4000, 6000, 4000]}
MAIN = (MB, MR, MT, ML)
ANNEX = (AB, AR, AT)
VG_, VL_, VR_ = (kit.mkid("4", n) for n in (981, 982, 983))   # 면적 평면: gross · legal · rooms
BOX_INNER = ((100.0, 100.0), (100.0, 3900.0), (5900.0, 100.0), (5900.0, 3900.0))   # 본관 안쪽 면(칸막이 없음)


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code="CONSTRAINT"):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def build(path, names, phases=False):
    """names 의 벽만 있는 프로젝트. phases=True 면 위상 [기존, 신설](기존이 첫 위상, 새 요소 기준은 마지막 위상 = 신설)."""
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w in names:
        ok(s.run("wall.create", {"id": w, "axis": AX[w], **WALL}))
    if phases:
        ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
        ok(s.run("phase.add", {"name": P1}))
    s.eng.sync()
    return s


def areas(s, v):
    s.eng.sync()
    r = ok(s.run("view.areas", {"id": v}))
    return r["scheme"], sorted(it["area_m2"] for it in r["items"]), r["total_m2"]


def plans(s, schemes=("gross", "legal", "rooms"), **ph):
    for v, scheme in zip((VG_, VL_, VR_), ("gross", "legal", "rooms")):
        if scheme in schemes:
            ok(s.run("view.area_plan", {"id": v, "name": f"면적 {scheme}", "level": LV, "scheme": scheme}))
            if ph:
                ok(s.run("view.phase.set", {"id": v, **ph}))
    s.eng.sync()


def rooms(s):
    """공간 경계의 정렬된 집합(id 는 같을 수 없어 경계만 비교한다)."""
    return sorted(tuple(sorted(tuple(map(float, q)) for q in r["params"]["boundary"])) for r in s.eng.st.el.values() if r["kind"] == "space")


def make_rooms(s):
    r = ok(s.run("space.from_walls", {"level": LV, "all": True}))
    s.eng.sync()
    return r


def legal_walls(s, **kw):
    r = ok(s.run("area.legal", {"site_area_m2": 300, **kw}))
    return next(row[6] for row in r["items"] if row[0] == LV), r


# ---------------------------------------------------------------- 1. 실 경계(space.from_walls)
def test_1_철거_벽은_신설_위상_실을_나누지_않는다(tmp_path):
    """재현: 칸막이 PW 는 기존에서 짓고 신설에서 철거한다. 신설 위상에서 실을 만들면 이전에는 PW 가 실을 둘로 나눴다."""
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    ok(s.run("phase.set", {"ids": [PW], "demolished": P1}))
    r = make_rooms(s)                                         # 새 요소 기준 = 마지막 위상(신설)
    assert len(r["created"]) == 1 and r["phase"] == P1
    t = build(tmp_path / "t.dobim", MAIN)                       # PW 를 처음부터 짓지 않은 프로젝트
    make_rooms(t)
    assert rooms(s) == rooms(t) == [BOX_INNER]
    ok(s.run("phase.work.set", {"phase": P0}))                 # 기존 위상에서는 PW 가 서 있다: 실이 둘이다
    r2 = make_rooms(s)
    assert len(r2["created"]) == 2 and r2["phase"] == P0
    u = build(tmp_path / "u.dobim", MAIN + (PW,))
    make_rooms(u)
    assert [b for b in rooms(s) if b != BOX_INNER] == rooms(u) and len(rooms(u)) == 2
    s.close(), t.close(), u.close()


def test_1_미래_벽은_기존_위상_실을_나누지_않는다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,), phases=True)
    ok(s.run("phase.set", {"ids": [PW], "created": P1}))
    ok(s.run("phase.work.set", {"phase": P0}))
    r = make_rooms(s)
    assert len(r["created"]) == 1 and rooms(s) == [BOX_INNER]  # 신설에서 짓는 PW 는 기존의 실을 나누지 않는다
    ok(s.run("phase.work.set", {"phase": P1}))
    ok(s.run("space.delete", {"id": r["created"][0]}))
    assert len(make_rooms(s)["created"]) == 2                   # 신설에서는 PW 가 서 있다
    s.close()


def test_1_임시_벽과_이미_철거된_벽도_경계에_들지_않는다(tmp_path):
    """같은 위상에서 짓고 헐린 임시 벽, 앞 위상에서 헐린 벽은 그 위상이 끝났을 때 없다."""
    for created, demolished, work in ((P1, P1, P1), (P0, P0, P1)):
        s = build(tmp_path / f"{created}{demolished}.dobim", MAIN + (PW,), phases=True)
        ok(s.run("phase.set", {"ids": [PW], "created": created, "demolished": demolished}))
        ok(s.run("phase.work.set", {"phase": work}))
        make_rooms(s)
        assert rooms(s) == [BOX_INNER], (created, demolished)
        s.close()


def test_1_비기본_옵션_벽은_실_면적을_바꾸지_않고_작업_옵션에서는_든다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [PW], "set": SET, "option": OB}))
    r = make_rooms(s)                                           # 작업 옵션이 없다: 주 모델 + 주 옵션(A안)
    assert len(r["created"]) == 1 and rooms(s) == [BOX_INNER] and r["options_used"] == {SET: OA} and "phase" not in r
    ok(s.run("dopt.work.set", {"set": SET, "option": OB}))
    r2 = make_rooms(s)                                          # B안을 보는 실: PW 가 든다
    assert len(r2["created"]) == 2 and r2["options_used"] == {SET: OB}
    for sid in r2["created"]:                                   # 만든 실은 B안에 속한다(엔진 훅)
        assert s.eng.ifc.get_psets(sid)["DesignOption"]["Option"] == OB
    ok(s.run("dopt.work.set", {"reset": True}))
    again = make_rooms(s)                                       # 주 모델의 실은 이미 있다(B안의 실은 같은 경계가 아니다)
    assert again["created"] == [] and len(rooms(s)) == 3
    sched = ok(s.run("schedule.table", {"category": "rooms", "fields": ["area"], "options": "all"}))
    assert len(sched["items"]) == 3
    s.close()


def test_1_다른_위상·옵션의_같은_경계_실은_건너뛰는_근거가_아니다(tmp_path):
    """기존의 실 X 를 신설에서 철거하면 신설에서 같은 경계의 실을 새로 만들 수 있다(이전에는 "같은 경계의 공간이 이미 있다"로 건너뛰었다)."""
    s = build(tmp_path / "a.dobim", MAIN, phases=True)
    ok(s.run("phase.work.set", {"phase": P0}))
    x = make_rooms(s)["created"][0]
    ok(s.run("phase.work.set", {"phase": P1}))
    same = make_rooms(s)                                         # 기존의 X 가 신설에도 남아 있다: 건너뛴다
    assert same["created"] == [] and len(same["skipped"]) == 1
    ok(s.run("phase.set", {"ids": [x], "demolished": P1}))      # X 를 신설에서 철거한다
    again = make_rooms(s)
    assert len(again["created"]) == 1 and again["skipped"] == [] and len(rooms(s)) == 2
    assert s.eng.ifc.get_psets(again["created"][0])["Phasing"]["PhaseCreated"] == P1   # 새 실은 신설에서 만든 것이다
    s.close()


def test_1_위상_옵션을_쓰지_않은_프로젝트는_응답과_결과가_이전과_같다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,))
    r = make_rooms(s)
    assert set(r) == {"created", "skipped", "regions"} and len(r["created"]) == 2
    t = build(tmp_path / "t.dobim", MAIN + (PW,), phases=True)   # 위상 목록만 있고 위상 속성이 없다
    r2 = make_rooms(t)
    assert set(r2) == {"created", "skipped", "regions", "phase"} and r2["phase"] == P1 and rooms(t) == rooms(s)
    for q in (s, t):
        q.close()


def test_1_섬_구멍도_위상에_따른다(tmp_path):
    """방 안의 닫힌 내부 벽 고리(섬)는 구멍으로 빠진다: 신설에서 짓는 섬은 기존 위상의 실에 구멍을 내지 않는다."""
    island = {kit.mkid("1", 980 + k): ax for k, ax in enumerate(([2000, 1500, 3000, 1500], [3000, 1500, 3000, 2500], [3000, 2500, 2000, 2500], [2000, 2500, 2000, 1500]))}
    s = build(tmp_path / "a.dobim", MAIN, phases=True)
    for w, ax in island.items():
        ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
        ok(s.run("phase.set", {"ids": [w], "created": P1}))
    ok(s.run("phase.work.set", {"phase": P0}))
    r = make_rooms(s)
    sp = s.eng.st.el[r["created"][0]]["params"]
    assert "holes" not in sp                                    # 기존에는 섬 벽이 없다
    ok(s.run("phase.work.set", {"phase": P1}))
    ok(s.run("space.delete", {"id": r["created"][0]}))
    sp2 = s.eng.st.el[make_rooms(s)["created"][0]]["params"]
    assert len(sp2.get("holes", ())) == 1                       # 신설에서는 섬이 구멍으로 빠진다
    s.close()


# ---------------------------------------------------------------- 2. 면적 평면
def mk_phased(tmp_path, name="p"):
    """본관 + 칸막이 PW(기존에서 짓고 신설에서 철거) + 별관(신설에서 짓는다). 기존에서 본 실 둘, 신설에서 본 실 둘(본관 하나·별관)을 만들고
    기존의 실 둘은 신설에서 철거한다. 면적 평면 gross·legal·rooms 는 위상이 없다(각 시험이 정한다)."""
    s = build(tmp_path / f"{name}.dobim", MAIN + (PW,) + ANNEX, phases=True)
    ok(s.run("phase.set", {"ids": list(ANNEX), "created": P1}))
    ok(s.run("phase.set", {"ids": [PW], "demolished": P1}))
    ok(s.run("phase.work.set", {"phase": P0}))
    old = make_rooms(s)["created"]
    ok(s.run("phase.work.set", {"phase": P1}))
    make_rooms(s)
    ok(s.run("phase.set", {"ids": old, "demolished": P1}))
    plans(s)
    return s


def twin_old(tmp_path):
    """기존 위상의 모델: 본관 + 칸막이(별관은 없다)."""
    s = build(tmp_path / "old.dobim", MAIN + (PW,))
    make_rooms(s)
    plans(s)
    return s


def twin_new(tmp_path):
    """신설 위상의 모델: 본관 + 별관(칸막이는 철거돼 없다)."""
    s = build(tmp_path / "new.dobim", MAIN + ANNEX)
    make_rooms(s)
    plans(s)
    return s


def test_2_면적_평면은_뷰의_위상이_끝났을_때_남은_요소로_잰다(tmp_path):
    s = mk_phased(tmp_path)
    o, n = twin_old(tmp_path), twin_new(tmp_path)
    for v, ph in ((VG_, P0), (VL_, P0), (VR_, P0), (VG_, P1), (VL_, P1), (VR_, P1)):
        ok(s.run("view.phase.set", {"id": v, "phase": ph, "filter": "all"}))
        assert areas(s, v) == areas(o if ph == P0 else n, v), (v, ph)
    # 두 위상의 값이 실제로 다르다(별관·칸막이 효과): 합이 같아 우연히 통과하지 않게
    assert areas(o, VL_)[2] == 24.0 and areas(n, VL_)[2] == 40.0
    for q in (s, o, n):
        q.close()


def test_2_면적_평면의_위상_필터는_값을_바꾸지_않는다(tmp_path):
    """위상 필터(전체 보기·신설만·철거 표시)는 보이기 설정이다: 면적은 모델 수량이라 같은 위상이면 필터와 무관하다(128.4)."""
    s = mk_phased(tmp_path)
    ref = {}
    for flt in ("all", "new", "existing_new", "demolition"):
        for v in (VG_, VL_, VR_):
            ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": flt}))
        got = {v: areas(s, v) for v in (VG_, VL_, VR_)}
        ref = ref or got
        assert got == ref, flt
    s.close()


def test_2_위상_설정이_없는_뷰는_위상으로_거르지_않는다(tmp_path):
    """뷰에 위상 키가 없으면 이전처럼 모든 벽(미래·철거 벽 포함)을 센다. 옵션은 이 프로젝트에 없다."""
    s = mk_phased(tmp_path)
    allw = build(tmp_path / "all.dobim", MAIN + (PW,) + ANNEX)
    plans(allw, schemes=("gross", "legal"))
    for v in (VG_, VL_):
        assert areas(s, v) == areas(allw, v)
    r = ok(s.run("view.areas", {"id": VG_}))
    assert set(r) == {"id", "scheme", "items", "total_m2"}      # 위상·옵션을 쓰지 않은 뷰의 응답은 이전과 같은 키다
    s.close(), allw.close()


def test_2_면적_평면의_옵션은_뷰가_고른_옵션이다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,) + ANNEX)
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": list(ANNEX), "set": SET, "option": OB}))
    ok(s.run("dopt.assign", {"ids": [PW], "set": SET, "option": OA}))
    plans(s, schemes=("gross", "legal"))
    a_only = build(tmp_path / "ao.dobim", MAIN + (PW,))
    ab = build(tmp_path / "ab.dobim", MAIN + (PW,) + ANNEX)
    plans(a_only, schemes=("gross", "legal"))
    plans(ab, schemes=("gross", "legal"))
    for v in (VG_, VL_):
        assert areas(s, v) == areas(a_only, v)                    # 고르지 않으면 주 옵션(A안): 별관(B안)은 뺀다
    r = ok(s.run("view.areas", {"id": VL_}))
    assert r["options_used"] == {SET: OA} and "phase" not in r
    for v in (VG_, VL_):
        ok(s.run("view.dopt.set", {"id": v, "set": SET, "option": OB}))
    # B안: 칸막이(A안)는 빠지고 별관(B안)이 든다 -> 본관 + 별관과 같은 값
    nopw = build(tmp_path / "bb.dobim", MAIN + ANNEX)
    plans(nopw, schemes=("gross", "legal"))
    for v in (VG_, VL_):
        assert areas(s, v) == areas(nopw, v)
    assert ok(s.run("view.areas", {"id": VL_}))["options_used"] == {SET: OB}
    for q in (s, a_only, ab, nopw):
        q.close()


def test_2_면적_평면의_위상과_옵션을_함께_따른다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + ANNEX, phases=True)
    ok(s.run("phase.set", {"ids": list(ANNEX), "created": P1}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": [AT], "set": SET, "option": OB}))   # 별관 윗벽만 B안: 주 옵션에서는 별관이 닫히지 않는다
    plans(s, schemes=("legal",), phase=P1, filter="all")
    assert areas(s, VL_)[2] == 24.0                                  # 신설이지만 AT 가 B안이라 별관 영역이 닫히지 않는다
    ok(s.run("view.dopt.set", {"id": VL_, "set": SET, "option": OB}))
    assert areas(s, VL_)[2] == 40.0
    ok(s.run("view.phase.set", {"id": VL_, "phase": P0, "filter": "all"}))
    assert areas(s, VL_)[2] == 24.0                                  # 기존에서는 별관이 없다
    r = ok(s.run("view.areas", {"id": VL_}))
    assert r["phase"] == P0 and r["options_used"] == {SET: OB}
    s.close()


# ---------------------------------------------------------------- 3. area.legal
def test_3_area_legal_의_phase_와_options_는_면적_평면과_같은_값을_낸다(tmp_path):
    s = mk_phased(tmp_path)
    for ph in (P0, P1):
        ok(s.run("view.phase.set", {"id": VL_, "phase": ph, "filter": "all"}))
        w, r = legal_walls(s, phase=ph)
        assert w == areas(s, VL_)[2] == (24.0 if ph == P0 else 40.0) and r["phase"] == ph
    w_all, r_all = legal_walls(s)                                    # phase 를 안 주면 위상으로 거르지 않는다: 모든 벽(미래·철거 포함)
    assert w_all == 40.0 and "phase" not in r_all and "options_used" not in r_all
    e = err(s.run("area.legal", {"site_area_m2": 300, "phase": "없는 위상"}), "PHASE_UNKNOWN")
    assert e["details"]["phases"] == [P0, P1]
    s.close()


def test_3_area_legal_의_옵션(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + ANNEX)
    ok(s.run("dopt.set.add", {"name": SET, "options": [OA, OB]}))
    ok(s.run("dopt.assign", {"ids": list(ANNEX), "set": SET, "option": OB}))
    w, r = legal_walls(s)
    assert w == 24.0 and r["options_used"] == {SET: OA}              # 생략: 주 모델 + 주 옵션
    assert legal_walls(s, options={SET: OB})[0] == 40.0 and legal_walls(s, options="all")[0] == 40.0
    assert legal_walls(s, options="all")[1]["options_used"] == "all"
    err(s.run("area.legal", {"site_area_m2": 300, "options": {SET: "없는 안"}}), "DOPT_UNKNOWN")
    args = {"path": "a.csv", "site_area_m2": 300, "table": "levels"}
    tok = s.run("area.export", args)["error"]["details"]["confirm_token"]   # 확인 토큰(쓰기 명령)
    assert ok(s.run("area.export", args, confirm=tok))["gross_floor_m2"] == 24.0   # 내보내기도 같은 기본(주 모델 + 주 옵션)
    s.close()


def test_3_옵션을_쓰지_않은_프로젝트의_area_legal_은_이전과_같다(tmp_path):
    s = build(tmp_path / "a.dobim", MAIN + (PW,) + ANNEX)
    r = ok(s.run("area.legal", {"site_area_m2": 300}))
    assert "phase" not in r and "options_used" not in r and r["gross_floor_m2"] == 40.0
    s.close()


# ---------------------------------------------------------------- 4. 증분 == 전체
def test_4_증분_그래프는_전체_계산과_같다(tmp_path):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    s = mk_phased(tmp_path)
    for v in (VG_, VL_, VR_):
        ok(s.run("view.phase.set", {"id": v, "phase": P1, "filter": "all"}))

    def same():
        s.eng.sync()
        ref = RefGraph(_Inputs(s.eng))
        for v in (VG_, VL_, VR_):
            assert s.eng.g.q(VPL.area_items, v) == ref.q(VPL.area_items, v), v
            assert s.eng.g.q(VPL.area_labels, v) == ref.q(VPL.area_labels, v), v

    same()
    before = {v: areas(s, v) for v in (VG_, VL_, VR_)}
    ok(s.run("phase.set", {"ids": [AT], "demolished": P1}))         # 별관 윗벽을 신설에서 철거한다: 별관이 닫히지 않고 바깥선이 달라진다
    same()
    mid = {v: areas(s, v) for v in (VG_, VL_, VR_)}
    assert mid != before and mid[VL_][2] == 24.0 and before[VL_][2] == 40.0
    ok(s.run("phase.set", {"ids": [AT], "unset": ["demolished"]}))
    same()
    assert {v: areas(s, v) for v in (VG_, VL_, VR_)} == before
    ok(s.run("view.phase.set", {"id": VL_, "phase": P0, "filter": "all"}))
    same()
    s.close()


# ---------------------------------------------------------------- 5. 일람표 phase_filter 의 사용자 필터 이름
def test_5_일람표의_phase_filter_는_사용자_필터_이름을_받는다(tmp_path):
    from test_w2_phase_filter_settings import REVIEW, ids_of, mk, setf   # noqa: PLC0415  (같은 합성 모델: 여섯 벽)
    s = mk(tmp_path / "a.dobim")
    builtin = {n: ids_of(s, phase="신설", phase_filter=n) for n in ("all", "new", "existing_new", "demolition", "existing", "demolished", "temporary")}
    assert builtin["demolition"] and builtin["temporary"] != builtin["all"]       # 내장 이름은 이전처럼 쓴다
    setf(s, "철거+임시", REVIEW)                                                   # 기존·철거·임시를 보인다(신설은 숨김)
    got = ids_of(s, phase="신설", phase_filter="철거+임시")
    assert got == builtin["demolition"] | builtin["temporary"] and got != builtin["demolition"]
    rows = ok(s.run("schedule.table", {"category": "walls", "fields": ["id"], "phase": "신설", "phase_filter": "철거+임시"}))
    assert rows["design_options"]["phase"] == {"phase": "신설", "filter": "철거+임시"}
    assert ok(s.run("schedule.summary", {"kind": "wall", "phase": "신설", "phase_filter": "철거+임시"}))["count"] == len(got)
    e = err(s.run("schedule.table", {"category": "walls", "fields": ["id"], "phase": "신설", "phase_filter": "없는 필터"}), "PHASE_FILTER_UNKNOWN")
    assert e["details"]["filter"] == "없는 필터" and "철거+임시" in e["details"]["filters"] and "temporary" in e["details"]["filters"]
    setf(s, "전부 보임", {"existing": "show", "new": "show", "demolished": "show", "temporary": "show"})
    assert ids_of(s, phase="신설", phase_filter="전부 보임") == builtin["all"]       # 사용자 필터는 보임·재정의가 같고 숨김만 다르다
    setf(s, "임시만 숨김", {"existing": "show", "new": "override", "demolished": "hide", "temporary": "hide"})
    assert ids_of(s, phase="신설", phase_filter="임시만 숨김") == builtin["existing_new"]
    s.close()


def test_5_phase_filter_스키마는_내장_이름을_그대로_두고_글을_더한다():
    from dobim_core.commands import OptionScope
    sc = OptionScope.model_json_schema()["properties"]["phase_filter"]
    alts = sc["anyOf"]
    enum = next(a for a in alts if "enum" in a)["enum"]
    assert enum == ["all", "new", "existing_new", "demolition", "existing", "demolished", "temporary"]
    assert any(a.get("type") == "string" for a in alts)
    assert OptionScope(phase_filter="all").phase_filter == "all" and OptionScope(phase_filter="내 필터").phase_filter == "내 필터"
