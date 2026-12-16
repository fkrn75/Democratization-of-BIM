# SPDX-License-Identifier: MPL-2.0
"""W2 여든일곱 번째 PR(모델 점검의 뷰 기준 인자, baseline.md 146절).

model.check 는 phase·options 로 기준 위상·디자인 옵션 구성을 고를 수 있지만(145·66절) 사용자는 보통 "지금 보고 있는 뷰" 기준으로 점검하고 싶어 한다.
뷰의 설정을 읽어 phase·options 를 손으로 다시 넣어야 했다. 또 space.rebound 의 ids 는 벽·분리선 id 만 받아 기둥 id 로는 그 기둥이 닿은 실을 고를 수 없었다.
1. model.check 의 view 인자(기능 1): 재현 / 뷰의 위상(= phase 인자와 같은 뜻) / 뷰의 옵션(= options 인자와 같은 뜻) / 위상 필터는 걸지 않는다 / 함께 준 인자 /
   없는 뷰·모델이 없는 뷰 / 응답 모양 / 위상·옵션을 쓰지 않는 프로젝트 / 템플릿 / 하위호환
2. space.rebound 의 ids 가 기둥 id 도 받는다(기능 2): 재현 / 그 기둥이 닿은 실 / 섬을 구멍으로 빼지 않는 실 / 방 밖 / 벽과 함께 / 하위호환
합성 데이터만 쓴다."""
import kit
from dobim_core import fixture as F
from test_w2_model_check_phase_arg import OF_D, SH_B, SH_D, found, mk_items, skipped
from test_w2_phase_aware_checks import COL1, COL2, MB_, _place_col, _room_world
from test_w2_phase_aware_model_check import A, B, LV, P0, P1, P2, SET, WA, WB, WD, WE, WF, WN, chk, dup, mk, mk_opts, ok, ov

VA, VB, VC, VD = (kit.mkid("4", n) for n in (1201, 1202, 1203, 1204))   # 평면 뷰들


def err(r, code, path=None):
    assert not r["ok"] and r["error"]["code"] == code, r
    if path is not None:
        assert r["error"]["path"] == path, r
    return r["error"]


def mkview(s, vid, name="1F 평면", phase=None, filt=None, opt=None):
    """평면 뷰. phase·filt 를 주면 뷰의 위상·위상 필터, opt 를 주면 세트 SET 에서 보일 옵션을 정한다."""
    ok(s.run("view.create", {"id": vid, "name": name, "type": "plan", "level": LV, "cut_height": 1200}))
    if phase is not None or filt is not None:
        ok(s.run("view.phase.set", {"id": vid, **({"phase": phase} if phase is not None else {}), **({"filter": filt} if filt is not None else {})}))
    if opt is not None:
        ok(s.run("view.dopt.set", {"id": vid, "set": SET, "option": opt}))
    return vid


def body(r):
    """응답에서 뷰를 알리는 design_options 만 뺀 나머지(phase·options 로 부른 것과 견주는 데 쓴다)."""
    return {k: v for k, v in r.items() if k != "design_options"}


def mkboth(path):
    """같은 자리: 기존 WE·철거 WD·신설 WN, A안 WA·B안 WB(위상 [기존, 신설, 추후])."""
    return mk_opts(path)


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_view_인자가_없어_뷰_설정을_phase_와_options_로_다시_넣어야_했다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1, opt=B)
    by_hand = chk(s, phase=P1, options={SET: B})                                                # 손으로 뷰의 설정을 읽어 넣었다
    assert body(chk(s, view=VA)) == body(by_hand)                                               # 이전: view 는 알 수 없는 인자(SCHEMA_INVALID)
    assert dup(by_hand) == {frozenset((WE, WN, WB))} and ov(by_hand) == {frozenset((WE, WN)), frozenset((WE, WB)), frozenset((WN, WB))}
    s.close()


