# SPDX-License-Identifier: MPL-2.0
"""W2 예순여섯 번째 PR 기능 2(옵션을 아는 간섭 검사·모델 검사, baseline.md 125절).

간섭 검토(clash.*)와 모델 검사(model.check)는 디자인 옵션을 몰라 같은 자리의 대안(A안 벽과 B안 벽)을 간섭·겹친 벽·중복으로 잡았다. 두 대안은 한 구성에 함께 있을 수 없다.
1. 재현: A안 벽·B안 벽이 같은 자리에 있는 프로젝트에서 간섭이 1건 나오던 것
2. 구성(options): 생략·main = 주 모델 + 세트마다 주 옵션, {세트: 옵션}, all = 모든 옵션 요소(서로 다른 옵션의 쌍만 뺀다), id 로 직접 준 요소
3. 같은 세트의 다른 옵션은 간섭이 아니고, 주 모델·다른 세트와의 간섭은 그대로다
4. 내보내기·비교(정의에 options 를 싣는다), 응답 설명, 거절
5. 모델 검사: 겹친 벽·중복 묶음·열린 공간 경계
6. 하위호환: 옵션을 쓰지 않은 프로젝트의 결과는 같다
합성 데이터만 쓴다."""
import json

import pytest

import kit
from dobim_core import fixture as F
from dobim_core import schedopt as SOP

LV = F.LV1
SET, SET2, A, B, X, Y = "로비 배치", "외벽 안", "A안", "B안", "X안", "Y안"
WM, WA, WB, WC, WD = (kit.mkid("1", n) for n in (921, 922, 923, 924, 925))   # 주 모델 가로지르는 벽 · A안 벽 · B안 벽(같은 자리) · 다른 세트 X안 벽(같은 자리) · 같은 세트 Y안 벽
SP = kit.mkid("5", 921)
WALL = {"level": LV, "thickness": 200, "height": 3000}
SAME = [0, 0, 4000, 0]   # A안·B안(·X안·Y안) 벽이 놓이는 같은 자리
CROSS = [2000, -1500, 2000, 1500]   # 이 자리를 가로지르는 주 모델 벽


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r, code):
    assert not r["ok"] and r["error"]["code"] == code, r
    return r["error"]


def base(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    return s


def mk(path, cross=True, sets=True):
    """A안 벽 WA·B안 벽 WB 가 같은 자리(4m), 주 모델 벽 WM 이 그 자리를 가로지른다(cross). 세트 하나(A안이 주 옵션)."""
    s = base(path)
    ok(s.run("wall.create", {"id": WA, "axis": SAME, **WALL}))
    ok(s.run("wall.create", {"id": WB, "axis": SAME, **WALL}))
    if cross:
        ok(s.run("wall.create", {"id": WM, "axis": CROSS, **WALL}))
    if sets:
        ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
        ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
        ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    return s


def pairs(s, **kw):
    a = {"a": {"categories": ["walls"]}}
    a.update(kw)
    r = ok(s.run("clash.check", a))
    return {frozenset((p["a"]["id"], p["b"]["id"])) for p in r["pairs"]}, r


def P(*ids):
    return frozenset(ids)


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_같은_자리의_A안_벽과_B안_벽이_간섭으로_잡힌다(tmp_path):
    """옵션을 모르던 때: A안 벽과 B안 벽(같은 자리)이 서로 겹쳐 간섭 1건이 나왔다. 두 대안은 한 구성에 함께 있을 수 없으니 거짓 양성이다."""
    s = mk(tmp_path / "a.dobim", cross=False)
    got, r = pairs(s, options="all")
    assert got == set() and r["count"] == 0, r
    assert r["design_options"]["excluded_pairs"] == 1                      # 후보에는 올랐으나 옵션이 달라 뺀 쌍(이전: 간섭 1건)
    got, r = pairs(s)
    assert got == set() and r["count"] == 0                                # 기본(주 모델 + 주 옵션 A안)에는 B안 벽이 없다
    s.close()


def test_1_재현_모델_검사도_같은_자리의_대안을_겹친_벽과_중복으로_잡았다(tmp_path):
    s = mk(tmp_path / "a.dobim", cross=False)
    r = ok(s.run("model.check", {"checks": ["overlap_wall", "duplicate"], "options": "all"}))
    assert r["counts"] == {"overlap_wall": 0, "duplicate": 0} and r["problems"] == 0, r   # 이전: overlap_wall 1·duplicate 1
    r = ok(s.run("model.check", {"checks": ["overlap_wall", "duplicate"]}))
    assert r["counts"] == {"overlap_wall": 0, "duplicate": 0}
    s.close()


# ---------------------------------------------------------------- 2. 구성
def test_2_기본은_주_모델과_주_옵션_구성이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s)
    assert got == {P(WM, WA)}                                              # B안 벽 WB 는 구성에 없다
    assert r["design_options"] == {"mode": "main", "choice": {SET: A}, "excluded_elements": 1, "excluded_pairs": 0}
    assert pairs(s, options="main")[0] == got
    s.close()


