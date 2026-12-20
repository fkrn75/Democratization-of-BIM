# SPDX-License-Identifier: MPL-2.0
"""W2 아흔여덟 번째 PR(표현을 바꾸거나 지운 뒤 라이브 IFC 에만 남는 고아 엔티티 정리, baseline.md 156.8·156.9 -> 157절).

편집 중인 모델(라이브)의 IFC 는 파일을 새로 연 엔진의 IFC 와 의미 해시·IFC 규칙뿐 아니라 엔티티 다중집합까지 같아야 한다. 무작위 편집 열에서 라이브에만
아무도 참조하지 않는 형상(IfcGeometricCurveSet·IfcCsgSolid·IfcExtrudedAreaSolid 와 좌표·배치 …)이 남아 파일이 편집할수록 불어났다.
원인(최소 재현으로 확인): 표현을 걷는 경로가 하위 엔티티를 지우는 방식이 틀렸다. ifcopenshell 의 `remove_deep2` 는 시작 요소에 역참조가 있으면(그 항목을 가리키는
표현이 아직 있으면) 아무것도 지우지 않는다. 그런데 `family/ifcproj._drop_rep_deep`·`ifc_model._set_axis` 는 표현을 지우기 전에 항목에 `remove_deep2` 를 불렀다.
1. 최소 재현·원인: 개별 형상(set_type 으로 타입과 달라진)을 가진 창을 다시 투영·지워도, 타입 값을 바꿔도, 곡선 벽의 축을 바꿔도 고아가 남지 않는다
   (층 구성 벽 유형 교체·삭제에서 나온다고 적혔던 것은 호스트 벽에 달린 창 인스턴스의 개별 표현이었다)
2. 같은 부류 훑기: 표현을 바꾸거나 지우는 명령을 요소 종류별로(벽·곡선 벽·스택 벽·스윕·문·창·기둥·패밀리 타입·커튼월·슬래브·지붕·계단·난간·보·보 시스템·기초·실·솔리드·
   승강기·대지·개구) 새 프로젝트·가져온 프로젝트에서 돌려 단계마다 라이브 = 새로 연 엔진(엔티티 다중집합까지)이고 고아가 없다
3. 무작위 편집 열(삭제·되돌리기·다시 하기 포함): 여러 시드·새·가져온 프로젝트에서 라이브 = 새로 연 엔진(엔티티 다중집합까지)
4. 내보낸 IFC4·IFC2X3 가 스키마 검증을 통과하고 왕복한다
합성 데이터만 쓴다."""
import random
import shutil
from collections import Counter

import ifcopenshell
import pytest

import kit
import test_w2_flush_spec_incremental as T
from test_w2_undo_covers_fresh_parity import (BEAM, COL, CURT, DOOR, SWEEP, WIN, WIN2, authored, exported, imported_session, ok,  # noqa: F401  (픽스처·도구 재사용)
                                              problems)
from dobim_core import fixture as F
from dobim_core.engine import Engine

mk = kit.mkid
ARC, SPIR, SKET, ELEV, SITE, SSEP, BSYS, TRUSS, REV, STK, FND, OPN = (mk("1", 300), mk("7", 300), mk("7", 301), mk("d", 300), mk("e", 301), mk("8", 300), mk("9", 300),
                                                                  mk("9", 301), mk("9", 302), mk("9", 25), mk("9", 71), mk("9", 21))
BL = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]


# ---------------------------------------------------------------- 도구
def _v(v):
    if hasattr(v, "is_a"):
        return f"<{v.is_a()}>"
    if isinstance(v, float):
        return f"{round(v, 5) + 0.0}"   # 같은 값을 다른 경로로 계산해 마지막 자리가 다른 잡음은 같게 본다
    if isinstance(v, tuple):
        return tuple(sorted(_v(x) for x in v))
    return str(v)


def table(eng) -> Counter:
    """엔티티 다중집합(번호·GlobalId 를 뺀 클래스·속성). 라이브에만 있는 고아 엔티티도 잡는다(IFC 의미 해시는 보지 못한다)."""
    rows = []
    for e in eng.ifc.f:
        info = e.get_info(recursive=False, include_identifier=False)
        cls = info.pop("type")
        rows.append((cls, "; ".join(f"{k}={_v(v)}" for k, v in sorted(info.items()) if k != "GlobalId")))
    return Counter(rows)


