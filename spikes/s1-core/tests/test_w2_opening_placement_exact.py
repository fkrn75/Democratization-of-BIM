# SPDX-License-Identifier: MPL-2.0
"""W2 아흔아홉 번째 PR(라이브 = 새로 열기 수치 일치: 문·창 개구부 배치의 마지막 자리 잡음 제거, baseline.md 157.8 ① -> 158절).

#170~#173 으로 라이브 IFC 와 파일을 새로 연 엔진의 IFC 는 의미 해시·IFC 규칙·엔티티 다중집합(실수는 5자리 반올림)까지 같아졌다. 남은 차이는 실수의 마지막 자리뿐이었다.
이 시험은 반올림 없이(실수 repr = 비트, 그리고 IFC 에 적히는 문자열) 견준다.
원인(최소 재현으로 확인): 새 개구부(IfcOpeningElement)를 만들 때 배치를 `_place` 로 놓은 **뒤** `feature.add_feature` 를 부르면 ifcopenshell 이 이미 놓인 배치를
4x4 행렬로 왕복 재계산(단위 변환·역행렬·방향 재정규화)해 점·방향 비율의 마지막 자리에 잡음을 넣는다. 라이브 엔진이 개구부를 제자리에서 고치면 `_place` 값 그대로라
정확하고, 파일을 새로 열면 새로 만들어 잡음이 낀다(호스트 벽이 대각선·곡선·소수 좌표이거나 옮겨진 경우). 수정: 관계를 이은 뒤에 배치를 놓는다(`IfcModel.attach_opening`).
1. 최소 재현: 곡선 벽 위 문·창, 대각선 벽, 소수 좌표 벽, 벽 이동·회전·대칭 뒤 라이브 = 새로 연 엔진(반올림 없는 엔티티 다중집합·STEP 줄·의미 해시)
2. 개구부 배치 = `_place` 입력의 정확한 비트(문·창 본체와 같은 값), 그리고 이 수정이 기대는 ifcopenshell 동작(배치가 없는 개구부에 add_feature 는 배치를 만들지 않는다)
3. 같은 부류 훑기: 요소 종류별 시나리오(새·가져온 프로젝트)
4. 무작위 편집 열(삭제·되돌리기·다시 하기 포함): 여러 시드·새·가져온 프로젝트
5. 내보낸 IFC4·IFC2X3 의 개구부 값이 정확하고 스키마 검증을 통과하며 왕복한다
합성 데이터만 쓴다."""
import random
import re
from collections import Counter

import ifcopenshell
import ifcopenshell.api.feature as api_feature
import ifcopenshell.api.root as api_root
import pytest

import kit
import test_w2_flush_spec_incremental as T
from test_w2_undo_covers_fresh_parity import (BEAM, COL, CURT, DOOR, SWEEP, WIN, WIN2, authored, exported, imported_session, ok,  # noqa: F401  (픽스처·도구 재사용)
                                              problems)
from dobim_core import fixture as F
from dobim_core.engine import Engine

mk = kit.mkid
ARC, CWIN, CDOOR = mk("1", 300), mk("9", 301), mk("2", 300)    # 곡선 벽·그 위 창·문
DW, DWIN, DDOOR = mk("1", 310), mk("9", 310), mk("2", 310)     # 대각선 벽·창·문
SW, SWIN, SDOOR = mk("1", 311), mk("9", 311), mk("2", 311)     # 원점에서 떨어진 소수 좌표 직선 벽·창·문
ARCP = [[0, 8000], [3000, 9500], [6000, 8000]]
ARCP2 = [[0, 8000], [3000, 10000], [6000, 8000]]
MODES = ["new", "imported"]


# ---------------------------------------------------------------- 도구: 반올림 없는 견줌
def _v(v):
    if hasattr(v, "is_a"):
        return f"<{v.is_a()}>"
    if isinstance(v, float):
        return repr(v)   # 반올림하지 않는다: repr 이 같으면 비트가 같다
    if isinstance(v, tuple):
        return tuple(sorted(_v(x) for x in v))
    return str(v)


def table_exact(eng) -> Counter:
    """엔티티 다중집합(번호·GlobalId 를 뺀 클래스·속성), 실수는 반올림 없이."""
    rows = []
    for e in eng.ifc.f:
        info = e.get_info(recursive=False, include_identifier=False)
        cls = info.pop("type")
        rows.append((cls, "; ".join(f"{k}={_v(v)}" for k, v in sorted(info.items()) if k != "GlobalId")))
    return Counter(rows)