# ---------------------------------------------------------------- 2. 뷰의 위상 = phase 인자와 같은 뜻
def test_2_뷰의_위상은_phase_인자와_같다(tmp_path):
    """뷰의 위상마다 view 로 부른 결과가 같은 위상 이름을 phase 로 준 결과와 같다(판정은 같은 schedopt.phase_clash)."""
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA)
    for ph in (P0, P1, P2):
        ok(s.run("view.phase.set", {"id": VA, "phase": ph}))
        r = chk(s, view=VA)
        assert body(r) == body(chk(s, phase=ph)), ph
        assert skipped(r)["phase"] == ph
    s.close()


def test_2_뷰의_위상_필터는_걸지_않는다_그_위상이_끝났을_때_남은_요소를_본다(tmp_path):
    """점검은 "그 위상 끝에 서 있는 것"을 본다(면적 평면·실 경계와 같다, 128.4): 철거 표시(demolition)·신설만(new) 같은 보이기 설정은 점검 대상을 바꾸지 않는다."""
    s = mk(tmp_path / "a.dobim")
    want = body(chk(s, phase=P1))
    for k, flt in enumerate(("all", "new", "existing_new", "demolition")):
        v = mkview(s, kit.mkid("4", 1300 + k), name=f"뷰 {flt}", phase=P1, filt=flt)
        assert body(chk(s, view=v)) == want, flt
    assert ov(want) == {frozenset((WE, WN))}
    s.close()


def test_2_위상_필터만_있는_뷰는_마지막_위상이다(tmp_path):
    """뷰에 위상 필터만 정하면 위상은 마지막 위상(그림·phase.status 와 같다)이다."""
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA, filt="new")
    r = chk(s, view=VA)
    assert body(r) == body(chk(s, phase=P2)) and skipped(r)["phase"] == P2
    s.close()


def test_2_위상_설정이_없는_뷰는_phase_를_주지_않은_것과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA)
    r = chk(s, view=VA)
    assert body(r) == body(chk(s))                                                            # 기본 규칙(어느 위상 끝에도 함께 남지 않는 쌍만 뺀다)
    assert skipped(r) == {"overlap_wall": 2, "duplicate": 2}                                    # 144 의 값 그대로(phase·elements 없음)
    s.close()


def test_2_항목별로도_phase_와_같다_짧은_벽과_레벨_밖_벽과_열린_경계(tmp_path):
    s = mk_items(tmp_path / "a.dobim")
    mkview(s, VA, phase=P0)
    r = chk(s, view=VA, checks=("short_wall", "off_level"))
    assert found(r, "short_wall") == {SH_D, SH_B} and found(r, "off_level") == {OF_D}
    assert body(r) == body(chk(s, phase=P0, checks=("short_wall", "off_level")))
    s.close()


def test_2_뷰의_위상을_바꾸면_다음_점검이_따라가고_증분과_전체가_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1)
    assert ov(chk(s, view=VA)) == {frozenset((WE, WN))}
    ok(s.run("view.phase.set", {"id": VA, "phase": P2}))
    assert ov(chk(s, view=VA)) == ov(chk(s, phase=P2)) and len(ov(chk(s, view=VA))) == 3
    ok(s.run("view.phase.set", {"id": VA, "clear": True}))                                      # 위상 설정을 지우면 기본 규칙
    assert body(chk(s, view=VA)) == body(chk(s))
    ok(s.run("history.undo", {}))
    assert ov(chk(s, view=VA)) == ov(chk(s, phase=P2))
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    s.close()


# ---------------------------------------------------------------- 3. 뷰의 옵션 = options 인자와 같은 뜻
def test_3_뷰의_옵션_선택은_options_인자와_같다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, opt=B)
    mkview(s, VB, name="선택 없음")
    mkview(s, VC, name="A안", opt=A)
    r = chk(s, view=VA)
    want = chk(s, options={SET: B})
    assert body(r) == body(want) and r["design_options"]["excluded"] == want["design_options"]["excluded"] == 1
    assert body(chk(s, view=VC)) == body(chk(s, options={SET: A}))
    rb = chk(s, view=VB)                                                                       # 선택이 없으면 주 옵션(options 를 생략한 것과 같다)
    assert body(rb) == body(chk(s)) and rb["design_options"]["excluded"] == chk(s)["design_options"]["excluded"] == 1   # 주 옵션 A안: B안의 WB 만 뺀다
    s.close()