def test_2_지정한_구성은_그_옵션과_주_모델이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, options={SET: B})
    assert got == {P(WM, WB)} and r["design_options"]["mode"] == "select" and r["design_options"]["choice"] == {SET: B}
    assert pairs(s, options={SET: A})[0] == {P(WM, WA)}
    s.close()


def test_2_전체는_모든_옵션_요소를_보되_서로_다른_옵션의_쌍은_뺀다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, options="all")
    assert got == {P(WM, WA), P(WM, WB)}                                   # 주 모델과의 간섭은 대안마다 그대로, WA-WB 는 없다
    assert r["design_options"] == {"mode": "all", "excluded_elements": 0, "excluded_pairs": 1}
    s.close()


def test_2_id_로_직접_준_요소는_구성에_없어도_검사하되_다른_옵션과의_쌍은_뺀다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, a={"ids": [WA, WB]})
    assert got == set() and r["design_options"]["excluded_pairs"] == 1 and r["design_options"]["excluded_elements"] == 0
    got, _ = pairs(s, a={"ids": [WB, WM]})                                 # WB 는 기본 구성에 없어도 직접 줬으니 본다
    assert got == {P(WM, WB)}
    s.close()


def test_2_종류와_레벨로_고른_묶음도_구성으로_좁힌다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, r = pairs(s, a={"kinds": ["wall"], "level": LV})
    assert got == {P(WM, WA)} and r["design_options"]["excluded_elements"] == 1
    got, _ = pairs(s, a={"kinds": ["wall"]}, b={"categories": ["walls"]}, options={SET: B})
    assert got == {P(WM, WB)}
    s.close()


def test_2_두_묶음을_줄_때도_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    got, _ = pairs(s, a={"ids": [WM]}, b={"categories": ["walls"]}, options="all")
    assert got == {P(WM, WA), P(WM, WB)}
    got, _ = pairs(s, a={"ids": [WA]}, b={"ids": [WB]}, options="all")
    assert got == set()
    s.close()


# ---------------------------------------------------------------- 3. 다른 세트·주 모델
def test_3_다른_세트의_요소와는_함께_있을_수_있어_간섭이다(tmp_path):
    """세트가 둘이면 A안(로비 배치)과 X안(외벽 안)은 서로 다른 세트라 한 구성에 함께 있을 수 있다. 같은 세트의 다른 옵션(X안-Y안)만 함께 있을 수 없다."""
    s = mk(tmp_path / "a.dobim", cross=False)
    ok(s.run("dopt.set.add", {"name": SET2, "options": [X, Y]}))
    for w, o in ((WC, X), (WD, Y)):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
        ok(s.run("dopt.assign", {"ids": [w], "set": SET2, "option": o}))
    got, r = pairs(s, options="all")
    assert got == {P(WA, WC), P(WA, WD), P(WB, WC), P(WB, WD)}             # WA-WB(같은 세트)·WC-WD(같은 세트)는 없다
    assert r["design_options"]["excluded_pairs"] == 2
    got, _ = pairs(s)                                                      # 기본: 각 세트의 주 옵션(A안·X안)
    assert got == {P(WA, WC)}
    got, _ = pairs(s, options={SET: B, SET2: Y})
    assert got == {P(WB, WD)}
    s.close()


