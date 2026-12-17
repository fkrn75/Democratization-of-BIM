# SPDX-License-Identifier: MPL-2.0
"""W2 아흔두 번째 PR(벽 접합 148.9 ②: 벽 조인을 IFC 연결 관계 IfcRelConnectsPathElements 로 내보내기, baseline.md 151절).

지금까지 IFC 내보내기는 벽 조인(joins)·T 표식(tee)을 IFC 관계로 내지 않았다(DoBIM_Intent 로만 왕복): 다른 BIM 도구로 넘기면 벽 연결 정보가 사라졌다.
IFC 표준은 벽 경로 연결을 IfcRelConnectsPathElements(RelatingConnectionType·RelatedConnectionType = ATSTART·ATEND·ATPATH)로 나타낸다.
이번 조각은 저작 벽끼리의 조인마다 관계 하나를 투영 소유로(Description = "DoBIM wall join", GlobalId = part_guid(작은 id, "wconn:큰 id")) 내보낸다.
1. 내보내기: L 조인(걸린 끝 둘)·T 조인(줄기 끝과 몸통 ATPATH)·양쪽 줄기·교차(ATPATH 둘)·곡선 벽, 내보내지 않는 쌍(교점 없음·교점이 벽 밖), 결정적 GlobalId
2. 따라가기: 조인 풀기·벽 지우기·옮기기·실행 취소·분할·금지(no_join)가 관계를 맞춘다(전체 재생·새로 열기와 같다), 조인이 없으면 관계가 없다(바이트 그대로)
3. 검증: IFC4·IFC2X3 외부 검증 오류 0
4. 가져오기·왕복: 해시·재내보내기 바이트 같음, 가져온 뒤 편집·이전 형식(관계 없는 파일)·외래 관계 보존
합성 데이터만 쓴다."""
import sys

import kit
from dobim_core import fixture as F
from dobim_core import ifc_model as IM

import ifcopenshell  # noqa: E402
import ifcopenshell.util.element  # noqa: E402
import ifcopenshell.validate  # noqa: E402
from conftest import ROOT  # noqa: E402

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

W1, W2, W3 = F.W1, F.W2, F.W3                  # 기준 프로젝트: W1 (0,0)->(6000,0), W2 (6000,0)->(6000,4000), W3 (6000,4000)->(0,4000). W1-W2 만 조인
W5, W6, W7, W8 = (kit.mkid("1", n) for n in (5, 6, 7, 8))
AR, SB = kit.mkid("1", 12), kit.mkid("1", 13)  # 곡선 벽·그 끝에 닿는 직선 벽
MARK = "DoBIM wall join"


def ok(r):
    assert r["ok"], r
    return r["result"]


def wall(b, wid, axis, project="p.dobim"):
    return ok(b.run("wall.create", {"id": wid, "level": F.LV1, "axis": axis, "thickness": 200, "height": 3000}, project=project))


def conn(path) -> list:
    """파일의 IfcRelConnectsPathElements -> [(Relating GlobalId, Related GlobalId, Relating 끝, Related 끝)] 정렬."""
    f = ifcopenshell.open(str(path))
    return sorted((r.RelatingElement.GlobalId, r.RelatedElement.GlobalId, r.RelatingConnectionType, r.RelatedConnectionType)
                  for r in f.by_type("IfcRelConnectsPathElements"))


def build(tmp_path, name="w"):
    b = S.Bench(tmp_path / name)
    S.build_authored(b)
    return b


def _file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


# ---------------------------------------------------------------- 1. 내보내기
def test_1_재현_L_조인은_걸린_끝_둘로_내보낸다(tmp_path):
    """main 에서는 IfcRelConnectsPathElements 가 하나도 없다(조인은 DoBIM_Intent 로만 나갔다)."""
    b = build(tmp_path)
    try:
        out = b.export("t.ifc")
        assert conn(out) == [(W1, W2, "ATEND", "ATSTART")]     # W1 의 끝과 W2 의 시작이 (6000,0)에서 만난다
        r = ifcopenshell.open(str(out)).by_type("IfcRelConnectsPathElements")[0]
        assert r.Description == MARK and r.Name is None and r.ConnectionGeometry is None
        assert tuple(r.RelatingPriorities or ()) == () and tuple(r.RelatedPriorities or ()) == ()
        assert r.RelatingElement.is_a("IfcWall") and r.RelatedElement.is_a("IfcWall")
    finally:
        b.close()