def test_3_뷰의_위상과_옵션을_함께_따른다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1, opt=B)
    r = chk(s, view=VA)
    assert body(r) == body(chk(s, phase=P1, options={SET: B}))
    assert dup(r) == {frozenset((WE, WN, WB))} and skipped(r)["phase"] == P1 and skipped(r)["elements"] == 1   # 옵션이 WA 를, 위상이 WD 를 뺀다(따로 센다)
    assert r["design_options"]["excluded"] == 1
    s.close()


def test_3_다른_뷰는_다른_구성이다_뷰마다_따로_본다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, name="기존 A안", phase=P0, opt=A)
    mkview(s, VB, name="신설 B안", phase=P1, opt=B)
    ra, rb = chk(s, view=VA), chk(s, view=VB)
    assert dup(ra) == {frozenset((WE, WD, WA))} and dup(rb) == {frozenset((WE, WN, WB))}
    assert ra["design_options"]["choice"] == {SET: A} and rb["design_options"]["choice"] == {SET: B}
    s.close()


# ---------------------------------------------------------------- 4. 함께 준 인자
def test_4_view_와_phase_options_는_함께_줄_수_없다_일람표와_같은_규약(tmp_path):
    """일람표·수량(schedule.*)은 view 를 phase·phase_filter·options 와 함께 줄 수 없다(SCHEMA_INVALID). model.check 도 같은 규약을 따른다:
    명시 인자가 이기게 하면 뷰의 설정 일부만 덮은 어느 구성인지 알기 어려운 점검이 조용히 나온다."""
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1, opt=B)
    for extra in ({"phase": P1}, {"options": "all"}, {"options": {SET: B}}):
        e = err(s.run("model.check", {"view": VA, **extra}), "SCHEMA_INVALID")
        assert "view" in e["message"] and "함께 줄 수 없다" in e["message"]
    e = err(s.run("schedule.rows", {"kind": "wall", "view": VA, "phase": P1}), "SCHEMA_INVALID")      # 같은 규약
    assert "함께 줄 수 없다" in e["message"]
    r = chk(s, view=VA, level=LV, tol=5.0)                                                     # 다른 인자와는 함께 줄 수 있다
    assert r["problems"] == chk(s, phase=P1, options={SET: B}, level=LV, tol=5.0)["problems"]
    s.close()


# ---------------------------------------------------------------- 5. 없는 뷰·모델이 없는 뷰
def test_5_없는_뷰와_뷰가_아닌_id_는_NOT_FOUND_경로_view_이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA)
    e = err(s.run("model.check", {"view": kit.mkid("4", 999)}), "NOT_FOUND", "/view")
    assert "view" in e["message"]
    err(s.run("model.check", {"view": WE}), "NOT_FOUND", "/view")                               # 벽 id
    err(s.run("model.check", {"view": LV}), "NOT_FOUND", "/view")                               # 레벨 id
    ok(s.run("view.template.create", {"id": F.VT1, "name": "템플릿"}))
    err(s.run("model.check", {"view": F.VT1}), "NOT_FOUND", "/view")                            # 뷰 템플릿은 뷰가 아니다
    ok(s.run("sheet.define", {"id": F.SH1, "name": "A-101", "views": [VA], "paper": "A3", "project_name": "예시", "sheet_number": "A-101", "date": "2026-01-01"}))
    err(s.run("model.check", {"view": F.SH1}), "NOT_FOUND", "/view")                            # 시트
    s.close()