_REF = re.compile(r"#\d+")
_GID = re.compile(r"'[0-9A-Za-z_$]{22}'")


def table_step(eng) -> Counter:
    """IFC 파일에 적히는 STEP 줄(엔티티 번호 참조·GlobalId 문자열을 뺌)의 다중집합: 직렬화 문자열 기준."""
    rows = Counter()
    for e in eng.ifc.f:
        s = str(e)
        s = s.split("=", 1)[1] if "=" in s else s
        s = _REF.sub("#", s)
        rows[_GID.sub("'G'", s) if e.is_a("IfcRoot") else s] += 1
    return rows


def same_exact(s, label, express=False):
    """flush 한 뒤 라이브 IFC = 파일을 새로 연 엔진: 의미 해시 + 반올림 없는 엔티티 다중집합 + STEP 줄."""
    s.eng.flush_ifc()
    ref = Engine(s.path, "ref")
    try:
        ref.flush_ifc()
        assert s.eng.ifc_hash() == ref.ifc_hash(), f"{label}: 라이브 IFC 가 새로 연 엔진과 의미 해시가 다르다"
        a, b = table_exact(s.eng), table_exact(ref)
        assert a == b, f"{label}: 엔티티가 반올림 없이 다르다 라이브에만={sorted((a - b).items())[:3]} 새로연쪽에만={sorted((b - a).items())[:3]}"
        sa, sb = table_step(s.eng), table_step(ref)
        assert sa == sb, f"{label}: STEP 줄이 다르다 라이브에만={sorted((sa - sb).items())[:2]} 새로연쪽에만={sorted((sb - sa).items())[:2]}"
    finally:
        ref.close()
    if express:
        assert problems(s.eng) == [], f"{label}: {problems(s.eng)[:3]}"


def open_session(tmp_path, exported_, mode):
    return authored(tmp_path) if mode == "new" else imported_session(tmp_path, exported_)


def _axis(pl):
    """배치의 (점 좌표, 지역 z 방향 비율, 지역 x 방향 비율)."""
    a = pl.RelativePlacement
    return (tuple(a.Location.Coordinates), tuple(a.Axis.DirectionRatios) if a.Axis else None, tuple(a.RefDirection.DirectionRatios) if a.RefDirection else None)


def fills(f):
    """(개구부, 그것이 채워진 문·창) 쌍."""
    out = []
    for op in f.by_type("IfcOpeningElement"):
        for r in op.HasFillings or ():
            out.append((op, r.RelatedBuildingElement))
    return out


def place_hosts(s):
    """대각선 벽·소수 좌표 벽·곡선 벽에 문·창을 놓는다."""
    for nm, a in (("wall.create", dict(id=DW, level=F.LV1, axis=[0, -6000, 4000, -3000], thickness=200)),
                  ("door.place", dict(id=DDOOR, host=DW, offset=1500, width=900, height=2100)),
                  ("family.place", dict(id=DWIN, family="window.fixed", host=DW, offset=3000)),
                  ("wall.create", dict(id=SW, level=F.LV1, axis=[333.3333, -9000.17, 5987.7771, -9000.17], thickness=200)),
                  ("door.place", dict(id=SDOOR, host=SW, offset=1500.5, width=900, height=2100)),
                  ("family.place", dict(id=SWIN, family="window.fixed", host=SW, offset=3000.25)),
                  ("wall.arc", dict(id=ARC, level=F.LV1, points=ARCP, thickness=200)),
                  ("door.place", dict(id=CDOOR, host=ARC, offset=1500, width=900, height=2100)),
                  ("family.place", dict(id=CWIN, family="window.fixed", host=ARC, offset=3500))):
        ok(s.run(nm, a))
    s.eng.flush_ifc()