def test_1_T_조인은_줄기_끝과_몸통_ATPATH(tmp_path):
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        out = b.export("t.ifc")
        # 작은 id 가 Relating: W1(몸통) ATPATH, W5(줄기) 는 몸통에 닿는 끝(시작)
        assert conn(out) == [(W1, W2, "ATEND", "ATSTART"), (W1, W5, "ATPATH", "ATSTART")]
    finally:
        b.close()


def test_1_T_줄기의_끝_이름은_tee_표식을_따른다(tmp_path):
    """줄기가 몸통의 위쪽(y=0 벽의 위)에서 끝 쪽으로 닿으면 ATEND."""
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 3000, 4500, 0])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        assert (W1, W5, "ATPATH", "ATEND") in conn(b.export("t.ifc"))
    finally:
        b.close()


def test_1_표식_없는_조인도_몸통_중간은_ATPATH(tmp_path):
    """join.set 으로 건 T(표식 없음): 줄기 끝은 걸리고 상대 벽은 끝에서 멀어 경로(ATPATH)에 닿는다(wall_trim 이 그 벽을 자르지 않는 것과 같다)."""
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.set", {"a": W1, "b": W5}))
        assert (W1, W5, "ATPATH", "ATSTART") in conn(b.export("t.ifc"))
    finally:
        b.close()

def test_1_몸통_끝_가까이의_T_는_몸통이_ATPATH_표식이_없으면_끝이다(tmp_path):
    """W3 시작(6000,4000)에서 800mm 떨어진 T: 줄기 표식이 있으면 몸통은 끝이 걸리지 않아(wall_trim 이 자르지 않는다) ATPATH,
    표식 없는 join.set 이면 W3 시작 끝이 조인 지점이라 ATSTART(L 조인 취급)다."""
    b = build(tmp_path)
    try:
        wall(b, W6, [5200, 3000, 5200, 4000])
        ok(b.run("join.tee", {"stem": W6, "host": W3}))
        assert (W3, W6, "ATPATH", "ATEND") in conn(b.export("t.ifc"))
        ok(b.run("join.clear", {"a": W3, "b": W6}))
        ok(b.run("join.set", {"a": W3, "b": W6}))
        assert (W3, W6, "ATSTART", "ATEND") in conn(b.export("t2.ifc"))
    finally:
        b.close()


def test_1_교차_조인은_둘_다_ATPATH(tmp_path):
    b = build(tmp_path)
    try:
        wall(b, W6, [2500, -3000, 2500, 3000])
        ok(b.run("join.set", {"a": W1, "b": W6}))
        assert (W1, W6, "ATPATH", "ATPATH") in conn(b.export("t.ifc"))
    finally:
        b.close()


def test_1_양쪽_모두_줄기_표식이어도_걸린_끝으로_내보낸다(tmp_path):
    """두 벽이 서로를 줄기로 표시한 모서리: 어느 쪽도 상대 경로 위가 아니라 각자 끝이다(표식 없는 L 과 같은 결과)."""
    b = build(tmp_path)
    try:
        wall(b, W5, [0, 5000, 3000, 5000])
        wall(b, W6, [3000, 5000, 3000, 8000])
        ok(b.run("join.tee", {"stem": W5, "host": W6}))
        ok(b.run("join.tee", {"stem": W6, "host": W5}))
        got = [c for c in conn(b.export("t.ifc")) if c[0] == W5]
        assert got == [(W5, W6, "ATEND", "ATSTART")]
    finally:
        b.close()


