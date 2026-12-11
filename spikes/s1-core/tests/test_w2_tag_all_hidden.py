# SPDX-License-Identifier: MPL-2.0
"""W2 일흔한 번째 PR 기능 2(일괄 태그가 숨은 요소를 건너뛴다, baseline.md 130절).

annot.tag.all 은 뷰 레벨의 모든 요소에 태그를 달았다. 위상 필터·디자인 옵션·뷰 VG 로 그 뷰에 그려지지 않는 요소에도 달아(그려지지 않을 뿐) 태그 수가 부풀고,
숨김을 걷으면 갑자기 나타났다. 이제 기본은 그 뷰가 그리지 않는 요소(그림이 요소를 빼는 같은 함수 viewvg.row_hidden_pred)를 건너뛰고 건너뛴 수를 skipped_hidden 으로 알린다.
include_hidden=true 로 이전처럼 달 수 있다. 새 명령은 없다(annot.tag.create 처럼 대상을 직접 정하는 길은 그대로 숨은 요소에도 만든다).
1. 재현: 위상·옵션·VG·임시 각각 / 합집합  2. include_hidden 로 되돌리기  3. 응답(건너뛴 수·경고)·숨김 없는 뷰는 이전과 같다
4. 숨김을 걷고 다시 달기·dry_run·단면·avoid·직접 만들기  합성 데이터만 쓴다."""
import kit
from dobim_core import annot as AN
from dobim_core import fixture as F

LV = F.LV1
WA, WB, WC, WD, WT = (kit.mkid("1", n) for n in (981, 982, 983, 984, 985))   # 굵은 벽(VG 필터로 숨김) · 보통 · 추후 위상에서 짓는 벽(미래) · B안 벽(옵션 숨김) · 임시 벽(신설에서 짓고 헐림)
DA, DB = kit.mkid("2", 981), kit.mkid("2", 982)                                # 굵은 벽 WA 의 문 · 보통 벽 WB 의 문
VP, VQ, VS = kit.mkid("4", 981), kit.mkid("4", 982), kit.mkid("4", 983)       # 평면(위상·옵션 설정) · 평면(아무 설정 없음) · 단면
P0, P1, P2 = "기존", "신설", "추후"
SET, A, B = "로비 배치", "A안", "B안"
THICK = {"name": "굵은 벽", "cats": ["wall"], "rules": [{"field": "thickness", "op": "ge", "value": "250"}]}
ALL = {WA, WB, WC, WD, WT}


def ok(r):
    assert r["ok"], r
    return r["result"]