# ---------------------------------------------------------------- 1. 최소 재현
@pytest.mark.parametrize("mode", MODES)
def test_1_재현_곡선_벽_축을_바꾼_뒤_문의_개구부_배치가_새로_연_엔진과_비트까지_같다(tmp_path, exported, mode):
    """baseline 157.8 ① 의 재현: 곡선 벽에 놓인 문을 `wall.arc_set` 으로 다시 놓으면 개구부 배치 좌표 하나가 `1205.1889203929477` 대 `…472`(라이브 대 새로 연 엔진)."""
    s = open_session(tmp_path, exported, mode)
    try:
        ok(s.run("wall.arc", dict(id=ARC, level=F.LV1, points=ARCP, thickness=200)))
        ok(s.run("door.place", dict(id=CDOOR, host=ARC, offset=1500, width=900, height=2100)))
        same_exact(s, "문 놓기")
        ok(s.run("wall.arc_set", dict(id=ARC, points=ARCP2)))
        same_exact(s, "축 바꾸기")
        op = s.eng.ifc.openings[CDOOR]
        assert tuple(op.ObjectPlacement.RelativePlacement.Location.Coordinates)[:2] == (870.5523333080682, 1205.1889203929477)   # 정확한 설계 값(문 본체와 같다)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_대각선_벽과_소수_좌표_벽의_문_창을_편집하고_벽을_옮겨도_비트까지_같다(tmp_path, exported, mode):
    """곡선 벽만의 문제가 아니었다: 호스트 벽의 배치가 자명하지 않으면(대각선·소수 좌표) 새로 만든 개구부의 점·방향 비율에 행렬 왕복 잡음이 끼었다."""
    s = open_session(tmp_path, exported, mode)
    try:
        place_hosts(s)
        same_exact(s, "처음")
        for name, args in (("wall.set", dict(id=DW, thickness=300)), ("door.set", dict(id=DDOOR, offset=1700)), ("family.set", dict(id=DWIN, offset=2800)),
                           ("wall.move", dict(id=DW, dx=777, dy=333)), ("wall.move", dict(id=SW, dx=123.456, dy=78.9)), ("door.set", dict(id=SDOOR, offset=1700.75)),
                           ("wall.set", dict(id=SW, thickness=250)), ("wall.arc_set", dict(id=ARC, points=ARCP2)), ("family.set", dict(id=CWIN, offset=3300)),
                           ("wall.move", dict(id=ARC, dx=100, dy=50)), ("family.set_type", dict(id=CWIN, type_values={"width": 700}))):
            ok(s.run(name, args))
            same_exact(s, name)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_호스트_문_창이_달린_벽을_회전_대칭_삭제_되돌려도_비트까지_같다(tmp_path, exported, mode):
    s = open_session(tmp_path, exported, mode)
    try:
        place_hosts(s)
        ok(s.run("element.rotate", dict(ids=[DW], center=[1000, -5000], angle=37)))
        same_exact(s, "회전")
        ok(s.run("element.mirror", dict(ids=[DW], axis=[3000, 0, 3000, 4000], keep=True)))
        same_exact(s, "대칭")
        for subject in (DW, ARC, SW):
            ok(s.run("element.delete", dict(id=subject)))
            same_exact(s, f"삭제 {subject[-3:]}")
            ok(s.run("history.undo", {}))
            same_exact(s, f"삭제 되돌림 {subject[-3:]}")
        ok(s.run("history.redo", {}))
        ok(s.run("history.undo", {}))
        same_exact(s, "다시 하고 되돌림")
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 개구부 배치 = `_place` 입력의 정확한 비트
@pytest.mark.parametrize("mode", MODES)
def test_2_문과_창의_개구부_배치는_문_창_본체와_같은_정확한_값이다(tmp_path, exported, mode):
    """개구부와 그것이 채워진 문·창은 같은 호스트 틀의 같은 점·같은 방향에 놓인다(`_place` 입력). 새로 만든 개구부든 제자리에서 고친 개구부든 비트까지 같다.
    이 수정은 ifcopenshell `add_feature` 가 배치 없는 개구부에는 배치를 만들지 않는다는 동작에 기댄다: 그 동작이 바뀌면 이 시험이 바로 실패한다."""
    s = open_session(tmp_path, exported, mode)
    try:
        place_hosts(s)
        for step in ("처음", "편집 뒤"):
            if step == "편집 뒤":
                ok(s.run("wall.arc_set", dict(id=ARC, points=ARCP2)))
                ok(s.run("wall.move", dict(id=DW, dx=777, dy=333)))
                ok(s.run("door.set", dict(id=SDOOR, offset=1700.75)))
                s.eng.flush_ifc()
            pairs = [(op, e) for op, e in fills(s.eng.ifc.f) if op.Name.endswith("-opening")]
            assert len(pairs) >= 6, len(pairs)
            for op, e in pairs:
                assert _axis(op.ObjectPlacement) == _axis(e.ObjectPlacement), f"{step} {e.Name}: 개구부 배치가 본체와 비트까지 같지 않다"
                assert op.ObjectPlacement.PlacementRelTo == e.ObjectPlacement.PlacementRelTo
            # 직선·축 정렬이 아닌 호스트에서도 지역 z 방향은 정확히 (0, 0, 1) 이다(행렬 왕복은 (-8.4e-17, 0, 0.9999999999999999) 같은 값을 만들었다)
            for op, _e in pairs:
                assert _axis(op.ObjectPlacement)[1] == (0.0, 0.0, 1.0), (step, op.Name, _axis(op.ObjectPlacement)[1])
    finally:
        s.close()