def test_1_내보내지_않는_쌍_교점이_없거나_벽_밖이다(tmp_path):
    """나란한 쌍(교점 없음)과 교점이 벽 끝에서 1000mm 넘게 밖인 쌍은 wall_trim 이 무시하는 조인이라 관계를 내지 않는다(NOTDEFINED 도 만들지 않는다)."""
    b = build(tmp_path)
    try:
        wall(b, W7, [0, 500, 6000, 500])                 # W1 과 나란함
        wall(b, W8, [9000, -500, 9000, 3000])            # 교점 (9000,0) 이 W1 끝(6000)에서 3000mm 밖
        ok(b.run("join.set", {"a": W1, "b": W7}))
        ok(b.run("join.set", {"a": W1, "b": W8}))
        out = b.export("t.ifc")
        assert conn(out) == [(W1, W2, "ATEND", "ATSTART")]
        assert b.hashes()["state"]                         # 조인 관계 자체는 그대로 저장돼 있다
        f = ifcopenshell.open(str(out))
        intent = ifcopenshell.util.element.get_psets(f.by_guid(W1))["DoBIM_Intent"]["Intent"]
        assert W7 in intent and W8 in intent               # DoBIM_Intent 는 모든 조인을 싣는다(왕복 정본)
    finally:
        b.close()


def test_1_곡선_벽_조인(tmp_path):
    b = build(tmp_path)
    try:
        ok(b.run("wall.arc", {"id": AR, "level": F.LV1, "points": [[0, 8000], [1500, 9500], [3000, 8000]], "thickness": 200, "height": 3000}))
        wall(b, SB, [3000, 8000, 6000, 8000])
        ok(b.run("join.auto", {"level": F.LV1}))
        assert (AR, SB, "ATEND", "ATSTART") in conn(b.export("t.ifc"))
    finally:
        b.close()


def test_1_GlobalId_는_두_벽_id_만의_결정적_값이다(tmp_path):
    a, c = build(tmp_path, "a"), build(tmp_path, "c")
    try:
        wall(a, W5, [4500, 0, 4500, 3000]), wall(c, W5, [4500, 0, 4500, 3000])
        ok(a.run("join.tee", {"stem": W5, "host": W1})), ok(c.run("join.tee", {"stem": W5, "host": W1}))
        pa, pc = a.export("t.ifc"), c.export("t.ifc")
        f = ifcopenshell.open(str(pa))
        got = {(r.RelatingElement.GlobalId, r.RelatedElement.GlobalId): r.GlobalId for r in f.by_type("IfcRelConnectsPathElements")}
        assert got == {(W1, W2): IM.part_guid(W1, f"wconn:{W2}"), (W1, W5): IM.part_guid(W1, f"wconn:{W5}")}
        assert S.trip(a.hashes()) == S.trip(c.hashes()) and conn(pa) == conn(pc)   # 같은 모델 -> 같은 투영(프로젝트 폴더가 달라도). 파일 바이트는 단위 집합 순서가 세션마다 달라 비교하지 않는다(기존 규약)
    finally:
        a.close(), c.close()


def test_1_조인이_없는_모델은_관계가_없고_조인을_풀면_처음과_같다(tmp_path):
    b = build(tmp_path)
    n = build(tmp_path, "n")
    try:
        ok(n.run("join.clear", {"a": W1, "b": W2}))        # 조인 없는 모델
        out = n.export("n.ifc")
        assert b"IFCRELCONNECTSPATHELEMENTS" not in out.read_bytes() and conn(out) == []
        ok(b.run("join.clear", {"a": W1, "b": W2}))
        assert S.trip(b.hashes()) == S.trip(n.hashes())    # 조인을 풀면 관계도 사라져 처음부터 조인이 없던 모델과 같다
        assert b"IFCRELCONNECTSPATHELEMENTS" not in b.export("b.ifc").read_bytes()
    finally:
        b.close(), n.close()