def mk(path):
    s = kit.Session(path)
    ok(s.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    for w, y, th in ((WA, 0, 300), (WB, 4000, 200), (WC, 8000, 200), (WD, 12000, 200), (WT, 16000, 200)):
        ok(s.run("wall.create", {"id": w, "level": LV, "axis": [0, y, 6000, y], "thickness": th, "height": 3000, "name": f"벽{y}"}))
    ok(s.run("door.place", {"id": DA, "host": WA, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("door.place", {"id": DB, "host": WB, "offset": 1500, "width": 900, "height": 2100}))
    ok(s.run("phase.rename", {"name": "신설", "new_name": P0}))
    ok(s.run("phase.add", {"name": P1}))
    ok(s.run("phase.add", {"name": P2}))
    ok(s.run("phase.set", {"ids": [WC], "created": P2}))
    ok(s.run("phase.set", {"ids": [WT], "created": P1, "demolished": P1}))
    ok(s.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(s.run("dopt.assign", {"ids": [WD], "set": SET, "option": B, "hosted": False}))
    ok(s.run("view.create", {"id": VP, "name": "1F 위상", "type": "plan", "level": LV}))
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "all"}))
    ok(s.run("view.create", {"id": VQ, "name": "1F 설정 없음", "type": "plan", "level": LV}))
    ok(s.run("view.create", {"id": VS, "name": "단면", "type": "section", "p1": [-1000, 2000], "p2": [7000, 2000], "depth": 20000, "scale": 100}))
    s.eng.sync()
    return s


def tag_all(s, view=VP, kinds=("wall",), **kw):
    return s.run("annot.tag.all", {"view": view, "kinds": list(kinds), "fields": ["name"], **kw})


def targets(r):
    return {t["target"] for t in ok(r)["tags"]}


def tags_of(s, view=VP):
    s.eng.sync()
    return {s.eng.st.el[t]["params"]["target"] for t in s.eng.st.by_kind.get("tag", ()) if s.eng.st.el[t]["params"]["view"] == view}


def hide_thick(s, view=VP):
    ok(s.run("view.filter.set", {"id": view, **THICK, "hidden": True}))


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_위상_옵션이_숨긴_벽에는_태그를_달지_않는다(tmp_path):
    """이전: 미래 위상의 WC·B안의 WD 에도 태그가 달렸다(그려지지 않을 뿐)."""
    s = mk(tmp_path / "a.dobim")
    r = tag_all(s)
    assert targets(r) == {WA, WB, WT}                                              # WC: 미래(위상), WD: 뷰가 고르지 않은 B안(옵션)
    assert ok(r)["skipped_hidden"] == 2
    assert tags_of(s) == {WA, WB, WT}
    s.close()


def test_1_재현_VG_필터로_숨긴_벽에는_태그를_달지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    r = tag_all(s)
    assert targets(r) == {WB, WT} and ok(r)["skipped_hidden"] == 3                # + 굵은 벽 WA
    s.close()


def test_1_재현_VG_범주로_숨긴_종류는_통째로_건너뛴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.vg.set", {"id": VP, "category": "door", "hidden": True}))
    r = tag_all(s, kinds=("wall", "door"))
    assert {t["kind"] for t in ok(r)["tags"]} == {"wall"}                          # 문 범주를 숨겼다: 문 태그는 없다
    assert ok(r)["skipped_hidden"] == 2 + 2                                        # 위 두 벽 + 문 둘
    s.close()


def test_1_재현_임시_벽은_철거_표시_필터에서_건너뛴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "demolition"}))
    r = tag_all(s)
    assert targets(r) == {WA, WB} and ok(r)["skipped_hidden"] == 3                # WC(미래)·WD(옵션)·WT(임시는 철거 표시에서 숨는다)
    s.close()


def test_1_위상_옵션_VG_숨김의_합집합이다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    ok(s.run("view.phase.set", {"id": VP, "phase": P1, "filter": "new"}))
    r = tag_all(s)
    assert targets(r) == set() and ok(r)["skipped_hidden"] == 5                    # 신설만: WT 임시·WB 기존도 숨는다
    assert any("태그를 달지 않았다" in w for w in r["warnings"])
    s.close()


# ---------------------------------------------------------------- 2. 이전처럼 달기
def test_2_include_hidden_true_면_이전처럼_숨은_요소에도_단다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    r = tag_all(s, include_hidden=True)
    assert targets(r) == ALL and "skipped_hidden" not in ok(r)
    assert tags_of(s) == ALL
    s.close()


def test_2_이전_동작과_같은_결과는_include_hidden_true_와_같은_id_순서다(tmp_path):
    a, b = mk(tmp_path / "a.dobim"), mk(tmp_path / "b.dobim")
    ra, rb = tag_all(a, include_hidden=True), tag_all(b)
    ida, idb = [t["id"] for t in ok(ra)["tags"]], [t["id"] for t in ok(rb)["tags"]]
    assert set(idb) < set(ida) and idb == [i for i in ida if i in set(idb)]         # 건너뛴 만큼만 빠진다(id 는 결정적이라 같은 요소는 같은 id)
    a.close()
    b.close()


# ---------------------------------------------------------------- 3. 응답·하위호환
def test_3_숨김이_없는_뷰는_응답_키가_이전과_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = tag_all(s, view=VQ)                                                          # 위상·옵션 선택 설정이 없는 뷰: 모든 옵션이 아니라 주 옵션만 보이므로 B안 벽 WD 는 이 뷰에서도 안 그려진다
    assert "skipped_hidden" in ok(r)                                                  # WD(옵션 B)만
    assert targets(r) == {WA, WB, WC, WT} and ok(r)["skipped_hidden"] == 1
    s2 = kit.Session(tmp_path / "c.dobim")
    ok(s2.run("level.create", {"id": LV, "name": "1F", "elevation": 0}))
    ok(s2.run("wall.create", {"id": WB, "level": LV, "axis": [0, 0, 6000, 0], "thickness": 200, "height": 3000}))
    ok(s2.run("view.create", {"id": VQ, "name": "1F", "type": "plan", "level": LV}))
    rr = ok(tag_all(s2, view=VQ))
    assert set(rr) == {"view", "created", "tags"}                                     # 숨김을 쓰지 않은 프로젝트: 키 그대로
    s.close()
    s2.close()