def orphans(eng) -> Counter:
    """아무도 가리키지 않는 엔티티(IfcRoot·소유 기록·재료 표현·좌표 변환은 원래 그렇다)의 클래스별 개수."""
    f = eng.ifc.f
    return Counter(e.is_a() for e in f if not e.is_a("IfcRoot") and not e.is_a("IfcOwnerHistory") and not e.is_a("IfcMaterialDefinitionRepresentation")
                   and not e.is_a("IfcMapConversion") and not f.get_inverse(e))


def same(s, label, base=None, express=False):
    """flush 한 뒤 라이브 IFC = 파일을 새로 연 엔진(의미 해시 + 엔티티 다중집합), 고아 엔티티는 처음(base) 그대로다."""
    s.eng.flush_ifc()
    ref = Engine(s.path, "ref")
    try:
        ref.flush_ifc()
        assert s.eng.ifc_hash() == ref.ifc_hash(), f"{label}: 라이브 IFC 가 새로 연 엔진과 다르다"
        a, b = table(s.eng), table(ref)
        assert a == b, f"{label}: 엔티티가 다르다 라이브에만={sorted((a - b).items())[:3]} 새로연쪽에만={sorted((b - a).items())[:3]}"
    finally:
        ref.close()
    if base is not None:
        assert orphans(s.eng) == base, f"{label}: 고아 엔티티 {dict(orphans(s.eng) - base)}"
    if express:
        assert problems(s.eng) == [], f"{label}: {problems(s.eng)[:3]}"


def open_session(tmp_path, exported_, mode):
    """mode: 'new' = 저작 프로젝트(기준 모델 + 창·문), 'imported' = 그 모델을 IFC 로 내보냈다 다시 가져온 프로젝트."""
    if mode == "new":
        s = authored(tmp_path)
    else:
        s = imported_session(tmp_path, exported_)
    return s


MODES = ["new", "imported"]