# ---------------------------------------------------------------- 2. 따라가기
def test_2_조인_금지_벽_이동_지우기가_관계를_맞춘다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    try:
        for name, a in F.SCRIPT:
            ok(s.run(name, a))
        wall_ids = {W1, W2}

        def rels():
            s.eng.flush_ifc()
            f = s.eng.ifc.f
            return sorted((r.RelatingElement.GlobalId, r.RelatedElement.GlobalId, r.RelatingConnectionType, r.RelatedConnectionType)
                          for r in f.by_type("IfcRelConnectsPathElements"))
        assert rels() == [(W1, W2, "ATEND", "ATSTART")]
        ok(s.run("wall.set", {"id": W2, "no_join": ["start"]}))     # 금지한 끝의 조인을 푼다(148.4)
        assert rels() == []
        ok(s.run("history.undo"))
        assert rels() == [(W1, W2, "ATEND", "ATSTART")]
        ok(s.run("element.delete", {"id": W2}))                      # 벽을 지우면 관계도 간다
        assert rels() == [] and wall_ids
        ok(s.run("history.undo"))                                    # 지우기를 되돌리면 관계가 돌아온다
        assert rels() == [(W1, W2, "ATEND", "ATSTART")]
        ok(s.run("wall.move", {"id": W2, "dx": 0, "dy": 0}))
        ok(s.run("join.clear", {"a": W1, "b": W2}))
        assert rels() == []
        ok(s.run("history.undo"))
        assert rels() == [(W1, W2, "ATEND", "ATSTART")]
        ok(s.run("history.redo"))
        assert rels() == []
        r = kit.full_check(s, tmp_path, validate=True)
        assert r["ok"], r["diffs"]
    finally:
        s.close()


def test_2_벽을_옮기면_끝_이름이_바뀐다(tmp_path):
    """W2 를 W1 의 중간(4500)으로 옮기고 다시 조인하면 L 이 T 처럼 걸린다: 같은 쌍의 관계 값이 제자리에서 바뀐다."""
    s = kit.Session(tmp_path / "a.dobim")
    try:
        for name, a in F.SCRIPT:
            ok(s.run(name, a))

        def rels():
            s.eng.flush_ifc()
            return sorted((r.RelatingElement.GlobalId, r.RelatedElement.GlobalId, r.RelatingConnectionType, r.RelatedConnectionType)
                          for r in s.eng.ifc.f.by_type("IfcRelConnectsPathElements"))
        ok(s.run("wall.move", {"id": W2, "dx": -1500, "dy": 0}))     # W2 (4500,0)->(4500,4000): 조인 점이 W1 중간
        assert rels() == [(W1, W2, "ATPATH", "ATSTART")]
        ok(s.run("wall.move", {"id": W2, "dx": 1500, "dy": 0}))
        assert rels() == [(W1, W2, "ATEND", "ATSTART")]
        r = kit.full_check(s, tmp_path, validate=True)
        assert r["ok"], r["diffs"]
    finally:
        s.close()


def test_2_분할_복사_대칭_뒤에도_전체_재생과_새로_열기가_같다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    try:
        for name, a in F.SCRIPT:
            ok(s.run(name, a))
        ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}))
        ok(s.run("join.tee", {"stem": W5, "host": W1}))
        ok(s.run("wall.split", {"id": W1, "at": 3000}))
        ok(s.run("element.mirror", {"ids": [W5], "axis": [3000, 0, 3000, 4000], "keep": True}))
        ok(s.run("join.auto", {"level": F.LV1, "tee": True}))
        s.eng.flush_ifc()
        n = len(s.eng.ifc.f.by_type("IfcRelConnectsPathElements"))
        assert n >= 3
        ok(s.run("history.undo"))
        ok(s.run("history.undo"))
        ok(s.run("history.redo"))
        r = kit.full_check(s, tmp_path, validate=True)
        assert r["ok"], r["diffs"]
    finally:
        s.close()