def test_3_주_모델_요소끼리는_이전처럼_간섭이다(tmp_path):
    s = base(tmp_path / "a.dobim")
    ok(s.run("wall.create", {"id": WM, "axis": SAME, **WALL}))
    ok(s.run("wall.create", {"id": WC, "axis": SAME, **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    assert pairs(s)[0] == {P(WM, WC)} and pairs(s, options="all")[0] == {P(WM, WC)}
    s.close()


def test_3_함께_있을_수_없는_쌍_판정(tmp_path):
    """같은 세트의 다른 옵션만 함께 있을 수 없다: 같은 옵션·주 모델·자기 자신은 아니다."""
    s = mk(tmp_path / "a.dobim")
    conflict = SOP.coexist_conflict(s.eng.g)
    assert conflict(WA, WB) and conflict(WB, WA) and not conflict(WA, WM) and not conflict(WM, WB) and not conflict(WA, WA)
    s.close()


# ---------------------------------------------------------------- 4. 내보내기·비교·거절
def test_4_모르는_옵션은_거절한다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    err(s.run("clash.check", {"a": {"categories": ["walls"]}, "options": {"없는 세트": A}}), "DOPT_UNKNOWN")
    err(s.run("clash.check", {"a": {"categories": ["walls"]}, "options": {SET: "없는 옵션"}}), "DOPT_UNKNOWN")
    err(s.run("model.check", {"options": {SET: "없는 옵션"}}), "DOPT_UNKNOWN")
    s.close()


def test_4_내보내기는_정의에_옵션을_싣고_비교가_같은_구성으로_다시_돈다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    args = {"path": "c.json", "a": {"categories": ["walls"]}, "options": {SET: B}}
    r = s.run("clash.export", args)
    assert not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED", r
    r = ok(s.run("clash.export", args, confirm=r["error"]["details"]["confirm_token"]))
    assert r["count"] == 1 and r["design_options"]["choice"] == {SET: B}
    doc = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert doc["definition"]["options"] == {SET: B} and doc["count"] == 1
    c = ok(s.run("clash.compare", {"before": "c.json"}))                   # 파일의 정의(options 포함)로 다시 돌린다: 달라진 것 없음
    assert c["new_count"] == 0 and c["resolved_count"] == 0 and c["unchanged_count"] == 1 and c["design_options"]["choice"] == {SET: B}
    ok(s.run("wall.move", {"id": WM, "dx": 5000}))                         # WM 을 멀리 옮기면 B안 구성의 간섭이 해소된다
    c = ok(s.run("clash.compare", {"before": "c.json"}))
    assert c["resolved_count"] == 1 and c["new_count"] == 0
    s.close()


def test_4_옵션을_주지_않은_내보내기_정의에는_options_키가_없다(tmp_path):
    s = mk(tmp_path / "a.dobim", sets=False)
    args = {"path": "c.json", "a": {"categories": ["walls"]}}
    r = s.run("clash.export", args)
    ok(s.run("clash.export", args, confirm=r["error"]["details"]["confirm_token"]))
    doc = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert "options" not in doc["definition"]
    s.close()


# ---------------------------------------------------------------- 5. 모델 검사
def mk_same(path):
    """주 모델 벽 WM 과 A안 벽 WA·B안 벽 WB 가 이름만 빼고 같은 변수·같은 자리(겹침·중복)."""
    s = base(path)
    for w in (WM, WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": A}))
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": B}))
    return s


def check(s, **kw):
    r = ok(s.run("model.check", {"checks": ["overlap_wall", "duplicate"], **kw}))
    return [(x["check"], tuple(x["ids"])) for x in r["items"]], r


def test_5_기본_구성은_주_모델과_주_옵션만_본다(tmp_path):
    s = mk_same(tmp_path / "a.dobim")
    items, r = check(s)
    assert sorted(items) == sorted([("overlap_wall", tuple(sorted((WM, WA)))), ("duplicate", tuple(sorted((WM, WA))))])
    assert r["design_options"] == {"mode": "main", "choice": {SET: A}, "excluded": 1}
    items, _ = check(s, options={SET: B})
    assert sorted(items) == sorted([("overlap_wall", tuple(sorted((WM, WB)))), ("duplicate", tuple(sorted((WM, WB))))])
    s.close()


def test_5_전체는_다른_옵션끼리를_겹침도_중복도_아니라고_본다(tmp_path):
    s = mk_same(tmp_path / "a.dobim")
    items, r = check(s, options="all")
    assert sorted(i for i in items if i[0] == "overlap_wall") == sorted([("overlap_wall", tuple(sorted((WM, WA)))), ("overlap_wall", tuple(sorted((WM, WB))))])
    dups = sorted(i[1] for i in items if i[0] == "duplicate")
    assert dups == sorted([tuple(sorted((WM, WA))), tuple(sorted((WM, WB)))])   # 한 묶음 [WM, WA, WB] 가 함께 있을 수 있는 부분 묶음 둘로 나뉜다. WA-WB 쌍은 없다
    assert r["design_options"]["mode"] == "all"
    s.close()


def test_5_모든_옵션_요소가_같은_옵션이면_중복은_이전처럼_한_묶음이다(tmp_path):
    s = base(tmp_path / "a.dobim")
    for w in (WM, WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA, WB], "set": SET, "option": A}))
    items, _ = check(s, options="all")
    assert [i for i in items if i[0] == "duplicate"] == [("duplicate", tuple(sorted((WM, WA, WB))))]
    s.close()


def test_5_열린_공간_경계는_다른_옵션의_벽으로_닫히지_않는다(tmp_path):
    """A안 공간의 경계 네 변을 A안 벽 둘(남·북)과 B안 벽 둘(동·서)이 닫는다: B안 벽은 A안과 함께 있을 수 없어 동·서 변이 열려 있다."""
    s = base(tmp_path / "a.dobim")
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    edges = {A: [[0, 0, 4000, 0], [0, 3000, 4000, 3000]], B: [[0, 0, 0, 3000], [4000, 0, 4000, 3000]]}
    n = 0
    for o, axes in edges.items():
        for ax in axes:
            n += 1
            w = kit.mkid("1", 930 + n)
            ok(s.run("wall.create", {"id": w, "axis": ax, **WALL}))
            ok(s.run("dopt.assign", {"ids": [w], "set": SET, "option": o}))
    ok(s.run("space.create", {"id": SP, "level": LV, "boundary": [[0, 0], [4000, 0], [4000, 3000], [0, 3000]], "name": "홀", "category": "홀"}))
    ok(s.run("dopt.assign", {"ids": [SP], "set": SET, "option": A}))
    r = ok(s.run("model.check", {"checks": ["space_open"], "options": "all"}))
    assert r["counts"]["space_open"] == 1 and r["items"][0]["ids"] == [SP]
    r = ok(s.run("model.check", {"checks": ["space_open"]}))               # 기본(A안 구성)도 B안 벽이 없어 열려 있다
    assert r["counts"]["space_open"] == 1
    r = ok(s.run("model.check", {"checks": ["space_open"], "options": {SET: B}}))   # B안 구성에는 A안 공간이 없다
    assert r["counts"]["space_open"] == 0
    s.close()


def test_5_짧은_벽_같은_요소_검사는_구성에_없는_요소를_보지_않는다(tmp_path):
    s = base(tmp_path / "a.dobim")
    ok(s.run("wall.create", {"id": WA, "axis": [0, 0, 5, 0], **WALL}))     # 5mm 짧은 벽
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WA], "set": SET, "option": B}))
    assert ok(s.run("model.check", {"checks": ["short_wall"]}))["counts"]["short_wall"] == 0
    assert ok(s.run("model.check", {"checks": ["short_wall"], "options": {SET: B}}))["counts"]["short_wall"] == 1
    assert ok(s.run("model.check", {"checks": ["short_wall"], "options": "all"}))["counts"]["short_wall"] == 1
    s.close()