def test_2_ifcopenshell_add_feature_는_배치가_없는_개구부에_배치를_만들지_않는다():
    """`IfcModel.attach_opening` 이 기대는 라이브러리 동작: 개구부에 배치가 없으면 add_feature 는 배치 재계산을 건너뛴다(배치가 있으면 행렬 왕복으로 갈아 끼운다).
    이 동작이 바뀌면 개구부 배치의 마지막 자리 일치가 깨지므로 여기서 바로 알린다."""
    f = ifcopenshell.file(schema="IFC4")
    wall = api_root.create_entity(f, ifc_class="IfcWall")
    op = api_root.create_entity(f, ifc_class="IfcOpeningElement")
    assert op.ObjectPlacement is None
    api_feature.add_feature(f, feature=op, element=wall)
    assert op.ObjectPlacement is None   # 건너뛴다
    assert op.VoidsElements[0].RelatingBuildingElement == wall


def test_2_attach_opening_은_정확한_origin_xdir_을_그대로_놓는다(tmp_path):
    """호스트 틀·값이 자명하지 않아도(방향이 길이 1 에서 한 자리 어긋난 값, 큰 좌표) 입력 비트가 그대로 나온다."""
    s = authored(tmp_path)
    try:
        m = s.eng.ifc
        wall = m.ents[F.W2]
        door = m.ents[F.D1]
        f = m.f
        op = api_root.create_entity(f, ifc_class="IfcOpeningElement")
        origin = (870.5523333080682, 1205.1889203929477, 0.1 + 0.2)
        xdir = (0.7554427447362916, 0.6552146666744405, 0.0)
        m.attach_opening(op, wall, door, origin, xdir)
        c, z, x = _axis(op.ObjectPlacement)
        assert c == origin and x == xdir and z == (0.0, 0.0, 1.0)
        assert op.ObjectPlacement.PlacementRelTo == wall.ObjectPlacement
        assert [r.RelatedBuildingElement for r in op.HasFillings] == [door]
        assert [r.RelatingBuildingElement for r in op.VoidsElements] == [wall]
        with pytest.raises(AssertionError):   # 배치를 먼저 놓은 개구부는 거절(add_feature 가 값을 흐린다)
            m.attach_opening(op, wall, door, origin, xdir)
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 같은 부류 훑기: 요소 종류별 시나리오
def ty(s, inst):
    return s.eng.st.el[inst]["params"]["type"]