def test_5_모델을_그리지_않는_뷰는_CONSTRAINT_경로_view_이다(tmp_path):
    """범례 뷰·제도 뷰는 위상·옵션을 쓰지 않는다(view.phase.set·view.dopt.set·phase.work.set 이 같은 뷰를 거절한다)."""
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.legend", {"id": F.VL1, "name": "범례", "content": "symbols"}))
    ok(s.run("view.drafting", {"id": F.VD1, "name": "제도", "scale": 20}))
    for v in (F.VL1, F.VD1):
        e = err(s.run("model.check", {"view": v}), "CONSTRAINT", "/view")
        assert "범례 뷰·제도 뷰" in e["message"]
        err(s.run("phase.work.set", {"view": v}), "CONSTRAINT", "/view")                       # 같은 뷰·같은 오류 코드와 경로
    s.close()


def test_5_거절은_아무것도_바꾸지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    rev = ok(s.run("project.info", {}))["rev"]
    err(s.run("model.check", {"view": kit.mkid("4", 999)}), "NOT_FOUND")
    assert ok(s.run("project.info", {}))["rev"] == rev
    s.close()


# ---------------------------------------------------------------- 6. 응답 모양
def test_6_응답은_design_options_에_어느_뷰인지_싣는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1)
    r = chk(s, view=VA)
    assert list(r)[:2] == ["counts", "problems"]
    assert r["design_options"] == {"mode": "view", "view": VA, "choice": {}, "excluded": 0}   # 옵션 세트가 없어도 view 를 줬으면 나온다(일람표의 view 와 같은 꼴)
    assert list(skipped(r)) == ["overlap_wall", "duplicate", "phase", "elements"]               # phase 를 준 것과 같은 꼴(뷰의 위상 이름·뺀 요소 수)
    assert set(r) == {"counts", "problems", "design_options", "skipped_by_phase", "items"}      # 새 최상위 키는 없다
    s.close()


def test_6_옵션_세트가_있는_프로젝트의_뷰는_뷰가_고른_구성을_싣는다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, opt=B)
    assert chk(s, view=VA)["design_options"] == {"mode": "view", "view": VA, "choice": {SET: B}, "excluded": 1}
    s.close()


def test_6_수준_인자와_쪽나누기와_읽기_전용(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA, phase=P2)
    rev = ok(s.run("project.info", {}))["rev"]
    env = s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "view": VA, "limit": 2})
    assert env["ok"] and len(env["result"]["items"]) == 2 and env["page"]["next_cursor"] and env["result"]["problems"] == 4
    env2 = s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "view": VA, "limit": 2, "cursor": env["page"]["next_cursor"]})
    assert env2["ok"] and len(env2["result"]["items"]) == 2 and not env2["page"]["next_cursor"]
    assert chk(s, view=VA, level=LV)["problems"] == 4
    assert ok(s.run("project.info", {}))["rev"] == rev
    s.close()


# ---------------------------------------------------------------- 7. 위상·옵션을 쓰지 않는 프로젝트
def test_7_위상을_쓰지_않는_프로젝트의_뷰는_phase_없음과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", phases=False, walls=(WE, WN, WF))
    mkview(s, VA)
    base = chk(s)
    r = chk(s, view=VA)
    assert body(r) == body(base) and "skipped_by_phase" not in r                                      # 결과가 같고 위상 키도 없다
    assert r["design_options"] == {"mode": "view", "view": VA, "choice": {}, "excluded": 0}    # 알리는 것은 어느 뷰 기준인지뿐
    mkview(s, VB, name="위상 지정", phase="신설")                                                 # 위상 설정이 있는 뷰는 phase 를 준 것과 같다(간섭 검토와 같다)
    r2 = chk(s, view=VB)
    assert body(r2) == body(chk(s, phase="신설")) and skipped(r2) == {"overlap_wall": 0, "duplicate": 0, "phase": "신설", "elements": 0}
    s.close()