# ---------------------------------------------------------------- 6. 하위호환
def test_6_옵션을_쓰지_않은_프로젝트는_응답이_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", sets=False)
    got, r = pairs(s)
    assert got == {P(WM, WA), P(WM, WB), P(WA, WB)} and "design_options" not in r
    assert pairs(s, options="all")[0] == got and pairs(s, options="main")[0] == got
    assert "design_options" not in pairs(s, options="all")[1]
    r = ok(s.run("model.check", {}))
    assert "design_options" not in r
    err(s.run("clash.check", {"a": {"categories": ["walls"]}, "options": {SET: A}}), "DOPT_UNKNOWN")   # 세트가 없으면 모르는 세트
    s.close()


def test_6_옵션을_쓰지_않은_프로젝트의_중복_묶음은_그대로다(tmp_path):
    s = base(tmp_path / "a.dobim")
    for w in (WM, WA, WB):
        ok(s.run("wall.create", {"id": w, "axis": SAME, **WALL}))
    r = ok(s.run("model.check", {"checks": ["duplicate"]}))
    assert [x["ids"] for x in r["items"]] == [sorted((WM, WA, WB))]
    s.close()


def test_6_세트가_있어도_옵션에_넣은_요소가_없으면_결과가_같다(tmp_path):
    s = mk(tmp_path / "a.dobim", sets=False)
    before, _ = pairs(s)
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    assert pairs(s)[0] == before and pairs(s, options="all")[0] == before
    s.close()


def test_6_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    assert pairs(s)[0] == {P(WM, WA)}
    ok(s.run("dopt.assign", {"ids": [WB], "set": SET, "option": A}))       # WB 를 A안으로 옮기면 같은 옵션이라 서로 간섭
    assert pairs(s)[0] == {P(WM, WA), P(WM, WB), P(WA, WB)}
    ok(s.run("history.undo", {}))
    assert pairs(s)[0] == {P(WM, WA)}
    assert s.eng.derived_hash() == s.eng.derived_hash(reference=True)
    s.close()