SCEN = {   # 이름: (단계 목록(명령, 인자) 또는 s -> (명령, 인자), 끝에 지우고 되돌릴 요소(없으면 None))
    "벽 W2(문 호스트) 이동·분할·두께": ([("wall.move", {"id": F.W2, "dx": 500, "dy": 0}), ("wall.split", {"id": F.W2, "at": 1900}), ("wall.set", {"id": F.W2, "thickness": 300})], F.W2),
    "벽 W3(창 호스트) 두께·층·유형": ([("wall.set", {"id": F.W3, "thickness": 350}), ("wall.layers", {"id": F.W3, "layers": [{"material": "M0", "thickness": 100}, {"material": "M1", "thickness": 150}]}),
                                 ("wall.type.set", {"ids": [F.W3], "type": T.WT1}), ("wall.set", {"id": F.W3, "height": 2800})], F.W3),
    "문 편집": ([("door.set", {"id": F.D1, "offset": 1800, "width": 1000}), ("door.set", {"id": F.D1, "name": "d9"})], F.D1),
    "창 개별 형상·옮기기·호스트 두께": ([("family.set_type", {"id": WIN, "type_values": {"width": 600}}), ("wall.set", {"id": F.W3, "thickness": 350}), ("family.set", {"id": WIN, "offset": 2200}),
                               ("family.set_type", {"id": WIN, "type_values": {"width": 900}}), ("wall.set", {"id": F.W3, "thickness": 200})], WIN),
    "문 패밀리 인스턴스 값": ([("family.set_type", {"id": DOOR, "type_values": {"width": 1200}}), ("family.set", {"id": DOOR, "offset": 1900})], DOOR),
    "패밀리 타입 값·복제·이름": ([lambda s: ("family.type.set", {"type": ty(s, WIN), "values": {"width": 1300.0}}),
                           lambda s: ("family.type.duplicate", {"type": ty(s, WIN), "name": "복제창", "values": {"width": 1500.0}}),
                           lambda s: ("family.type.rename", {"type": ty(s, WIN), "name": "개정창"})], WIN),
    "곡선 벽 만들기·축 바꾸기·옮기기": ([("wall.arc", {"id": ARC, "level": F.LV1, "points": ARCP, "thickness": 200}), ("wall.arc_set", {"id": ARC, "points": ARCP2}),
                              ("wall.move", {"id": ARC, "dx": 100, "dy": 0}), ("wall.set", {"id": ARC, "thickness": 300}),
                              ("wall.layers", {"id": ARC, "layers": [{"material": "M0", "thickness": 150}, {"material": "M1", "thickness": 150}]}),
                              ("wall.arc_set", {"id": ARC, "points": [[0, 8000], [3000, 9000], [6000, 8000]]})], ARC),
    "곡선 벽에 문": ([("wall.arc", {"id": ARC, "level": F.LV1, "points": ARCP, "thickness": 200}),
                  ("door.place", {"id": CDOOR, "host": ARC, "offset": 1500, "width": 900, "height": 2100}), ("wall.arc_set", {"id": ARC, "points": ARCP2}),
                  ("door.set", {"id": CDOOR, "offset": 1800})], ARC),
    "곡선 벽에 창(패밀리)": ([("wall.arc", {"id": ARC, "level": F.LV1, "points": ARCP, "thickness": 200}),
                       ("family.place", {"id": CWIN, "family": "window.fixed", "host": ARC, "offset": 3500}), ("wall.arc_set", {"id": ARC, "points": ARCP2}),
                       ("family.set", {"id": CWIN, "offset": 3300}), ("family.set_type", {"id": CWIN, "type_values": {"width": 700}})], ARC),
    "대각선 벽에 문·창": ([("wall.create", {"id": DW, "level": F.LV1, "axis": [0, -6000, 4000, -3000], "thickness": 200}),
                      ("door.place", {"id": DDOOR, "host": DW, "offset": 1500, "width": 900, "height": 2100}),
                      ("family.place", {"id": DWIN, "family": "window.fixed", "host": DW, "offset": 3000}), ("wall.move", {"id": DW, "dx": 777, "dy": 333}),
                      ("wall.set", {"id": DW, "thickness": 300})], DW),
    "소수 좌표 직선 벽에 문·창": ([("wall.create", {"id": SW, "level": F.LV1, "axis": [333.3333, -9000.17, 5987.7771, -9000.17], "thickness": 200}),
                           ("door.place", {"id": SDOOR, "host": SW, "offset": 1500.5, "width": 900, "height": 2100}),
                           ("family.place", {"id": SWIN, "family": "window.fixed", "host": SW, "offset": 3000.25}), ("wall.move", {"id": SW, "dx": 123.456, "dy": 78.9})], SW),
    "레벨 높이": ([("level.set", {"id": F.LV2, "elevation": 3600}), ("level.set", {"id": F.LV2, "elevation": 3300})], None),
    "요소 복사·대칭·회전": ([("element.copy", {"ids": [F.W3], "dx": 0, "dy": -3000}), ("element.mirror", {"ids": [F.W2], "axis": [3000, 0, 3000, 4000], "keep": True}),
                       ("element.rotate", {"ids": [F.W1], "center": [3000, 2000], "angle": 90})], None),
}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", list(SCEN))
def test_3_호스트_개구부를_가진_요소를_종류별로_편집해도_라이브가_새로_연_엔진과_비트까지_같다(tmp_path, exported, mode, name):
    """단계마다 flush 한 뒤 라이브 = 새로 연 엔진(의미 해시 + 반올림 없는 엔티티 다중집합 + STEP 줄). 끝에 주 대상을 지우고 되돌리고 다시 하고 되돌린다."""
    steps, subject = SCEN[name]
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        accepted = 0
        for k, st in enumerate(steps):
            nm, args = st(s) if callable(st) else st
            if not s.run(nm, args)["ok"]:
                continue   # 거절은 두 쪽 모두 같은 입력에 같다
            accepted += 1
            same_exact(s, f"{name}/{nm}#{k}")
        assert accepted >= max(1, len(steps) - 1), (name, accepted)
        if subject is not None and subject in s.eng.st.el:
            ok(s.run("element.delete", {"id": subject}))
            same_exact(s, f"{name} 삭제")
            ok(s.run("history.undo", {}))
            same_exact(s, f"{name} 삭제 되돌림")
            ok(s.run("history.redo", {}))
            ok(s.run("history.undo", {}))
            same_exact(s, f"{name} 다시 하고 되돌림")
    finally:
        s.close()