def test_3_건너뛴_수는_범주를_합친_개수다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = tag_all(s, kinds=("wall", "door"))
    assert ok(r)["skipped_hidden"] == 2 and {t["kind"] for t in ok(r)["tags"]} == {"wall", "door"}   # 문은 숨지 않는다(두 문 모두 태그)
    assert len(ok(r)["tags"]) == 3 + 2
    s.close()


def test_3_dry_run_은_같은_응답을_내고_아무것도_만들지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    d = s.run("annot.tag.all", {"view": VP, "kinds": ["wall"], "fields": ["name"]}, dry_run=True)
    assert ok(d)["skipped_hidden"] == 2 and tags_of(s) == set()
    r = tag_all(s)
    assert ok(r)["skipped_hidden"] == ok(d)["skipped_hidden"] and ok(r)["created"] == ok(d)["created"]
    s.close()


# ---------------------------------------------------------------- 4. 그 밖
def test_4_숨김을_걷고_다시_부르면_건너뛰었던_요소에_단다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    assert targets(tag_all(s)) == {WB, WT}
    ok(s.run("view.filter.delete", {"id": VP, "name": THICK["name"]}))
    r = tag_all(s)
    assert targets(r) == {WA} and ok(r)["skipped_hidden"] == 2                      # 이전에 건너뛴 WA 가 이제 달린다(WC·WD 는 여전히 숨음)
    assert tags_of(s) == {WA, WB, WT}
    s.close()


def test_4_단면_뷰는_숨은_요소에_태그를_달지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s, VS)
    r = tag_all(s, view=VS)
    assert WA not in targets(r)
    r2 = tag_all(s, view=VS, include_hidden=True)                                     # 이미 달린 것은 건너뛴다: 이전 경로에서도 안 그려지는 요소는 그려진 선이 없어 달리지 않는다
    assert WA not in targets(r2)
    s.close()


def test_4_직접_만드는_태그는_숨은_대상에도_그대로_만든다(tmp_path):
    """annot.tag.create 는 사용자가 대상을 직접 정한 길이다: 막지 않는다(그려지지 않을 뿐이고 annot.list 가 hidden_by 로 알린다)."""
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    tid = ok(s.run("annot.tag.create", {"view": VP, "target": WA, "fields": ["name"]}))["id"]
    item = next(i for i in ok(s.run("annot.list", {"view": VP}))["items"] if i["id"] == tid)
    assert item["visible"] is False and item["hidden_by"] == "vg"
    s.close()


def test_4_avoid_와_함께_써도_건너뛴_요소는_배치하지_않는다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    r = ok(tag_all(s, avoid=True))
    assert {t["target"] for t in r["tags"]} == {WA, WB, WT} and r["skipped_hidden"] == 2 and "arranged" in r
    s.close()


def test_4_종속_뷰도_자기_숨김을_따라_건너뛴다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    dep = ok(s.run("view.duplicate", {"id": VP, "mode": "dependent", "crop": [-500, -500, 6500, 17000]}))["id"]   # 부모의 위상·옵션 설정을 이어받고 자르기 안에 WA~WD 가 걸린다
    s.eng.sync()
    r = tag_all(s, view=dep)
    assert WC not in targets(r) and WD not in targets(r) and ok(r)["skipped_hidden"] >= 2
    s.close()


def test_5_증분_그래프와_전체_계산이_같다(tmp_path):
    s = mk(tmp_path / "a.dobim")
    hide_thick(s)
    tag_all(s)
    s.eng.sync()
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    g, r = s.eng.g, RefGraph(_Inputs(s.eng))
    assert g.q(AN.view_annots, VP) == AN.view_annots(r, VP)
    s.close()