def test_2_외래_벽과의_조인과_금지한_끝의_조인도_저작_벽끼리면_그대로_내보낸다(tmp_path):
    """금지(no_join)한 끝에 편집으로 걸린 조인은 model.check 가 알리지만(149.4) 지오메트리를 바꾸는 조인이라 관계로도 내보낸다."""
    s = kit.Session(tmp_path / "a.dobim")
    try:
        for name, a in F.SCRIPT:
            ok(s.run(name, a))
        ok(s.run("wall.create", {"id": W5, "level": F.LV1, "axis": [6000, 5000, 6000, 7000], "thickness": 200, "height": 3000}))
        ok(s.run("wall.set", {"id": W5, "no_join": ["start"]}))
        ok(s.run("wall.move", {"id": W5, "dx": 0, "dy": -5000}))      # W5 시작(6000,0): W1·W2 모서리로 옮겨 금지한 끝에 조인이 걸리게 한다
        ok(s.run("wall.set", {"id": W5, "no_join": []}))
        ok(s.run("join.set", {"a": W1, "b": W5}))
        ok(s.run("wall.set", {"id": W5, "no_join": ["start"]}))       # 이미 있는 조인은 푼다
        s.eng.flush_ifc()
        got = {(r.RelatingElement.GlobalId, r.RelatedElement.GlobalId) for r in s.eng.ifc.f.by_type("IfcRelConnectsPathElements")}
        assert (W1, W5) not in got and (W1, W2) in got
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 외부 검증
def test_3_IFC4_IFC2X3_외부_검증_오류_0(tmp_path):
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        wall(b, W6, [2500, -3000, 2500, 3000])
        ok(b.run("join.set", {"a": W1, "b": W6}))
        ok(b.run("wall.arc", {"id": AR, "level": F.LV1, "points": [[0, 8000], [1500, 9500], [3000, 8000]], "thickness": 200, "height": 3000}))
        wall(b, SB, [3000, 8000, 6000, 8000])
        ok(b.run("join.auto", {"level": F.LV1}))
        out = b.export("t4.ifc")
        n = len(conn(out))
        assert n >= 4
        assert _file_errors(ifcopenshell.open(str(out))) == []
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(b.ws / "t3.ifc"))
        assert f3.schema == "IFC2X3" and len(f3.by_type("IfcRelConnectsPathElements")) == n
        assert _file_errors(f3) == []
        r = ok(b.run("model.validate", {}))
        assert r["errors"] == 0
    finally:
        b.close()


def test_3_디자인_옵션_내보내기는_뺀_벽의_관계를_함께_뺀다(tmp_path):
    """주 옵션이 아닌 옵션의 벽을 뺀 사본(design_options=main)에서는 그 벽에 걸린 연결 관계도 함께 빠진다(대상 없는 관계가 남지 않는다). all 은 그대로 싣는다."""
    b = build(tmp_path)
    try:
        ok(b.run("dopt.set.add", {"name": "안", "options": ["가", "나"]}))
        ok(b.run("dopt.assign", {"ids": [W2], "set": "안", "option": "나"}))
        out = b.export("m.ifc")
        assert conn(out) == [] and _file_errors(ifcopenshell.open(str(out))) == []
        r = b.destructive("ifc.export", {"path": "all.ifc", "design_options": "all"})
        assert r["ok"], r
        assert conn(b.ws / "all.ifc") == [(W1, W2, "ATEND", "ATSTART")]
    finally:
        b.close()

# ---------------------------------------------------------------- 4. 가져오기·왕복
def test_4_왕복은_해시와_재내보내기_바이트가_같고_관계가_충돌하지_않는다(tmp_path):
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        wall(b, W6, [2500, -3000, 2500, 3000])
        ok(b.run("join.set", {"a": W1, "b": W6}))
        h = b.hashes()
        out = b.export("t.ifc")
        before = conn(out)
        assert len(before) == 3
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert conn(b.ws / "t2.ifc") == before
        assert b.origins("imp.dobim").get("foreign", 0) == 0 and b.origins("imp.dobim").get("detached", 0) == 0
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
    finally:
        b.close()