# ---------------------------------------------------------------- 1. 최소 재현·원인
@pytest.mark.parametrize("mode", MODES)
def test_1_재현_개별_형상을_가진_창을_다시_투영하고_지워도_고아_형상이_남지_않는다(tmp_path, exported, mode):
    """main 에서는 set_type 으로 타입과 달라진 창(자기 표현을 가진다)을 다시 투영할 때마다 옛 평면 기호(IfcGeometricCurveSet)·몸체 솔리드가 라이브에만 남았다."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        for name, args in (("family.set_type", {"id": WIN, "type_values": {"width": 600}}), ("wall.set", {"id": F.W3, "thickness": 350}),
                           ("wall.set", {"id": F.W3, "thickness": 250}), ("family.set_type", {"id": WIN, "type_values": {"width": 700}}),
                           ("element.delete", {"id": WIN}), ("history.undo", {}), ("element.delete", {"id": F.W3}), ("history.undo", {}),
                           ("history.redo", {}), ("history.undo", {})):
            ok(s.run(name, args))
            s.eng.flush_ifc()
            assert orphans(s.eng) == base, f"{name}: {dict(orphans(s.eng) - base)}"
        same(s, "끝", base)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_층_구성_벽_유형_교체와_삭제에서도_고아_형상이_남지_않는다(tmp_path, exported, mode):
    """baseline 156.8 이 적은 열: 층 구성을 준 벽에 창을 놓고(개별 형상) 벽 유형을 바꾸고 지운다. 고아는 층 구성 때문이 아니라 호스트에 달린 창의 개별 표현에서 나왔다."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        g = T.GRID[8]
        ok(s.run("wall.layers", {"id": g, "layers": [{"material": "M0", "thickness": 300}]}))
        ok(s.run("family.place", {"id": mk("9", 95), "family": "window.fixed", "host": g, "offset": 800}))
        ok(s.run("family.set_type", {"id": mk("9", 95), "type_values": {"width": 600}}))
        for name, args in (("wall.type.set", {"ids": [g], "type": T.WT2}), ("wall.type.set", {"ids": [g], "type": T.WT1}), ("element.delete", {"id": g}),
                           ("history.undo", {}), ("element.delete", {"id": g}), ("history.undo", {})):
            ok(s.run(name, args))
            s.eng.flush_ifc()
            assert orphans(s.eng) == base, f"{name}: {dict(orphans(s.eng) - base)}"
        same(s, "끝", base)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_패밀리_타입_값을_바꾸거나_타입을_지워도_옛_표현_지도의_하위_엔티티가_고아로_남지_않는다(tmp_path, exported, mode):
    """타입 표현 지도를 다시 만들 때(타입 값 변경·타입 삭제) 옛 지도의 몸체·평면 표현 항목과 지도 원점 배치(IfcAxis2Placement3D)가 라이브에만 남았다."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        t0 = s.eng.st.el[WIN]["params"]["type"]
        ok(s.run("family.type.set", {"type": t0, "values": {"width": 1300.0}}))
        s.eng.flush_ifc()
        assert orphans(s.eng) == base
        ok(s.run("family.type.duplicate", {"type": t0, "name": "복제창", "values": {"width": 1500.0}}))
        new_t = next(t for t, v in s.eng.st.el.items() if v["kind"] == "ftype" and v["params"].get("name") == "복제창")
        ok(s.run("family.type.delete", {"type": t0, "replace_with": new_t}))
        s.eng.flush_ifc()
        assert orphans(s.eng) == base, dict(orphans(s.eng) - base)
        same(s, "타입 교체 뒤 옛 타입 삭제", base)
        ok(s.run("history.undo", {}))
        same(s, "되돌림", base)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_곡선_벽의_축을_바꾸고_지워도_축_곡선과_축_문맥이_고아로_남지_않는다(tmp_path, exported, mode):
    """곡선 벽의 축 표현(IfcTrimmedCurve)을 바꿀 때마다 옛 축 곡선이 라이브에만 남았고, 마지막 곡선 벽을 지워도 'Axis' 하위 문맥이 남았다."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        ctxs = len(s.eng.ifc.f.by_type("IfcGeometricRepresentationSubContext"))
        ok(s.run("wall.arc", {"id": ARC, "level": F.LV1, "points": [[0, 8000], [3000, 9500], [6000, 8000]], "thickness": 200}))
        for pts in ([[0, 8000], [3000, 10000], [6000, 8000]], [[0, 8000], [3000, 9000], [6000, 8000]]):
            ok(s.run("wall.arc_set", {"id": ARC, "points": pts}))
            ok(s.run("wall.move", {"id": ARC, "dx": 100, "dy": 0}))
            s.eng.flush_ifc()
            assert orphans(s.eng) == base, dict(orphans(s.eng) - base)
        same(s, "곡선 벽 편집 뒤", base)
        ok(s.run("element.delete", {"id": ARC}))
        s.eng.flush_ifc()
        assert orphans(s.eng) == base
        assert len(s.eng.ifc.f.by_type("IfcGeometricRepresentationSubContext")) == ctxs   # 마지막 곡선 벽을 지우면 투영이 만든 축 문맥도 없어진다
        same(s, "곡선 벽 삭제 뒤", base)
        ok(s.run("history.undo", {}))
        same(s, "되돌림", base)
        ok(s.run("history.redo", {}))
        same(s, "다시 하기", base)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_분할로_문이_다른_벽으로_옮겨진_뒤_되돌려도_고아_배치가_남지_않는다(tmp_path, exported, mode):
    """분할로 새 벽에 옮겨진 문의 배치가 옛 호스트 벽의 배치를 가리키다가, 분할을 되돌려 새 벽을 지우면 remove_product 가 다른 배치가 가리키는 배치를 남기고
    문이 호스트를 옮겨 탄 뒤 그 배치가 고아가 됐다(IfcLocalPlacement)."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        ok(s.run("wall.split", {"id": F.W2, "at": 1900}))
        s.eng.flush_ifc()
        assert orphans(s.eng) == base
        for name in ("history.undo", "history.redo", "history.undo"):
            ok(s.run(name, {}))
            s.eng.flush_ifc()
            assert orphans(s.eng) == base, f"{name}: {dict(orphans(s.eng) - base)}"
        same(s, "분할 되돌림", base)
    finally:
        s.close()


@pytest.mark.parametrize("mode", MODES)
def test_1_재현_스윕을_지우거나_스윕이_달린_벽을_지워도_쓰이지_않는_재료가_남지_않는다(tmp_path, exported, mode):
    """스윕 덮개에 재료를 줬다가 스윕을 지우면 재료 지정 관계는 덮개와 함께 사라지는데 재료(IfcMaterial)가 라이브에만 남아 의미 해시까지 새로 연 엔진과 달랐다."""
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        ok(s.run("wall.sweep.set", {"id": SWEEP, "ext": [0, 100], "material": "원목"}))
        same(s, "스윕 재료", base)
        ok(s.run("wall.sweep.delete", {"id": SWEEP}))
        same(s, "스윕 삭제", base)
        ok(s.run("history.undo", {}))
        same(s, "되돌림", base)
        ok(s.run("element.delete", {"id": F.W3}))   # 스윕이 달린 호스트 벽을 지운다
        same(s, "호스트 벽 삭제", base)
        ok(s.run("history.undo", {}))
        same(s, "호스트 벽 되돌림", base)
        assert "원목" in {m.Name for m in s.eng.ifc.f.by_type("IfcMaterial")}
    finally:
        s.close()


def test_1_재현_가져온_프로젝트의_호스트_벽을_분할한_뒤_지우고_다시_열어도_터지지_않는다(tmp_path, exported):
    """다시 열 때(prune) 지워진 호스트 벽의 개구부가 remove_product 로 함께 지워지는데 문·창이 쥔 개구부 장부(openings)에서 빠지지 않아, 분할로 다른 벽에 옮겨진
    문을 투영하다 이미 없는 개구부를 또 지우려 `RuntimeError: Instance #n not found` 로 터졌다(새로 연 엔진이 열리지 않는다)."""
    s = imported_session(tmp_path, exported)
    try:
        s.eng.flush_ifc()
        ok(s.run("wall.split", {"id": F.W2, "at": 1900}))
        s.eng.flush_ifc()
        ok(s.run("element.delete", {"id": F.W2}))
        same(s, "분할 뒤 호스트 벽 삭제")   # 새로 연 엔진이 정상으로 열린다
        ok(s.run("history.undo", {}))
        same(s, "되돌림")
        ok(s.run("history.redo", {}))
        same(s, "다시 하기")
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 같은 부류 훑기: 요소 종류별 표현 교체·삭제
def ty(s, inst):
    return s.eng.st.el[inst]["params"]["type"]


L3 = [{"material": "M0", "thickness": 100}, {"material": "M1", "thickness": 150}]
SCEN = {   # 이름: (단계 목록(명령, 인자) 또는 s -> (명령, 인자), 끝에 지우고 되돌릴 요소(없으면 None))
    "벽 W3(창·스윕 호스트) 두께·층·유형": ([("wall.set", {"id": F.W3, "thickness": 350}), ("wall.set", {"id": F.W3, "thickness": 250}), ("wall.layers", {"id": F.W3, "layers": L3}),
                                      ("wall.type.set", {"ids": [F.W3], "type": T.WT1}), ("wall.type.set", {"ids": [F.W3], "type": T.WT2}), ("wall.set", {"id": F.W3, "height": 2800})], F.W3),
    "벽 W2(문 호스트) 이동·분할": ([("wall.move", {"id": F.W2, "dx": 500, "dy": 0}), ("wall.split", {"id": F.W2, "at": 1900}), ("wall.set", {"id": F.W2, "thickness": 300})], F.W2),
    "벽 격자 조인 벽(층 구성) 유형 교체": ([("wall.layers", {"id": T.GRID[8], "layers": [{"material": "M0", "thickness": 300}]}), ("wall.type.set", {"ids": [T.GRID[8]], "type": T.WT2}),
                                      ("wall.type.set", {"ids": [T.GRID[8]], "type": T.WT1}), ("join.clear", {"a": T.GRID[8], "b": T.GRID[9]})], T.GRID[8]),
    "벽 유형 값 변경(그 유형의 모든 벽)": ([("wall.type.set", {"ids": [F.W3, T.GRID[0]], "type": T.WT1}), ("walltype.set", {"id": T.WT2, "thickness": 150}),
                                     ("walltype.set", {"id": T.WT1, "layers": [{"material": "철근콘크리트", "thickness": 250}, {"material": "석고보드", "thickness": 12}]})], F.W3),
    "곡선 벽 편집": ([("wall.arc", {"id": ARC, "level": F.LV1, "points": [[0, 8000], [3000, 9500], [6000, 8000]], "thickness": 200}),
                  ("wall.arc_set", {"id": ARC, "points": [[0, 8000], [3000, 10000], [6000, 8000]]}), ("wall.move", {"id": ARC, "dx": 100, "dy": 0}), ("wall.set", {"id": ARC, "thickness": 300}),
                  ("wall.layers", {"id": ARC, "layers": L3}), ("wall.arc_set", {"id": ARC, "points": [[0, 8000], [3000, 9000], [6000, 8000]]})], ARC),
    "스택 벽": ([("stackwall.set", {"id": STK, "segments": [{"type": T.WT1, "height": 1200, "offset": 0}, {"type": T.WT2}]}), ("stackwall.set", {"id": STK, "height": 3200})], STK),
    "벽 스윕·리빌": ([("wall.sweep.set", {"id": SWEEP, "ext": [0, 100], "material": "원목"}),
                  ("wall.reveal.create", {"id": REV, "host": F.W3, "face": "exterior", "depth": 15, "height": 25, "z": 1000}), ("wall.reveal.delete", {"id": REV}),
                  ("wall.sweep.delete", {"id": SWEEP})], None),
    "벽 상단 붙이기(지붕)": ([("wall.attach_top", {"id": F.W2, "targets": [F.RF1]}), ("roof.set", {"id": F.RF1, "pitch": 30}), ("wall.detach_top", {"id": F.W2})], F.W2),
    "문 편집": ([("door.set", {"id": F.D1, "offset": 1800, "width": 1000}), ("door.set", {"id": F.D1, "name": "d9"})], F.D1),
    "창 개별 형상·옮기기·호스트 두께": ([("family.set_type", {"id": WIN, "type_values": {"width": 600}}), ("wall.set", {"id": F.W3, "thickness": 350}), ("family.set", {"id": WIN, "offset": 2200}),
                               ("family.set_type", {"id": WIN, "type_values": {"width": 900}}), ("wall.set", {"id": F.W3, "thickness": 200})], WIN),
    "창 개별 형상 뒤 층 구성 호스트 벽 유형 교체": ([("wall.layers", {"id": F.W3, "layers": [{"material": "M0", "thickness": 300}]}), ("family.set_type", {"id": WIN, "type_values": {"width": 600}}),
                                         ("wall.type.set", {"ids": [F.W3], "type": T.WT2}), ("wall.type.set", {"ids": [F.W3], "type": T.WT1})], F.W3),
    "문 패밀리 인스턴스 값": ([("family.set_type", {"id": DOOR, "type_values": {"width": 1200}}), ("family.set", {"id": DOOR, "offset": 1900})], DOOR),
    "기둥 패밀리 인스턴스": ([("family.set_type", {"id": COL, "type_values": {"section": "rect", "width": 600, "depth": 400}}),
                       ("family.set_type", {"id": COL, "type_values": {"section": "round", "width": 500, "depth": 500}})], COL),
    "패밀리 타입 값·복제·이름": ([lambda s: ("family.type.set", {"type": ty(s, WIN), "values": {"width": 1300.0}}), lambda s: ("family.type.duplicate", {"type": ty(s, WIN), "name": "복제창", "values": {"width": 1500.0}}),
                           lambda s: ("family.type.rename", {"type": ty(s, WIN), "name": "개정창"})], WIN),
    "커튼월": ([("curtain.set", {"id": CURT, "v_grid": {"rule": "spacing", "value": 1000}}), ("curtain.grid", {"id": CURT, "dir": "u", "op": "add", "at": 750}),
              ("curtain.type.set", {"id": CURT, "name": "중간대", "width": 60, "depth": 200}), ("curtain.set", {"id": CURT, "height": 2800})], CURT),
    "슬래브": ([("slab.set", {"id": F.S1, "thickness": 250}), ("slab.slope.set", {"id": F.S1, "tail": [500, 2000], "head": [5500, 2000], "slope_pct": 5}), ("slab.slope.clear", {"id": F.S1}),
              ("slab.layers", {"id": F.S1, "layers": [{"material": "마감 모르타르", "thickness": 50}, {"material": "철근콘크리트", "thickness": 150}]})], F.S1),
    "지붕": ([("roof.set", {"id": F.RF1, "pitch": 25}), ("roof.set", {"id": F.RF1, "form": "flat", "thickness": 300}), ("roof.layers", {"id": F.RF1, "layers": L3}),
            ("roof.set", {"id": F.RF1, "form": "gable", "pitch": 20, "ridge": "long"})], F.RF1),
    "계단 직선 편집·방사로 바꾸기": ([("stair.set", {"id": F.ST1, "width": 1400}), ("stair.set", {"id": F.ST1, "risers": 17}),
                            ("stair.set", {"id": F.ST1, "spiral": {"center": [3000, 1600], "radius_in": 200, "radius_out": 1300, "start": 90, "direction": "cw", "step_angle": 20}})], F.ST1),
    "계단 방사·스케치": ([("stair.spiral", {"id": SPIR, "level": F.LV1, "center": [8000, 6000], "radius_in": 300, "radius_out": 1500, "start": 0, "direction": "ccw", "sweep": 360, "height": 3000, "risers": 18}),
                     ("stair.sketch", {"id": SKET, "level": F.LV1, "path": [[1000, 12000], [4000, 12000], [4000, 15000]], "corners": [3], "width": 1200, "height": 3000, "risers": 18}),
                     ("stair.set", {"id": SPIR, "risers": 17})], SKET),
    "난간": ([("railing.set", {"id": F.RL1, "height": 1200}), ("railing.set", {"id": F.RL1, "path": [[0, -500], [4000, -500], [4000, 500]]})], F.RL1),
    "보": ([("beam.set", {"id": BEAM, "offset": -150}), ("beam.set", {"id": BEAM, "end": [7000, 4000], "cutback": False}), ("beam.move", {"id": BEAM, "dx": 0, "dy": 600}),
           ("beam.type.set", {"ids": [BEAM], "type": T.BT1})], BEAM),
    "보 시스템·트러스": ([("beamsys.create", {"id": BSYS, "level": F.LV2, "type": T.BT1, "boundary": BL, "angle": 0, "spacing": 1000, "align": "center"}), ("beamsys.set", {"id": BSYS, "spacing": 1500}),
                    ("truss.create", {"id": TRUSS, "level": F.LV2, "type": T.BT1, "start": [0, 0, 0], "end": [12000, 0, 0], "height": 2000, "pattern": "pratt", "panels": 4}),
                    ("truss.set", {"id": TRUSS, "panels": 6})], BSYS),
    "기초": ([("foundation.set", {"id": FND, "ecc": [100, 0]}), ("foundation.move", {"id": FND, "dx": 300, "dy": 0}), ("foundation.set", {"id": FND, "top_offset": -50})], FND),
    "실·실 분리선": ([("space.set", {"id": F.SP1, "category": "복도"}), ("space.set", {"id": F.SP1, "boundary": [[100, 100], [5900, 100], [5900, 3000], [100, 3000]]}),
                 ("spacesep.create", {"id": SSEP, "level": F.LV1, "pts": [[3000, 0], [3000, 4000]]}), ("spacesep.set", {"id": SSEP, "pts": [[2500, 0], [2500, 4000]]})], F.SP1),
    "솔리드": ([("solid.set", {"id": F.SO1, "z1": 2000}), ("solid.move", {"id": F.SO1, "dx": 300, "dy": 0}),
              ("solid.boolean", {"id": F.SO1, "op": "difference", "shape": {"form": "member", "start": [300, -1200, 500], "end": [300, 200, 500], "section": {"shape": "circle", "width": 100, "depth": 100}, "anchor": "center"}})], F.SO1),
    "승강기": ([("elevator.create", {"id": ELEV, "level": F.LV1, "shaft": [4000, 500, 5800, 2300], "rise": 6000}), ("elevator.set", {"id": ELEV, "cab": [1400, 1600, 2300]}),
             ("elevator.set", {"id": ELEV, "rotation": 30})], ELEV),
    "대지": ([("site.create", {"id": SITE, "boundary": [[-6000, -6000], [18000, -6000], [18000, 14000], [-6000, 14000]], "name": "대지", "north_angle": 0}),
            ("site.set", {"id": SITE, "boundary": [[-6000, -6000], [20000, -6000], [20000, 14000], [-6000, 14000]]})], SITE),
    "독립 개구": ([("opening.set", {"id": OPN, "offset": 2600, "width": 900}), ("opening.set", {"id": OPN, "offset": 1000})], OPN),
}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", list(SCEN))
def test_2_표현을_바꾸거나_지우는_명령을_요소_종류별로_돌려도_라이브가_새로_연_엔진과_엔티티까지_같고_고아가_없다(tmp_path, exported, mode, name):
    """단계마다 flush 한 뒤 라이브 = 새로 연 엔진(의미 해시 + 엔티티 다중집합), 고아 없음. 끝에 주 대상을 지우고 되돌리고 다시 하고 되돌린다."""
    steps, subject = SCEN[name]
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
        accepted = 0
        for k, st in enumerate(steps):
            nm, args = st(s) if callable(st) else st
            r = s.run(nm, args)
            if not r["ok"]:
                continue   # 거절은 두 쪽 모두 같은 입력에 같다(모델이 그 명령을 받지 않는다)
            accepted += 1
            s.eng.flush_ifc()
            assert orphans(s.eng) == base, f"{name}/{nm}#{k}: {dict(orphans(s.eng) - base)}"   # 고아는 단계마다 본다(싸다)
            if k % 2 == 1 or k == len(steps) - 1:   # 새로 연 엔진과의 견줌은 느려 한 단계 걸러 본다
                same(s, f"{name}/{nm}#{k}", base)
        assert accepted >= max(1, len(steps) - 1), (name, accepted)
        if subject is not None and subject in s.eng.st.el:
            ok(s.run("element.delete", {"id": subject}))
            same(s, f"{name} 삭제", base)
            ok(s.run("history.undo", {}))
            same(s, f"{name} 삭제 되돌림", base)
            ok(s.run("history.redo", {}))
            ok(s.run("history.undo", {}))
            same(s, f"{name} 다시 하고 되돌림", base)
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 무작위 편집 열
@pytest.mark.parametrize("mode,seed", [("new", 5), ("new", 6), ("new", 11), ("new", 38), ("new", 40), ("imported", 6), ("imported", 11), ("imported", 28), ("imported", 20261221)])
def test_3_무작위_편집_열에서도_고아_엔티티가_늘지_않고_라이브가_새로_연_엔진과_엔티티까지_같다(tmp_path, exported, mode, seed):
    """#170~#172 의 열(gen_ops: 여러 종류의 생성·편집·삭제·타입·창 값·조인·분할·되돌리기·다시 하기) + 삭제·되돌리기 쌍 8개. 몇 편집마다 flush 해 고아 엔티티가
    처음 그대로인지 보고, 몇 번은 파일을 새로 연 엔진과 의미 해시·엔티티 다중집합까지 견준다(main 에서는 이 시드들이 고아로 갈라지거나 새로 연 엔진이 열리지 않는다)."""
    rng = random.Random(seed)
    s = open_session(tmp_path, exported, mode)
    try:
        s.eng.flush_ifc()
        base = orphans(s.eng)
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
            assert orphans(s.eng) == base, f"seed {seed} op {i}: {dict(orphans(s.eng) - base)}"
            if nb % 7 == 0:
                same(s, f"seed {seed} op {i}", base)
        assert accepted >= 30, accepted
        same(s, f"seed {seed} 끝", base, express=True)
    finally:
        s.close()



# ---------------------------------------------------------------- 4. 내보낸 IFC
def test_4_고아를_정리한_뒤_내보낸_IFC4_IFC2x3_는_스키마_검증을_통과하고_고아_형상이_없고_왕복한다(tmp_path, exported):
    s = authored(tmp_path)
    try:
        for name, args in (("family.set_type", {"id": WIN, "type_values": {"width": 600}}), ("wall.set", {"id": F.W3, "thickness": 350}),
                           ("wall.arc", {"id": ARC, "level": F.LV1, "points": [[0, 8000], [3000, 9500], [6000, 8000]], "thickness": 200}),
                           ("wall.arc_set", {"id": ARC, "points": [[0, 8000], [3000, 10000], [6000, 8000]]}), ("element.delete", {"id": F.W3}), ("history.undo", {}),
                           ("element.delete", {"id": ARC})):
            ok(s.run(name, args))
        s.eng.flush_ifc()
        for schema, fn in (("IFC4", "m4.ifc"), ("IFC2X3", "m2.ifc")):
            args = {"path": fn} if schema == "IFC4" else {"path": fn, "schema": schema}
            r = s.run("ifc.export", args)
            if not r["ok"]:
                r = s.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"])
            assert r["ok"], r
            f = ifcopenshell.open(str(tmp_path / fn))
            lone = [e for e in f if not e.is_a("IfcRoot") and not e.is_a("IfcOwnerHistory") and not e.is_a("IfcMaterialDefinitionRepresentation")
                    and not e.is_a("IfcMapConversion") and not f.get_inverse(e)]
            assert lone == [], (schema, [e.is_a() for e in lone][:5])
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