# ---------------------------------------------------------------- 8. 뷰 템플릿이 정한 설정
def test_8_뷰가_따르는_템플릿의_위상과_옵션을_따른다(tmp_path):
    s = mkboth(tmp_path / "a.dobim")
    mkview(s, VA, name="따르는 뷰")
    mkview(s, VB, name="템플릿 원본", phase=P1, opt=B)
    ok(s.run("view.template.create", {"id": F.VT1, "name": "신설 B안", "from_view": VB}))
    ok(s.run("view.template.apply", {"view": VA, "template": F.VT1}))
    r = chk(s, view=VA)
    assert body(r) == body(chk(s, phase=P1, options={SET: B})) and r["design_options"]["choice"] == {SET: B}
    ok(s.run("view.phase.set", {"id": F.VT1, "phase": P0}))                                      # 템플릿을 고치면 따르는 뷰가 따라간다
    assert body(chk(s, view=VA)) == body(chk(s, phase=P0, options={SET: B}))
    s.close()


# ---------------------------------------------------------------- 9. 하위호환
def test_9_view_를_주지_않으면_응답은_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    mkview(s, VA, phase=P1)                                                                    # 뷰가 있어도 view 를 주지 않으면 무관하다
    r = chk(s)
    assert skipped(r) == {"overlap_wall": 2, "duplicate": 2} and set(r) == {"counts", "problems", "skipped_by_phase", "items"}
    s.close()
    s = mk(tmp_path / "b.dobim", phases=False)
    assert set(chk(s)) == {"counts", "problems", "items"}
    s.close()


def test_9_기본_항목_여섯과_명령_수는_그대로다():
    from dobim_core import commands_check as CC
    from dobim_core import registry
    assert CC.CHECKS == ("short_wall", "overlap_wall", "duplicate", "orphan", "off_level", "space_open")
    assert len(registry.load()) == 448


def test_9_인자_설명이_짧다():
    from dobim_core import registry
    d = registry.load()["model.check"].args_model.model_json_schema()["properties"]["view"]["description"]
    assert len(d) < 200


# ---------------------------------------------------------------- 10. space.rebound 의 ids 에 기둥 id (기능 2)
def _rebound(s, **kw):
    r = ok(s.run("space.rebound", kw))
    s.eng.sync()
    return r


def _room_ids(s):
    return sorted(s.eng.st.by_kind.get("space", ()))


def test_10_재현_기둥_id_는_ids_에_줄_수_없었다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    (room,) = _room_ids(s)
    ok(_place_col(s, COL1, (3000, 2000)))                                                      # 방 한가운데 기둥: 아직 구멍이 없다(낡았다)
    r = _rebound(s, ids=[COL1])                                                                # 이전: NOT_FOUND(space 를 찾을 수 없다, 벽·분리선만 풀었다)
    assert r["expanded"] == {COL1: [room]} and r["changed_count"] == 1
    s.close()


def test_10_기둥을_주면_그_기둥이_닿은_실로_풀리고_구멍이_고쳐진다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    (room,) = _room_ids(s)
    ok(_place_col(s, COL1, (3000, 2000)))
    _rebound(s, level=LV)                                                                      # 구멍이 있는 상태
    holed = ok(s.run("element.get", {"id": room}))["derived"]["area_m2"]
    ok(s.run("family.set", {"id": COL1, "position": [1000, 1000]}))                            # 방 안에서 다른 자리로(구멍이 낡았다)
    r = _rebound(s, ids=[COL1])
    assert r["expanded"] == {COL1: [room]} and r["targets"] == 1 and r["changed_count"] == 1
    assert ok(s.run("element.get", {"id": room}))["derived"]["area_m2"] == holed                # 구멍의 위치만 바뀌어 면적은 같다
    from test_w2_space_separation import check
    assert [i for it in check(s, checks=["space_stale"])["items"] for i in it["ids"]] == []   # 더는 낡지 않았다
    s.close()