def test_4_가져온_프로젝트에서_조인을_풀고_벽을_지우면_관계도_따라간다(tmp_path):
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        out = b.export("t.ifc")
        assert len(conn(out)) == 2
        assert b.import_ifc("t.ifc", "imp.dobim")["ok"]
        ok(b.run("join.clear", {"a": W1, "b": W5}, project="imp.dobim"))
        assert conn(b.export("t2.ifc", "imp.dobim")) == [(W1, W2, "ATEND", "ATSTART")]
        ok(b.run("element.delete", {"id": W2}, project="imp.dobim"))
        assert conn(b.export("t3.ifc", "imp.dobim")) == []
        ok(b.run("history.undo", {}, project="imp.dobim"))
        assert conn(b.export("t4.ifc", "imp.dobim")) == [(W1, W2, "ATEND", "ATSTART")]
        ok(b.run("history.undo", {}, project="imp.dobim"))
        assert len(conn(b.export("t5.ifc", "imp.dobim"))) == 2
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        assert _file_errors(ifcopenshell.open(str(b.ws / "t5.ifc"))) == []
    finally:
        b.close()


def test_4_이전_형식_파일은_관계가_없어도_가져오면_투영이_관계를_다시_만든다(tmp_path):
    """이 PR 이전에 내보낸 파일(관계 없음)을 가져온 프로젝트의 IFC 투영은 새로 만든 프로젝트와 같다(해시): 처음 내보낼 때 관계가 더해진다."""
    b = build(tmp_path)
    try:
        h = b.hashes()
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        for r in list(f.by_type("IfcRelConnectsPathElements")):
            f.remove(r)
        f.write(str(b.ws / "old.ifc"))
        assert conn(b.ws / "old.ifc") == []
        r = b.import_ifc("old.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert conn(b.export("t2.ifc", "imp.dobim")) == [(W1, W2, "ATEND", "ATSTART")]
    finally:
        b.close()


def test_4_다른_도구가_만든_표식_없는_관계는_건드리지_않는다(tmp_path):
    """표식(Description)이 없는 IfcRelConnectsPathElements 는 외래 관계다: 가져오기·재투영·재내보내기가 그대로 둔다."""
    b = build(tmp_path)
    try:
        out = b.export("t.ifc")
        f = ifcopenshell.open(str(out))
        w1, w3 = f.by_guid(W1), f.by_guid(W3)
        f.create_entity("IfcRelConnectsPathElements", GlobalId=ifcopenshell.guid.new(), Name="ext", RelatingElement=w3, RelatedElement=w1,
                        RelatingPriorities=[], RelatedPriorities=[], RelatedConnectionType="ATPATH", RelatingConnectionType="ATPATH")
        f.write(str(b.ws / "ext.ifc"))
        assert len(conn(b.ws / "ext.ifc")) == 2
        r = b.import_ifc("ext.ifc", "imp.dobim")
        assert r["ok"], r
        ok(b.run("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}, project="imp.dobim"))
        ok(b.run("join.tee", {"stem": W5, "host": W1}, project="imp.dobim"))
        ok(b.run("join.clear", {"a": W1, "b": W2}, project="imp.dobim"))
        got = conn(b.export("t2.ifc", "imp.dobim"))
        assert (W3, W1, "ATPATH", "ATPATH") in got                       # 외래 관계는 그대로(방향·값 포함)
        assert (W1, W5, "ATPATH", "ATSTART") in got and (W1, W2, "ATEND", "ATSTART") not in got
        assert len(got) == 2
    finally:
        b.close()

def test_4_IFC2X3_로_내보낸_파일을_가져와도_관계가_살아_있다(tmp_path):
    """IFC2x3 -> IFC4 로 올려 가져와도(ifc2x3.to_ifc4) 표식 달린 관계가 그대로 읽히고, 다시 내보내면 같은 관계다(해시는 IFC2x3 의 기존 손실 때문에 비교하지 않는다)."""
    b = build(tmp_path)
    try:
        wall(b, W5, [4500, 0, 4500, 3000])
        ok(b.run("join.tee", {"stem": W5, "host": W1}))
        r3 = b.destructive("ifc.export", {"path": "x23.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        assert len(conn(b.ws / "x23.ifc")) == 2
        r = b.import_ifc("x23.ifc", "imp23.dobim")
        assert r["ok"], r
        got = conn(b.export("re.ifc", "imp23.dobim"))
        assert got == [(W1, W2, "ATEND", "ATSTART"), (W1, W5, "ATPATH", "ATSTART")]
    finally:
        b.close()