# ---------------------------------------------------------------- 4. 무작위 편집 열
@pytest.mark.parametrize("mode,seed", [("new", 2), ("new", 8), ("new", 9), ("new", 23), ("new", 25), ("imported", 25), ("imported", 38), ("imported", 48), ("imported", 55)])
def test_4_무작위_편집_열에서도_라이브가_새로_연_엔진과_비트까지_같다(tmp_path, exported, mode, seed):
    """#170~#173 의 열(gen_ops 80 편집 + 삭제·되돌리기 쌍 8): main 에서는 이 시드들이 실수 마지막 자리로만 갈라진다(의미 해시·반올림 엔티티 다중집합은 같다)."""
    rng = random.Random(seed)
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        ops = T.gen_ops(rng, 80, {})
        for _ in range(8):
            ops.insert(rng.randrange(len(ops)), ("element.delete", {"id": rng.choice([F.W3, F.W2, T.GRID[8], F.D1, BEAM, SWEEP, F.S1, WIN2, DOOR])}))
            ops.insert(rng.randrange(len(ops)), ("history.undo", {}))
        accepted, i, nb = 0, 0, 0
        while i < len(ops):
            m = rng.choice([1, 2, 3])
            for name, args in ops[i:i + m]:
                accepted += bool(s.run(name, args)["ok"])
            i += m
            nb += 1
            s.eng.flush_ifc()
            if nb % 9 == 0:
                same_exact(s, f"seed {seed} op {i}")
        assert accepted >= 30, accepted
        same_exact(s, f"seed {seed} 끝", express=True)
    finally:
        s.close()


# ---------------------------------------------------------------- 5. 내보낸 IFC
def test_5_내보낸_IFC4_IFC2x3_의_개구부_배치는_정확하고_스키마_검증을_통과하고_왕복한다(tmp_path):
    s = authored(tmp_path)
    try:
        place_hosts(s)
        for name, args in (("wall.arc_set", dict(id=ARC, points=ARCP2)), ("wall.move", dict(id=DW, dx=777, dy=333)), ("element.rotate", dict(ids=[SW], center=[1000, -9000], angle=21)),
                           ("element.delete", dict(id=DW)), ("history.undo", {})):
            ok(s.run(name, args))
        s.eng.flush_ifc()
        for schema, fn in (("IFC4", "m4.ifc"), ("IFC2X3", "m2.ifc")):
            a = {"path": fn} if schema == "IFC4" else {"path": fn, "schema": schema}
            r = s.run("ifc.export", a)
            if not r["ok"]:
                r = s.run("ifc.export", a, confirm=r["error"]["details"]["confirm_token"])
            assert r["ok"], r
            f = ifcopenshell.open(str(tmp_path / fn))
            pairs = [(op, e) for op, e in fills(f) if op.Name.endswith("-opening")]
            assert len(pairs) >= 6, (schema, len(pairs))
            for op, e in pairs:
                assert _axis(op.ObjectPlacement) == _axis(e.ObjectPlacement), (schema, e.Name)
            import ifcopenshell.validate as IV
            lg = IV.json_logger()
            IV.validate(f, lg, express_rules=True)
            errs = [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
                    and "IfcSurfaceStyle" not in x["message"]]
            assert errs == [], (schema, errs)
        want, path = s.eng.ifc_hash(), s.path
        s.close()
        s = kit.Session(path, create=False)   # 왕복: 저장된 프로젝트를 다시 열어도 같은 해시
        assert s.eng.ifc_hash() == want
    finally:
        s.close()