def test_10_결과는_level_로_부른_것과_같다(tmp_path):
    """기둥으로 푼 실을 다시 계산한 결과(경계·구멍)는 level 로 전부 다시 계산한 것과 같다."""
    states = []
    for kw in ({"level": LV}, {"ids": [COL1]}):
        s = _room_world(tmp_path / f"a{len(states)}.dobim")
        ok(_place_col(s, COL1, (3000, 2000)))
        _rebound(s, level=LV)
        ok(s.run("family.set", {"id": COL1, "position": [1500, 1200]}))
        _rebound(s, **kw)
        states.append([s.eng.st.el[i]["params"] for i in _room_ids(s)])
        s.close()
    assert states[0] == states[1]


def test_10_방_밖의_기둥은_아무_실도_풀지_않는다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL2, (9000, 9000)))
    r = _rebound(s, ids=[COL2])
    assert r["expanded"] == {COL2: []} and r["targets"] == 0 and r["changed_count"] == 0
    assert any("닿는 벽에서 만든 공간이 없다" in w for w in ok_warn(s, ids=[COL2]))
    s.close()


def ok_warn(s, **kw):
    r = s.run("space.rebound", kw)
    assert r["ok"], r
    return r.get("warnings", [])


def test_10_섬을_구멍으로_빼지_않은_실은_기둥에_닿아도_풀지_않는다(tmp_path):
    """벽 편집 안내(warn_wall_edits)와 같은 기준: 기둥은 섬을 구멍으로 빼는 실(출처 표식의 islands)에만 영향을 준다."""
    s = _room_world(tmp_path / "a.dobim", islands=False)
    ok(_place_col(s, COL1, (3000, 2000)))
    r = _rebound(s, ids=[COL1])
    assert r["expanded"] == {COL1: []} and r["targets"] == 0
    s.close()


def test_10_벽과_기둥을_함께_주면_둘_다_푼다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    (room,) = _room_ids(s)
    ok(_place_col(s, COL1, (3000, 2000)))
    r = _rebound(s, ids=[MB_, COL1])
    assert r["expanded"] == {MB_: [room], COL1: [room]} and r["targets"] == 1
    s.close()


def test_10_분리선으로_나뉜_방_가운데_기둥이_선_쪽의_실만_푼다(tmp_path):
    from test_w2_space_separation import MID, SEP, make_rooms, sep
    s = _room_world(tmp_path / "a.dobim")
    for sid in _room_ids(s):
        ok(s.run("space.delete", {"id": sid}))
    sep(s)
    make_rooms(s)
    left, right = sorted(_room_ids(s), key=lambda i: min(q[0] for q in s.eng.st.el[i]["params"]["boundary"]))
    ok(_place_col(s, COL1, (1000, 2000)))                                                      # 왼쪽 방 안
    ok(_place_col(s, COL2, (5000, 2000)))                                                      # 오른쪽 방 안
    r = _rebound(s, ids=[COL1, COL2])
    assert r["expanded"] == {COL1: [left], COL2: [right]} and r["targets"] == 2
    s.close()


def test_10_기둥이_아닌_요소와_없는_id_는_이전과_같은_오류다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    ok(_place_col(s, COL1, (3000, 2000)))
    err(s.run("space.rebound", {"ids": [LV]}), "NOT_FOUND")                                    # 레벨
    ok(s.run("element.delete", {"id": COL1}))
    err(s.run("space.rebound", {"ids": [COL1]}), "NOT_FOUND")                                  # 지운 기둥은 id 로 줄 수 없다(level 로 부른다)
    s.close()


def test_10_하위호환_벽만_주면_응답은_이전과_같다(tmp_path):
    s = _room_world(tmp_path / "a.dobim")
    (room,) = _room_ids(s)
    r = _rebound(s, ids=[MB_])
    assert set(r) == {"targets", "changed", "changed_count", "unchanged", "not_enclosed", "redundant", "expanded"} and r["expanded"] == {MB_: [room]}
    r = _rebound(s, level=LV)
    assert "expanded" not in r
    s.close()
