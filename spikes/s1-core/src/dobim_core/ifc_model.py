# SPDX-License-Identifier: MPL-2.0
"""IFC 쪽 상태와 투영 (ADR-0005).

정본 분담:
- IFC 가 정본인 것: 속성셋, 재료. 이 모듈이 ifcopenshell.api 로만 고친다.
- 파생물: 저작 요소의 형상·배치. spec(순수 값)에서만 만들고 직접 편집 경로는 없다.
- 요소의 신원(GlobalId + 클래스)은 요소 생성 즉시 만들고, 형상·관계 투영은 flush 에서 늦게 한다.

이 모듈만 ifcopenshell.file 을 수정한다. 커맨드는 엔진의 효과(effect)를 통해서만 여기에 닿는다.
"""
from __future__ import annotations

import base64
import binascii
import functools
import gc
import hashlib
import importlib
import json
import math
import operator
import os
import re
import tempfile
import uuid
from typing import Any

import ifcopenshell
import ifcopenshell.api.aggregate as api_aggregate
import ifcopenshell.api.context as api_context
import ifcopenshell.api.feature as api_feature
import ifcopenshell.api.material as api_material
import ifcopenshell.api.project as api_project
import ifcopenshell.api.pset as api_pset
import ifcopenshell.api.root as api_root
import ifcopenshell.api.spatial as api_spatial
import ifcopenshell.api.style as api_style
import ifcopenshell.api.unit as api_unit
import ifcopenshell.guid
import ifcopenshell.ifcopenshell_wrapper as W
import ifcopenshell.util.element as ue
import ifcopenshell.util.pset
import ifcopenshell.util.unit as uunit
import ifcopenshell.validate

from dobim_core import appearance as AP
from dobim_core import arcgeom as AG
from dobim_core import spacesep as SS
from dobim_core import wallcut as WC
from dobim_core.errors import DobimError
from dobim_core.ifc_refs import RefClass
from dobim_core.kinds import FIXED_IFC_CLASS, SLAB_OPENINGS_MAX, STAIR_LANDINGS_MAX, parapet_ring, roof_geom, stair_layout
from dobim_core import roofeaves as RE
from dobim_core.solids import OPENINGS_MAX
from dobim_core.roofpoly import FACES_MAX as _POLY_FACES_MAX   # 다각형 외곽 지붕(W1 1-F 4차)의 경사면 수 상한(직사각형은 4)
from dobim_core.roofskel import FACES_MAX as _SKEL_FACES_MAX   # 외곽선 지붕(W2 여덟 번째 PR)의 경사면 수 상한
ROOF_FACES_MAX = max(_POLY_FACES_MAX, _SKEL_FACES_MAX)
from dobim_core.hostvoid import VOID_MARGIN   # 지붕·천장 개구 솔리드 여유(W2 열네 번째 PR)
from dobim_core.kinds import _plane_of as plane_of
from dobim_core.family import ifcproj as fp
from dobim_core.viewdefs import DEFS_PSET


def _poly_roof_type(slopes) -> str:
    """다각형 외곽 지붕(W1 1-F 4차)의 IfcRoof PredefinedType: 경사 변 하나 = 외쪽, 모두 경사 = 모임, 박공 변이 섞이면 모임 박공."""
    n = sum(1 for v in slopes if v > 0)
    return "SHED_ROOF" if n == 1 else ("HIP_ROOF" if n == len(slopes) else "HIPPED_GABLE_ROOF")


def _rels_of(e, inv, attr: str, rel_cls: str, rel_attr: str) -> list:
    """e 가 rel_attr(관계의 대상 목록)에 들어 있는 rel_cls 관계들. IFC 의 역속성(attr)을 쓰면 엔진이 인덱스로 찾는다.
    `e in r.RelatedObjects` 는 관계의 대상 목록 전체를 훑어서, 같은 관계에 요소가 N개 달리면(한 층에 포함된 요소 전부) 요소마다 O(N) 이라
    가져오기가 이차 시간이 된다. 역속성이 없는 클래스(공간 요소 등)만 예전 방식으로 거른다."""
    try:
        rels = getattr(e, attr)
    except AttributeError:
        return [r for r in inv if r.is_a(rel_cls) and e in getattr(r, rel_attr)]
    return [r for r in (rels or ()) if r.is_a(rel_cls)]


_EditPset = importlib.import_module("ifcopenshell.api.pset.edit_pset").Usecase   # 값 형 변환을 edit_pset 과 같은 함수로 판정한다(check_prop_edit)


def _value_word(value) -> str:
    return "참거짓 값" if isinstance(value, bool) else "수 값" if isinstance(value, (int, float)) else "빈 글" if value == "" else "글 값"


def check_value(value) -> None:
    """IFC 에 안전하게 저장할 수 없는 속성 값을 쓰기 전에 거른다(NaN, inf, int64 초과, NUL, 홑서로게이트)."""
    bad = None
    if isinstance(value, float) and not math.isfinite(value):
        bad = "NaN/inf 는 저장할 수 없다"
    elif isinstance(value, int) and not isinstance(value, bool) and not -2**63 <= value < 2**63:
        bad = "정수는 int64 범위여야 한다"
    elif isinstance(value, str) and ("\x00" in value or (not value.isascii() and any(0xD800 <= ord(c) <= 0xDFFF for c in value))):   # 홑서로게이트는 ASCII 가 아니다: 글자마다 훑지 않아도 된다(요소마다 의도 JSON 을 검사한다)
        bad = "문자열에 NUL 이나 홑서로게이트를 넣을 수 없다"
    if bad:
        raise DobimError("CONSTRAINT", bad, path="/value")


# 표준 base64 -> IFC GUID 문자표(ifcopenshell.guid 와 같은 표)
_GUID_TABLE = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
                            "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$")


class PsetWriter:
    """프로젝트를 열 때 속성셋을 요소마다 새로 만드는 일괄 쓰기기(W2 예순한 번째 PR, 위상 후속).

    `IfcModel.set_prop` 은 속성 하나마다 `add_pset`·`edit_pset` API 를 거친다(소유자 기록 조회·스키마 이름 해석·속성 형식 추정이 매번 돈다). 위상을 쓴 5만 요소
    모델은 속성 효과가 3만여 개라 열기 시간이 16초 늘었다. 이 클래스는 같은 엔티티(속성셋 -> 관계 -> 값 -> 속성 순)를 같은 순서·같은 속성으로 직접 만들어
    STEP 번호와 내용이 API 경로와 같다(시험이 고정). 같은 결과를 보장할 수 없는 경우는 `add` 가 False 를 돌려주고 아무것도 바꾸지 않아 호출 쪽이 예전 경로로 간다:
    IFC4 가 아니거나, 소유자 기록이 만들어지는 파일(사람·조직과 응용이 모두 있다), 되돌리기 기록 중, 템플릿이 있는 속성셋(속성 형식이 템플릿을 따른다), 형식을 모르는
    값(글·실수·불·정수만), 이미 같은 이름의 속성이 걸려 있거나 물건·문맥이 아닌 요소(타입 객체).

    열기 시간(W2 여든 번째 PR, baseline.md 139절): 호출당 비용의 대부분은 ifcopenshell 이 GlobalId 를 처음 채울 때 드는 시간(속성셋·관계 각각 약 12µs, 파일 안에서는 약 25µs)이라
    줄일 수 없고, 나머지 중 `ifcopenshell.guid.new()` 두 번(약 10µs)은 난수 GlobalId 를 블록으로 만들어, 요소마다 `IsDefinedBy` 를 훑는 일(약 12µs)은 처음부터 속성 관계가
    없던 비외래 파일에서 만든 (요소, 이름)을 기억하는 것으로 바꿨다(결과 같음)."""

    _TYPES = {str: "IfcLabel", float: "IfcReal", bool: "IfcBoolean", int: "IfcInteger"}   # edit_pset 의 get_primary_measure_type 과 같은 규칙(템플릿 없음)
    # IFC4 의 속성 번호: IfcPropertySet(GlobalId 0, Name 2, HasProperties 4), IfcRelDefinesByProperties(GlobalId 0, RelatedObjects 4, RelatingPropertyDefinition 5),
    # IfcPropertySingleValue(Name 0, NominalValue 2). 비어 있는 속성(소유자 기록·설명 등)은 설정하지 않아도 STEP 의 `$` 로 같다. 시험이 API 경로와 글자까지 같음을 확인한다.

    _GUID_BLOCK = 2048   # 한 번에 만들어 두는 GlobalId 수

    def __init__(self, model: "IfcModel", scan: bool | None = None):
        f = model.f
        self.f = f
        self.ents = model.ents
        self.templates: dict[str, bool] = {}   # 속성셋 이름 -> 템플릿 없음(True)
        self.classes: dict[str, bool] = {}   # IFC 클래스 이름 -> 속성셋을 걸 수 있는 물건·문맥인가
        self.ok = (f.schema_identifier == "IFC4" and f.transaction is None and not f.by_type("IfcPersonAndOrganization")
                   and not f.by_type("IfcApplication") and hasattr(ifcopenshell.entity_instance, "set_attribute_value_py"))
        # 같은 이름의 속성셋이 이미 걸려 있는지 요소마다 IsDefinedBy 를 훑어 확인해야 하는 파일인가. 외래 기반(가져온 파일의 속성셋이 이미 있다)이거나
        # 속성 관계가 하나라도 있으면 훑는다(예전과 같다). 처음부터 속성 관계가 없는 파일이면 이 쓰기기가 만든 속성셋뿐이라 만든 (요소, 이름) 만 기억해
        # 같은 결과를 낸다(요소마다 훑는 비용 약 12µs x 3만 번을 던다). `model.base_mode` 가 없으면(시험의 가짜 모델) 훑는다.
        # scan 을 직접 주면(IfcModel.project 의 의도 속성셋: 속성 관계가 하나도 없는 요소에만 쓴다) 판정을 건너뛴다: 판정의 by_type 은 속성 관계 전부의 래퍼를 만드는 O(N) 이라
        # 편집 하나 뒤 flush 마다 부르면 5만 요소 모델에서 약 25ms 다
        self.scan = scan if scan is not None else ((not self.ok) or bool(getattr(model, "base_mode", True)) or bool(f.by_type("IfcRelDefinesByProperties")))
        self.made: set[tuple[str, str]] = set()   # 이 쓰기기가 속성셋을 만든 (요소 id, 속성셋 이름)
        self._pool: list[str] = []   # 미리 만들어 둔 GlobalId(뒤에서부터 쓴다)

    def _guid_block(self) -> list[str]:
        """난수 GlobalId 를 한꺼번에 만든다. `ifcopenshell.guid.new()` 와 같은 형식(128 비트 난수의 22자 IFC GUID)이고 한 개에 약 5µs 이던 것이
        한 번의 base64 변환으로 약 0.5µs 다(시험이 `ifcopenshell.guid.compress` 와 같은 글자임을 확인한다). 이 GlobalId 는 난수라 내보낼 때 결정값으로 바뀐다."""
        n = self._GUID_BLOCK
        raw = os.urandom(16 * n)
        buf = b"".join([b"\x00\x00" + raw[i:i + 16] for i in range(0, 16 * n, 16)])   # compress 는 앞에 영 바이트 둘(헥스 "0000")을 붙여 18바이트를 만든다
        s = base64.b64encode(buf).decode("ascii").translate(_GUID_TABLE)
        return [s[i + 2:i + 24] for i in range(0, 24 * n, 24)]   # 24자 중 앞 둘은 영 바이트의 몫이라 버린다

    def _plain(self, pset: str) -> bool:
        got = self.templates.get(pset)
        if got is None:
            import ifcopenshell.util.pset as upset
            got = self.templates[pset] = upset.get_template(self.f.schema_identifier).get_by_name(pset) is None
        return got

    def add(self, eid: str, pset: str, items: list) -> bool:
        """요소 eid 에 속성셋 pset 을 items([(속성, 값), ...], 속성 이름순)로 만든다. 만들었으면 True, 못 하면 False(아무것도 바꾸지 않았다)."""
        if not self.ok:
            return False
        kinds = []
        for _, v in items:
            t = self._TYPES.get(type(v))
            if t is None:
                return False
            check_value(v)
            kinds.append(t)
        e = self.ents[eid]
        cls = e.is_a()
        ok = self.classes.get(cls)
        if ok is None:   # 클래스마다 한 번만 묻는다(is_a(이름) 은 스키마 조회라 요소마다 부르면 느리다)
            ok = self.classes[cls] = e.is_a("IfcObject") or e.is_a("IfcContext")
        if not ok or not self._plain(pset):   # 타입 객체(HasPropertySets)는 예전 경로
            return False
        if self.scan:
            for r in e.IsDefinedBy or ():
                d = getattr(r, "RelatingPropertyDefinition", None)
                if d is not None and getattr(d, "Name", None) == pset:
                    return False
        else:   # 처음부터 속성 관계가 없던 파일: 같은 이름의 속성셋은 이 쓰기기가 이미 만든 것뿐이다
            key = (eid, pset)
            if key in self.made:
                return False
            self.made.add(key)
        pool = self._pool
        if len(pool) < 2:
            pool.extend(self._guid_block())
        cr = self.f.create
        ps = cr("IfcPropertySet")
        ps.set_attribute_value_py(0, pool.pop())
        ps.set_attribute_value_py(2, pset)
        rel = cr("IfcRelDefinesByProperties")
        rel.set_attribute_value_py(0, pool.pop())
        rel.set_attribute_value_py(4, [e])
        rel.set_attribute_value_py(5, ps)
        props = []
        for (name, v), t in zip(items, kinds):
            val = cr(t)
            val.set_attribute_value_py(0, v)
            p = cr("IfcPropertySingleValue")
            p.set_attribute_value_py(0, name)
            p.set_attribute_value_py(2, val)
            props.append(p)
        ps.set_attribute_value_py(4, props)
        return True


_RAW_SET = hasattr(ifcopenshell.entity_instance, "set_attribute_value_py")   # 속성 값을 래퍼 없이 바로 쓰는 호출(IfcModel._mk·PsetWriter 가 쓴다)


class _OrdKey:
    """엔티티와 같은 해시를 내는 열쇠(파이썬 `__hash__`, 대체용). ifcopenshell 의 assign_container·assign_object 가 관계의 대상 목록을 `list(set(기존) | {새 요소})` 로
    정하므로 목록 순서는 엔티티 해시가 정하는 집합 반복 순서다. 같은 해시의 열쇠로 같은 연산을 하면 같은 순서가 나온다(해시와 삽입 순서만 반복 순서를 정한다).
    엔티티를 직접 쓰면 해시 한 번이 SWIG 호출이라 약 0.6µs 다. 같은 엔티티엔 열쇠를 하나만 만든다(같음은 객체 동일성)."""
    __slots__ = ("h",)

    def __init__(self, h: int):
        self.h = h

    def __hash__(self):
        return self.h


_M64 = (1 << 64) - 1
_IMAG = 1000003   # CPython complex 의 해시 = hash(실수부) + 1000003 * hash(허수부) (mod 2^64)


def _ord_key(e, emap: dict):
    """엔티티 e 의 열쇠를 만들어 emap(열쇠 -> 엔티티)에 올린다. 열쇠는 해시가 e 의 해시와 같은 `complex` 다: 실수부 r = H mod 1000003, 허수부 y = (H - r) / 1000003 이면
    정수 값인 두 실수의 해시가 그 값 자체라 r + 1000003 * y = H (mod 2^64) 가 된다. C 로 해시되어 파이썬 `__hash__` 열쇠보다 빠르다(약 1.4배).
    해시가 같지 않거나(다른 파이썬·구현) 이미 같은 열쇠가 있으면(다른 엔티티가 같은 해시) `_OrdKey` 로 대신한다: 어느 쪽이든 해시 값은 e 의 것이다."""
    h = hash(e)
    hu = h & _M64
    r = hu % _IMAG
    k = complex(float(r), float((hu - r) // _IMAG))
    if hash(k) != h:
        k = _OrdKey(h)
    else:
        have = emap.get(k)
        if have is not None:
            if have.id() == e.id():
                return k   # 같은 엔티티가 목록에 두 번 있다(깨진 파일): 집합이 하나로 합치듯 같은 열쇠를 쓴다
            k = _OrdKey(h)
    emap[k] = e
    return k


def _seq_union(base: list, adds: list) -> list:
    """base(관계의 현재 대상 목록을 담은 열쇠들, 목록 순서)에 adds 를 하나씩 `list(set(L) | {p})` 로 더한 결과. ifcopenshell 이 요소를 하나씩 담을 때 하는 일과 같다.
    하나씩 더하면 매번 집합으로 다시 만들어지므로 결과 순서가 이력에 달려 있다(한 번에 만든 집합의 순서와 다르다): 같은 이력을 되풀이해야 같은 순서가 나온다."""
    cur = base
    for p in adds:
        cur = list(set(cur) | {p})
    return cur


class _RelBulk:
    """한 관계(담기: IfcRelContainedInSpatialStructure.RelatedElements, 집합: IfcRelAggregates.RelatedObjects)에 모아 둔 새 요소들(`pend`)과 모으기 시작할 때의 목록(`base`).
    열쇠(_ord_key)는 `emap` 으로 엔티티에 되돌린다."""
    __slots__ = ("rel", "attr", "base", "pend", "emap")

    def __init__(self, rel, attr: str):
        self.rel, self.attr, self.pend = rel, attr, []
        self.emap: dict = {}
        self.base = None   # 모으기 전 목록의 열쇠: 둘째 요소가 올 때 만든다. 편집 하나 뒤 flush 처럼 새 요소가 하나뿐이면 목록 전체를 읽는 O(N) 을 치르지 않는다

    def add(self, e) -> None:
        if self.base is None:   # 첫 모으기 직전까지 이 관계의 목록은 아무도 고치지 않았다(고치는 길은 먼저 장부에서 뺀다): 지금 읽어도 모으기 시작할 때의 목록이다
            self.base = [_ord_key(x, self.emap) for x in getattr(self.rel, self.attr)]
        self.pend.append(_ord_key(e, self.emap))

    def write(self) -> None:
        """모아 둔 요소를 하나씩 더한 것과 같은 순서로 관계의 대상 목록을 한 번에 쓴다."""
        emap = self.emap
        setattr(self.rel, self.attr, [emap[k] for k in _seq_union(self.base, self.pend)])
        self.pend = []


_SET_TEXT = re.compile(r"\{('[^'{}]*'(?:, '[^'{}]*')+)\}")   # 문장 속 글 집합({'a', 'b'}): typeof 규칙 위반 문구


def _steady(message: str) -> str:
    """검증기 문장에서 실행마다 달라지는 것을 없앤다: 객체의 메모리 주소, 글 집합을 적는 순서(프로세스마다 다른 해시 씨앗)."""
    message = re.sub(r" object at 0x[0-9A-Fa-f]+", "", message)
    return _SET_TEXT.sub(lambda m: "{" + ", ".join(sorted(m[1].split(", "))) + "}", message)

INTENT_PSET = "DoBIM_Intent"   # 투영이 소유하는 예약 속성셋. 정본(의도 저장소)에서 매번 다시 쓴다
_SKIP = object()   # 일괄 읽기(psets_bulk)에서 get_psets 가 건너뛰는 정의(수량 집합·예약 속성셋)의 표지
IFC_CLASS = FIXED_IFC_CLASS   # 코어가 직접 정하는 종류의 IFC 클래스(정본은 kinds.py). 패밀리·외래 요소는 행의 ifc_class 를 쓴다
_NS = uuid.UUID("5d0b1a50-0000-4a00-8000-0d0b1a5000b1")


def derived_guid(project_guid: str, label: str) -> str:
    """파생 엔티티의 결정적 GlobalId (ADR-0006 불변식: 시각·난수 금지)."""
    return ifcopenshell.guid.compress(uuid.uuid5(_NS, f"{project_guid}/{label}").hex)


# IfcRoot 의 둘째 자리(OwnerHistory)에 쓴 값: 첫 자리가 22자 문자열(GlobalId)인 줄에서 뽑는다
_HISTORY_SLOT = re.compile(rb"\('[0-9A-Za-z_$]{22}',\s*([^,)\s]*)")
_HISTORY_ATTRS = (("IfcPersonAndOrganization", None), ("IfcApplication", None), (None, ("READWRITE", "READONLY", "LOCKED", "READWRITELOCKED", "READONLYLOCKED", "NOTDEFINED")),
                  (None, ("NOCHANGE", "MODIFIED", "ADDED", "DELETED", "MODIFIEDADDED", "MODIFIEDDELETED", "NOTDEFINED")), (int, None),
                  ("IfcPersonAndOrganization", None), ("IfcApplication", None), (int, None))


def _odd_history_slot(f, data: bytes) -> bool:
    """어느 OwnerHistory 자리에 $ 나 IfcOwnerHistory 참조가 아닌 것이 적혀 있을 수 있는가(원본 글자만 훑는다: 온전한 파일에서는 값이 몇 가지뿐이다)."""
    for v in set(_HISTORY_SLOT.findall(data)):
        if v in (b"$", b"*"):
            continue
        if not v.startswith(b"#") or not v[1:].isdigit():
            return True
        try:
            if not f.by_id(int(v[1:])).is_a("IfcOwnerHistory"):
                return True
        except RuntimeError:   # 가리키는 개체가 없다: 라이브러리도 빈 값으로 읽는다
            pass
    return False


def _bad_history_attr(h, i: int) -> bool:
    kind, values = _HISTORY_ATTRS[i]
    try:
        v = h[i]
    except RuntimeError:
        return True
    if v is None:
        return False
    if values is not None:
        return v not in values
    if kind is int:
        return not isinstance(v, int)
    return not (isinstance(v, ifcopenshell.entity_instance) and v.is_a(kind))


def _clean_histories(f, data: bytes) -> None:
    """결함 파일의 OwnerHistory 를 읽어 들이는 자리에서 비운다(W2 백열다섯 번째 PR, baseline.md 174절). 라이브러리는 편집·지우기 때 그 자리에 든 것을
    이력으로 알고 고치거나 깊게 지워, 내부 오류·다른 개체 훼손·스택 넘침이 난다. 가져오기와 다시 열기가 같은 자리를 지나므로 두 쪽이 같다.
    자리에 다른 것이 든 IfcRoot 는 그 자리를, 이력 안의 종류가 틀린 속성은 그 속성만 비운다. 온전한 파일은 바뀌지 않는다."""
    for h in f.by_type("IfcOwnerHistory"):
        for i in range(min(len(h), len(_HISTORY_ATTRS))):
            if _bad_history_attr(h, i):
                h[i] = None
    if not _odd_history_slot(f, data):
        return
    for e in f.by_type("IfcRoot"):
        try:
            owner = e[1]
        except RuntimeError:
            owner = False
        if owner is not None and not (isinstance(owner, ifcopenshell.entity_instance) and owner.is_a("IfcOwnerHistory")):
            e[1] = None


# IfcRoot 의 첫 자리에 적힌 GlobalId
_ROOT_GUIDS = re.compile(rb"\(\s*'([0-9A-Za-z_$]{22})'\s*,")
# 대상의 종류를 확인하는 지정·연결 관계(W2 백열여섯 번째 PR, baseline.md 175절)
_CHECKED_RELS = ("IfcRelDefinesByProperties", "IfcRelAssociatesMaterial", "IfcRelDefinesByType", "IfcRelAssociatesClassification",
                 "IfcRelContainedInSpatialStructure", "IfcRelConnectsPathElements")


def _rel_elements(r) -> list:
    """관계의 자리에 걸린 객체(요소·타입·공간)의 GlobalId. 경고에 적는다."""
    got = []
    for i in range(4, len(r)):
        try:
            v = r[i]
        except (RuntimeError, TypeError, ValueError):
            continue
        for x in v if isinstance(v, tuple) else (v,):
            if isinstance(x, ifcopenshell.entity_instance) and x.id() and x.is_a("IfcObjectDefinition") and isinstance(x[0], str):
                got.append(x[0])
    return got


_BAD_GUID = re.compile(rb"IFCREL[A-Z]*\s*\(\s*(?![\s'$])")   # 첫 자리가 글도 빈 값($)도 아닌 관계 줄
_RECORD_ID = re.compile(rb"#(\d+)\s*=\s*$")


def _fix_guids(f, data: bytes, notes: list) -> None:
    """GlobalId 자리에 글이 아닌 것(참조·수·진릿값 등)이 든 관계는 지우지 못해 그 요소를 지우는 편집이 내부 오류로 끝난다: 번호에서 만든 GlobalId 로 바꾼다."""
    for m in _BAD_GUID.finditer(data):
        head = _RECORD_ID.search(data, max(0, m.start() - 40), m.start())
        if head is None:   # 줄 머리가 아니다(글 안의 같은 모양)
            continue
        try:
            r = f.by_id(int(head.group(1)))
        except RuntimeError:
            continue
        if r.is_a("IfcRelationship"):
            r.GlobalId = _guid5(f"gid:{r.id()}")
            notes.append(("badguid", r.is_a(), _rel_elements(r)))


def _unshare_guids(f, data: bytes, notes: list) -> None:
    """관계의 GlobalId 가 객체의 것과 같으면(파일 결함) by_guid 가 관계를 내어 가져오기가 내부 오류가 된다. 관계 쪽을 번호에서 만든 값으로 바꾼다."""
    seen = _ROOT_GUIDS.findall(data)
    if len(seen) == len(set(seen)):   # 원본 글자에 겹치는 GlobalId 가 없으면(온전한 파일) 개체를 읽지 않는다
        return
    rels: dict = {}
    for r in f.by_type("IfcRelationship"):
        g = r[0]
        if isinstance(g, str):
            rels.setdefault(g, []).append(r)
    for o in f.by_type("IfcObjectDefinition"):
        g = o[0]
        if isinstance(g, str) and g in rels:
            for r in rels.pop(g):
                r.GlobalId = _guid5(f"dup:{r.id()}")
                notes.append(("guid", r.is_a(), _rel_elements(r)))
            o.GlobalId = g   # 색인이 다시 객체를 가리키게 한다


def clean_relations(f, data: bytes, probe=None) -> list:
    """속성·재료·타입·분류·공간 담기·벽 조인 관계의 대상 자리에 스키마가 정한 종류가 아닌 개체가 든 것(파일 결함)을 읽어 들이는 자리에서 뺀다.
    라이브러리는 그 개체를 속성셋·재료·타입으로 알고 읽어 편집·지우기·되돌리기·해시에서 내부 오류가 난다. 빼서 필수 자리가 비거나 목록이 비면
    아무것도 잇지 않는 관계라 관계를 지운다(대상 개체는 그대로 둔다). 가져오기와 다시 열기가 같이 부르므로 두 쪽이 같고, 온전한 파일은 바뀌지 않는다.
    빈 값($)·빈 목록은 건드리지 않는다(이전과 같다). 가져오기의 깨진 파일 훑기(ifc_integrity) 뒤에 부른다: 먼저 빼면 확인 프로세스를 건너뛴다.
    고친 것을 [(removed|trimmed|guid|badguid, 관계 클래스, 걸린 객체 GlobalId)] 로 돌려준다(가져오기 경고). probe 는 속성 관계를 고치기 전에 걸린 객체마다 부른다:
    고치기 전 상태로만 알 수 있는 판정(속성을 읽을 수 없는 요소)을 가져오기가 남기게 한다."""
    notes: list = []
    _fix_guids(f, data, notes)
    _unshare_guids(f, data, notes)
    schema = W.schema_by_name(f.schema_identifier)
    entity = ifcopenshell.entity_instance
    for cls in _CHECKED_RELS:
        rels = f.by_type(cls)
        if not rels:
            continue
        attrs = [(i, optional, names) for i, _n, optional, names, _low, _u in RefClass(schema, cls).attrs if names]
        fits: dict = {}   # (자리, 클래스 이름) -> 받는 종류인가(클래스마다 한 번만 묻는다)

        def ok(i, names, x) -> bool:
            if not isinstance(x, entity):
                return False
            key = (i, x.is_a())
            v = fits.get(key)
            if v is None:
                v = fits[key] = any(x.is_a(n) for n in names)
            return v

        for r in rels:
            drop = False
            if probe is not None and cls == "IfcRelDefinesByProperties" and any(_misfit(r, i, ok, names) for i, _o, names in attrs):
                for x in r[4] or ():   # 아직 아무것도 고치지 않은 상태에서 묻는다
                    if isinstance(x, entity) and x.id() and x.is_a("IfcObjectDefinition"):
                        probe(x)
            changed, elements = False, None
            for i, optional, names in attrs:
                try:
                    v = r[i]
                    if v is None:
                        continue
                    if isinstance(v, tuple):
                        keep = [x for x in v if ok(i, names, x)]
                        if len(keep) == len(v):
                            continue
                        elements = _rel_elements(r) if elements is None else elements   # 빼기 전의 요소
                        changed = True
                        r[i] = keep or None
                        drop = drop or not keep and not optional
                    elif isinstance(v, entity) and v.id() and not ok(i, names, v):
                        elements = _rel_elements(r) if elements is None else elements
                        changed = True
                        r[i] = None
                        drop = drop or not optional
                except (RuntimeError, TypeError, ValueError):   # 읽을 수도 고칠 수도 없는 자리: 관계째 버린다
                    drop = True
            if changed or drop:
                notes.append(("removed" if drop else "trimmed", cls, _rel_elements(r) if elements is None else elements))
            if drop:
                f.remove(r)
    return notes


def _misfit(r, i, ok, names) -> bool:
    """관계의 i 번째 자리에 받지 않는 종류가 들었는가(읽을 수 없는 자리도 그렇게 본다)."""
    try:
        v = r[i]
        if isinstance(v, tuple):
            return not all(ok(i, names, x) for x in v)
        return isinstance(v, ifcopenshell.entity_instance) and bool(v.id()) and not ok(i, names, v)
    except (RuntimeError, TypeError, ValueError):
        return True


def open_ifc_bytes(data: bytes):
    """IFC 바이트를 파일로 연다. 임시 파일은 열자마자 지운다(외래 파일은 비공개일 수 있다)."""
    fd, name = tempfile.mkstemp(suffix=".ifc")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        f = ifcopenshell.open(name)
        _clean_histories(f, data)
        return f
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def plain(v):
    """속성 값을 JSON 으로 안전하게 직렬화되는 값으로 바꾼다(외래 파일의 열거·참조·표 값 등). 표현할 수 없으면 문자열."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, ifcopenshell.entity_instance):
        return f"#{v.is_a()}"
    return str(v)


def material_label(m) -> str | None:
    """재료 지정의 이름표. 외래 파일은 층 구성·프로파일 같은 복합 재료를 쓰므로 종류별로 이름을 고른다."""
    if m is None:
        return None
    if m.is_a("IfcMaterial"):
        return m.Name
    inner = getattr(m, "ForLayerSet", None) or getattr(m, "ForProfileSet", None) or m
    for attr in ("LayerSetName", "Name"):
        try:
            v = getattr(inner, attr)
        except AttributeError:
            continue
        if v:
            return v
    return inner.is_a()


def pairs_label(layers) -> str:
    """층 구성 ((재료, 두께), ...) 의 대표 재료: 가장 두꺼운 층(같으면 앞쪽). kinds.layers_label 과 같은 규칙이다."""
    best = layers[0]
    for x in layers[1:]:
        if x[1] > best[1]:
            best = x
    return best[0]


LAYER_MARK = "DoBIM"   # 코어가 투영한 층 구성(IfcMaterialLayerSet)의 Description. 외래 파일의 층 구성과 구분한다
GRID_MARK = "DoBIM grid"   # 통심선 IfcGrid 투영(W2 열 번째 PR)의 Description 머리: 투영이 소유한다는 표식(뒤에 명세 서명)
GROUP_MARK = "DoBIM model group"   # 모델 그룹 IfcGroup 투영(W2 열한 번째 PR)의 Description 머리(뒤에 배치 id)
ASM_MARK = "DoBIM assembly"        # 조립품 IfcElementAssembly 투영(W2 열한 번째 PR)의 Description 머리(뒤에 조립품 id)
WALLTYPE_MARK = "DoBIM wall type"   # 벽 유형 투영(W2 일곱 번째 PR)의 IfcRelDefinesByType·유형 층 집합 Description: 투영이 소유한다는 표식
RAIL_PART_LABELS = ("balusters", "posts", "rails")   # 유형 난간의 부재 이름표(W2 열세 번째 PR, 이름표 순서 = 만드는 순서)
RAILTYPE_MARK = "DoBIM railing type"   # 난간 유형 투영(W2 열세 번째 PR)의 표식(벽·지붕 유형과 같은 쓰임)
FOOTINGTYPE_MARK = "DoBIM footing type"   # 기초 유형 투영(W2 스물아홉 번째 PR)의 표식(난간·보 유형과 같은 쓰임)
BEAMTYPE_MARK = "DoBIM beam type"   # 보 유형 투영(W2 열다섯 번째 PR)의 표식(벽·지붕·난간 유형과 같은 쓰임)
ROOFTYPE_MARK = "DoBIM roof type"   # 지붕 유형 투영(W2 여덟 번째 PR)의 표식(벽 유형과 같은 쓰임)
WALLCONN_MARK = "DoBIM wall join"   # 벽 조인 투영(W2 아흔두 번째 PR)의 IfcRelConnectsPathElements Description: 투영이 소유한다는 표식(다른 도구가 만든 같은 클래스 관계와 구분한다)
# 처마 부속(W2 여덟 번째 PR, ARC-20)의 IFC 클래스·PredefinedType·ObjectType. IFC4 IfcCoveringTypeEnum 에 FASCIA·SOFFIT 가 없어 USERDEFINED + ObjectType 로 적는다
DRAIN_RIM = 20.0   # 평지붕 배수구 몸체가 지붕 윗면 위로 올라오는 높이 mm(드레인 몸체 테두리)
EAVE_IFC = {"fascia": ("IfcCovering", {"PredefinedType": "USERDEFINED", "ObjectType": "FASCIA"}),
            "soffit": ("IfcCovering", {"PredefinedType": "USERDEFINED", "ObjectType": "SOFFIT"}),
            "gutter": ("IfcPipeSegment", {"PredefinedType": "GUTTER"})}


def our_usage(m) -> bool:
    """코어가 투영한 층 구성 지정(IfcMaterialLayerSetUsage)인가. 이 지정은 투영이 소유한다(재료 이름 하나로 읽거나 부속 스냅숏으로 다루지 않는다)."""
    if m is None:
        return False
    if m.is_a("IfcMaterialProfileSetUsage"):   # 보의 구조 재료(W2 열여덟 번째 PR): 코어가 투영한 단면 재료 집합 지정도 같은 규칙이다
        return m.ForProfileSet is not None and getattr(m.ForProfileSet, "Description", None) == LAYER_MARK
    return (m.is_a("IfcMaterialLayerSetUsage") and m.ForLayerSet is not None
            and getattr(m.ForLayerSet, "Description", None) == LAYER_MARK)


def usage_set(m):
    """코어 지정(our_usage)이 가리키는 재료 집합(층 집합 또는 단면 집합)."""
    return m.ForProfileSet if m.is_a("IfcMaterialProfileSetUsage") else m.ForLayerSet


def is_site_element(e) -> bool:
    """대지 요소(site 종류)의 IFC 엔티티인가: IfcSite 이고 다른 IfcSite 에 집합돼 있고 의도(DoBIM_Intent)를 갖는다."""
    if not e.is_a("IfcSite"):
        return False
    par = ue.get_aggregate(e)
    return par is not None and par.is_a("IfcSite") and ue.get_pset(e, INTENT_PSET, should_inherit=False) is not None


def skeleton_check(f):
    """코어가 직접 만드는 뼈대(IfcProject "dobim" > IfcSite "Site" > IfcBuilding "Building")를 구조로 알아본다. (뼈대 | None, 경고 | None).
    인식 기준은 구조(프로젝트·사이트·건물이 각각 하나이고 집합 사슬이 이어짐), 이름, 형상 없음, 항등 배치다.
    위경도·주소·설명·긴 이름 같은 **비형상 속성은 보지 않는다**: 외부 도구가 사이트에 위경도만 적어도 뼈대는 뼈대다(요소 분류에 영향이 없다).
    형상(표현·배치)이 바뀐 뼈대는 그대로 두면 아래 요소의 배치 기준이 달라지므로 보수적으로 뼈대로 보지 않고(사이트·건물은 외래 요소가 되고
    저작 요소는 분리된다) 그 사실을 경고로 알린다. GlobalId 는 프로젝트 UUID 에서 파생돼 파일마다 달라 기준으로 쓸 수 없다."""
    # 대지 요소(site 종류: 뼈대 대지 아래의 하위 IfcSite + DoBIM_Intent)는 뼈대가 아니다: 세지 않는다
    projs, sites, blds = f.by_type("IfcProject"), [s for s in f.by_type("IfcSite") if not is_site_element(s)], f.by_type("IfcBuilding")
    if len(projs) != 1 or len(sites) != 1 or len(blds) != 1:
        return None, None
    proj, site, bld = projs[0], sites[0], blds[0]
    if proj.Name != "dobim" or site.Name != "Site" or bld.Name != "Building":
        return None, None
    if ue.get_aggregate(site) != proj or ue.get_aggregate(bld) != site:
        return None, None

    def identity(pl, rel_to):
        if pl is None or pl.PlacementRelTo != rel_to:
            return False
        a = pl.RelativePlacement
        try:
            return (tuple(a.Location.Coordinates) == (0.0, 0.0, 0.0) and tuple(a.Axis.DirectionRatios) == (0.0, 0.0, 1.0)
                    and tuple(a.RefDirection.DirectionRatios) == (1.0, 0.0, 0.0))
        except (AttributeError, TypeError):
            return False

    if (site.Representation is not None or bld.Representation is not None
            or not identity(site.ObjectPlacement, None) or not identity(bld.ObjectPlacement, site.ObjectPlacement)):
        return None, ("뼈대(Site/Building)의 형상(배치 또는 표현)이 바뀌었다: 뼈대로 보지 않고 사이트·건물을 외래 요소로 둔다. "
                      "뼈대에 매달린 요소(레벨)는 분리된다(동결)")
    return (site, bld), None


def detect_skeleton(f):
    """skeleton_check 의 (site, building) 만. 뼈대가 아니면 None: 외래 파일의 사이트·건물은 외래 요소다."""
    return skeleton_check(f)[0]


# 요소 클로저·의미 해시가 쓰는 정규화(make_norm)와 클로저 구성의 형식 번호. 정규화나 클로저 구성을 바꾸면 올린다.
# 가져올 때 저장한 element.projection_hash 가 이 형식의 해시이므로, 열 때 번호가 다르면 가져온 프로젝트를 다시 판정한다(Engine._rejudge_import).
#   "1" S2 스파이크(IfcProduct 만 참조로 접는다)   "2" 통합(IfcTypeObject 도 참조로 접는다: 패밀리 타입, S4)
#   "3" 슬래브 종류 신설(IfcSlab 이 의도 복원 대상: 가져온 프로젝트를 다시 판정한다)
#   "4" 계단 종류 신설(IfcStair 이 의도 복원 대상)
#   "5" 공간 종류 신설(IfcSpace 이 의도 복원 대상)
#   "6" 시트 정의 신설(비 IFC 정의 속성에 sheet 가 더해진다)
#   "7" L 조인 모서리를 코어 형상으로 닫는다(벽 윤곽 wall_footprint 가 queries.wall_extent 를 쓴다: id 작은 벽이 상대 벽 반 두께 연장).
#       이전 형식으로 내보낸 IFC 의 L 조인 벽은 형상이 달라 가져오면 분리(동결)로 판정된다(안전한 쪽)
#   "8" 대지 종류 신설(IfcSite 이 의도 복원 대상: 뼈대 대지 아래 하위 IfcSite 로 투영하고 뼈대 판정은 그것을 세지 않는다)
#   "9" 벽·슬래브 층 구성(layers), 문 문짝 두께(leaf), 공간 천장 높이(ceiling_height) 선택 파라미터 신설. 층 구성은 IfcMaterialLayerSetUsage 로 투영한다
#       (재료 지정은 클로저 밖이라 클로저 해시는 그대로이고, 의도 해석 모양만 넓어졌다). 입력이 없는 프로젝트는 요소 행·IFC 가 이전과 같다
#   "10" 꺾인 계단(층참)과 슬래브 구멍. 꺾인 계단은 IfcStair 아래 IfcStairFlight 둘과 층참 IfcSlab(LANDING)으로 집합하고, 슬래브 구멍은 IfcOpeningElement +
#       IfcRelVoidsElement 로 투영한다(둘 다 투영이 소유하는 부속: part_guid 로 GlobalId 가 결정적이다). 클로저에 부속의 형상이 들어간다.
#       직선 계단·구멍 없는 슬래브는 요소 행·IFC·클로저가 이전과 같다
#   "11" 승강기(IfcTransportElement ELEVATOR, 카 상자 한 몸체)와 지붕 슬래브(IfcSlab PredefinedType ROOF, 배수 물매·배수구는 의도에만 둔다).
#       승강기 종류가 없고 슬래브가 지붕이 아닌 프로젝트는 요소 행·IFC·클로저가 이전과 같다
#   "12" 대지의 선택 속성(지반 표고점·조경/공개공지 영역·주차 계획·간판)과 대지 단면 뷰(section 의 with_site). 모두 의도(DoBIM_Intent)·뷰 정의로 왕복하고
#       IFC 형상은 바뀌지 않는다. 이 속성이 없는 프로젝트는 요소 행·IFC·클로저가 이전과 같다
#   "13" 뷰의 선택 옵션(crop 잘라내기·dims 계단/승강기 치수 자동 표기·finish 입면 외부 마감)과 시트 방위 각 기본값(대지의 정북 각). 뷰 정의(DoBIM_Defs)로 왕복하고
#       IFC 형상은 바뀌지 않는다. 이 옵션이 없는 뷰는 정의·IFC·클로저가 이전과 같다
#   "14" 경사 지붕(IfcRoof 아래 경사면마다 IfcSlab ROOF 를 집합한다)과 지붕 슬래브의 파라펫(슬래브에 집합한 IfcWall PARAPET). 클로저에 슬래브의 집합 부속이
#       더해졌다(이전에는 계단만 부속을 담았다: 외부 도구가 슬래브에 부속을 붙인 파일은 가져올 때 분리로 판정된다, 안전한 쪽). 승강기의 선택 입력(피트·기계실·승강장 문·
#       소유 슬래브 구멍)은 의도로만 왕복하고 IFC 형상은 그대로다. 지붕·파라펫·부속이 없는 프로젝트는 요소 행·IFC·클로저가 이전과 같다
#   (15단계: 올리지 않았다. 난간의 출처 표식(src·src_tag·src_inset)은 의도로만 왕복하고, 섬 구멍 있는 공간(holes)의 몸체는 IfcArbitraryProfileDefWithVoids 로 나가며 클로저가
#    형상을 그대로 펼쳐 담는다. 구멍이 없는 공간·출처가 없는 난간은 요소 행·IFC·클로저가 이전과 같다)
#   "15" 일반 솔리드 종류 신설(IfcFacetedBrep 한 몸체, 클래스는 범주가 정하고 가져오기는 의도가 밝힌 종류 solid 를 따른다)과 벽의 모양 개구부(벽이 소유하는
#       IfcOpeningElement 부속: 클로저에 벽을 뚫는 개구부로 들어간다). 솔리드가 없고 벽에 openings 가 없는 프로젝트는 요소 행·IFC·클로저가 이전과 같다
CLOSURE_FORMAT = "15"


def _info_slow(e):
    return e.get_info(include_identifier=False, recursive=False)


_info_slow.fast = False


def _info_quick(e):
    return ifcopenshell.ifcopenshell_wrapper.get_info_cpp(e, False, False)


_info_quick.fast = True
_INFO_FAST: bool | None = None   # None: 아직 확인하지 않았다, True: C++ 경로를 쓴다, False: 예전 경로
_ENCODE_SORTED = json.JSONEncoder(sort_keys=True).encode   # json.dumps(x, sort_keys=True) 와 같은 글자(구분자 포함)
# json.dumps(x, sort_keys=True, separators=(",", ":")) 와 같은 글자. 순환 검사(check_circular)만 끈다: 덤프는 사전·목록·글자·숫자로 된 비순환 트리다
# (엔티티 순환은 덤프를 만드는 재귀가 먼저 막는다). 검사는 컨테이너마다 id 를 장부에 올렸다 내리는 일이라 최종 글 만들기의 약 20%였다
_ENCODE_COMPACT = json.JSONEncoder(sort_keys=True, separators=(",", ":"), check_circular=False).encode


def _verify_info_fast(f) -> bool | None:
    """C++ 경로(`get_info_cpp(e, False, False)`)가 이 ifcopenshell 에서 예전 경로와 같은 항목·값을 주는지 이 파일의 엔티티 몇십 개로 확인한다
    (True/False, 볼 엔티티가 없으면 None). 새 엔티티를 만들지 않고 읽기만 한다: ifcopenshell 의 엔티티 해시는 프로세스 전체의
    인스턴스 생성 순번에서 나오므로(159.4) 확인하느라 인스턴스를 만들면 그 뒤 요소의 관계 목록 순서(= 파일 바이트)가 main 과 달라진다."""
    if getattr(ifcopenshell.ifcopenshell_wrapper, "get_info_cpp", None) is None:
        return False
    sample = []
    for i in range(1, 600):
        try:
            sample.append(f.by_id(i))
        except Exception:   # noqa: BLE001  (번호가 비었다)
            continue
        if len(sample) >= 40:
            break
    if not sample:
        return None
    try:
        for e in sample:
            a = _info_slow(e)
            for v in list(a.values()):   # 값 래퍼(IfcLabel 등: 파일 번호가 없는 인스턴스)도 본다
                if isinstance(v, ifcopenshell.entity_instance) and v.id() == 0:
                    sample.append(v)
            b = _info_quick(e)
            if set(a) != set(b) or any(a[k] != b[k] for k in a):
                return False
    except Exception:   # noqa: BLE001  (쓸 수 없는 빌드: 예전 경로)
        return False
    return True


def _info_fn(f=None):
    """엔티티의 속성 사전(+"type")을 돌려주는 가장 빠른 함수.
    `entity_instance.get_info(recursive=False)` 는 ifcopenshell 에서 순수 파이썬 경로(속성마다 이름 목록·길이·인덱스 검사를 되풀이)라
    제품·관계 수십만 개를 훑는 의미 해시의 큰 몫이었다. 같은 항목(키 순서만 다르다: type 이 끝)을 C++ 가 만드는 `get_info_cpp(e, False, False)`
    를 쓰고, 파일 `f` 의 엔티티로 확인해 다르거나 쓸 수 없으면 예전 경로로 물러선다. f 를 주지 않으면 확인할 수 없어 예전 경로다."""
    global _INFO_FAST
    if _INFO_FAST is None and f is not None:
        _INFO_FAST = _verify_info_fast(f)
    return _info_quick if _INFO_FAST else _info_slow


def make_norm(f=None):
    """STEP 번호·소유 이력을 뺀 정규화 함수 (val, ent). 의미 해시(semantic_dump)와 요소 클로저가 같은 규칙을 쓴다.
    한 번 만든 (val, ent) 는 한 파일 `f` 에만 쓴다(클래스별 판정을 그 파일의 스키마로 캐시한다).
    결과는 예전 구현(엔티티마다 is_a 두 번·GlobalId 속성 접근·순수 파이썬 get_info)과 같은 값이다: 엔티티 하나의 방문 비용만 줄였다
    (클래스마다 제품·타입 여부와 GlobalId 인덱스를 한 번만 묻고, 속성 사전은 C++ 경로로 받고, 값 종류는 정확한 타입으로 가른다)."""
    memo: dict[int, Any] = {}
    info_of = _info_fn(f)
    cpp = ifcopenshell.ifcopenshell_wrapper.get_info_cpp if info_of is _info_quick else None   # 빠른 경로면 파이썬 래퍼 호출 한 겹을 건너뛴다
    entity_cls = ifcopenshell.entity_instance
    ref_idx: dict[str, int] = {}   # 클래스 이름 -> GlobalId 인덱스(IfcProduct·IfcTypeObject 만), 아니면 -1
    enc = _ENCODE_SORTED
    ref_key = operator.itemgetter("ref")

    def seq(v):
        out = [round(x, 6) + 0.0 if type(x) is float else val(x) for x in v]
        # 관계의 대상 목록은 집합이다. 삽입 순서가 해시에 새면 안 된다.
        # 대부분의 목록은 좌표(수)라 첫 항목만 보고 끝낸다(W2 백열세 번째 PR, baseline.md 172절: 목록마다 생성기를 두 번 만들던 것이 해시 시간의 몫이었다).
        if not out or not isinstance(out[0], dict):
            return out
        refs = 0
        for x in out:
            if not isinstance(x, dict):
                return out
            if len(x) == 1 and "ref" in x:
                refs += 1
        if refs == len(out):
            try:
                out.sort(key=ref_key)
            except TypeError:   # 결함 파일: GlobalId 가 빈 제품이 섞이면 빈 값과 글을 견줄 수 없다. 글로 정렬한다(예전에는 INTERNAL)
                out.sort(key=enc)
        elif refs and len(out) > 1:
            # 결함 파일(W2 백열두 번째 PR): 층 담기 같은 관계의 대상에 제품이 아닌 객체가 섞이면 순서(라이브러리의 집합 반복 = STEP 번호에 달림)가 해시에 새어
            # 편집 직후의 세션과 다시 연 세션이 갈렸다. 제품을 담은 객체 목록은 관계의 대상 집합이라 글로 정렬한다
            out.sort(key=enc)
        return out

    def val(v):
        t = type(v)
        if t is str or v is None or t is int or t is bool:
            return v
        if t is float:
            return round(v, 6) + 0.0
        if t is entity_cls:
            return ent(v)
        if t is tuple or t is list:
            return seq(v)
        # 그 밖의 타입(하위 클래스 등)은 예전 판정 순서 그대로
        if isinstance(v, entity_cls):
            return ent(v)
        if isinstance(v, (tuple, list)):
            return seq(v)
        if isinstance(v, float):
            return round(v, 6) + 0.0
        return v

    def ent(e):
        k = e.id()   # 0 이면 파일에 독립 번호가 없는 값 래퍼(IfcLabel 등)다. 캐시하면 값이 섞인다
        if k:   # 제품·타입은 캐시에 넣지 않으므로 캐시를 먼저 봐도 값이 같고, 다시 보는 객체에는 클래스를 묻지 않는다
            o = memo.get(k)
            if o is not None:
                return o
        ty = e.is_a()
        gi = ref_idx.get(ty)
        if gi is None:
            gi = ref_idx[ty] = e.get_argument_index("GlobalId") if (e.is_a("IfcProduct") or e.is_a("IfcTypeObject")) else -1
        if gi >= 0:
            return {"ref": e.get_argument(gi)}
        info = cpp(e, False, False) if cpp is not None else info_of(e)
        out = {"t": info.pop("type")}
        for name, v in info.items():
            if name == "GlobalId" or name == "OwnerHistory":
                continue
            out[name] = val(v)
        # HasProperties·Units 는 IFC 에서 집합인 속성이라 순서가 부산물이다. 대부분의 객체에는 없어 이름이 있는지만 먼저 본다
        if "HasProperties" in out and type(out["HasProperties"]) is list:   # 깨진 파일은 집합 자리가 비어(None) 있거나 다른 값일 수 있다
            out["HasProperties"].sort(key=enc)
        if "Units" in out and type(out["Units"]) is list:
            out["Units"].sort(key=enc)
        if k:
            memo[k] = out
        return out

    # val·seq·ent 는 서로를 부르는 클로저라 순환을 이뤄, 그냥 두면 memo(사전 수십만 개)는 수집기가 돌 때까지 남는다.
    # 덤프를 다 만든 쪽이 비우면 사전들은 덤프가 풀릴 때 참조 계수로 바로 풀린다
    ent.forget = memo.clear
    return val, ent


class Closure:
    """요소 하나의 투영 클로저(ADR-0005 변조 감지용): 투영이 소유하는 부분만 정규화해 담는다.
    형상 표현·배치·속성(이름·치수)·공간 소속·집합 소속, 문이면 개구부 관계(개구부의 형상·배치·벽), 벽이면 자기를 뚫는 개구부와 그것을 채우는
    요소. 속성셋·재료·스타일(색)·개구부의 GlobalId 는 IFC 가 정본이거나 신원이라 뺀다(속성만 바뀌거나 색이 입혀진 요소는 분리되지 않는다). 다른 요소를 가리키는 배치·관계는 그 요소의 GlobalId 로 가리킨다(요소의 형상이 바뀐 것이 의존
    요소의 클로저를 바꾸지 않게). 코어가 만든 뼈대(site/building)는 GlobalId 가 프로젝트마다 달라서 값으로 펼친다."""

    def __init__(self, f, infra: set[str]):
        self.f = f
        self.infra = infra
        self.val, _ = make_norm(f)
        self._info = _info_fn(f)   # get_info(recursive=False) 와 같은 항목·값을 내는 C++ 경로(확인해 다르면 예전 경로)
        self._owners: dict[int, list] = {}   # 배치 번호 -> 그 배치를 쓰는 제품들(닫힌 파일 전용: 같은 층 배치를 N개 요소가 공유하면 요소마다 훑는 것이 이차 시간이다)

    def ref(self, x):
        g = getattr(x, "GlobalId", None)
        if not isinstance(g, str):   # 깨진 파일(W2 백아홉 번째 PR): 관계의 끝이 비었거나 GlobalId 가 없는 객체. 투영에는 없는 값이라 그 요소는 분리된다
            return "@missing"
        return "@infra" if g in self.infra else g

    def place(self, pl):
        if pl is None:
            return None
        out = {"at": self.val(pl.RelativePlacement)}
        rel = pl.PlacementRelTo
        if rel is None:
            out["to"] = None
        else:
            owners = self._owners.get(rel.id())
            if owners is None:
                owners = self._owners[rel.id()] = [o for o in self.f.get_inverse(rel) if o.is_a("IfcProduct") and o.ObjectPlacement == rel]
            if len(owners) == 1 and owners[0].GlobalId not in self.infra:
                out["to"] = {"ref": owners[0].GlobalId}
            else:
                out["to"] = self.place(rel)
        return out

    def shape(self, e, skip=("GlobalId", "OwnerHistory", "ObjectPlacement")):
        info = self._info(e)
        t = info.pop("type")
        return {"t": t, "attrs": {k: self.val(v) for k, v in info.items() if k not in skip}, "placement": self.place(e.ObjectPlacement)}

    def type_of_entity(self, e) -> dict:
        """패밀리 타입(IfcTypeObject)의 클로저: 이름·속성·표현 지도(형상)만 본다. 타입에 붙은 속성셋(HasPropertySets)은 IFC 가 정본이라 뺀다
        (DoBIM_Intent 도 속성셋이다). 타입은 배치가 없다."""
        info = self._info(e)
        t = info.pop("type")
        return {"t": t, "attrs": {k: self.val(v) for k, v in info.items() if k not in ("GlobalId", "OwnerHistory", "HasPropertySets")}}

    def of(self, e, typed: bool = False) -> dict:
        """typed=True 는 패밀리 인스턴스(finst): 투영이 소유하는 타입 지정(IfcRelDefinesByType)도 클로저에 넣는다. 문·벽·레벨은 넣지 않는다
        (외부 도구가 타입을 붙여도 형상이 아니므로 분리하지 않는다)."""
        if e.is_a("IfcTypeObject"):
            return self.type_of_entity(e)
        out = self.shape(e)
        inv = self.f.get_inverse(e)
        if typed:
            out["typed_by"] = sorted(getattr(r.RelatingType, "GlobalId", None) or "@missing"
                                     for r in _rels_of(e, inv, "IsTypedBy", "IfcRelDefinesByType", "RelatedObjects"))
        out["contained"] = sorted(self.ref(r.RelatingStructure)
                                  for r in _rels_of(e, inv, "ContainedInStructure", "IfcRelContainedInSpatialStructure", "RelatedElements"))
        out["aggregated"] = sorted(self.ref(r.RelatingObject) for r in _rels_of(e, inv, "Decomposes", "IfcRelAggregates", "RelatedObjects")
                                   if not (r.RelatingObject is not None and r.RelatingObject.is_a("IfcElementAssembly") and _asm_owned(r.RelatingObject)))   # 조립품 소속(W2 열한 번째 PR)은 정의가 정본이라 형상 클로저가 아니다
        # 이 요소를 뚫는 개구부들. 개구부의 형상은 채우는 문의 클로저가 소유하므로 여기서는 "누가 채우는가"만 본다(GlobalId 는 신원이라
        # 외부 도구가 바꿔도 형상이 아니다). 채우는 요소가 없는 개구부나 외래 요소가 채우는 개구부가 더해지면 벽이 달라진 것이다
        voids = []
        for r in inv:
            if r.is_a("IfcRelVoidsElement") and r.RelatingBuildingElement == e:
                op = r.RelatedOpeningElement
                if op is None:   # 대상이 빈 뚫기 관계(깨진 파일): 투영에 없는 항목으로 남겨 이 요소를 분리한다
                    voids.append({"filler": ["@missing"]})
                    continue
                v = {"filler": sorted(self.ref(x.RelatedBuildingElement) for x in self.f.get_inverse(op)
                                      if x.is_a("IfcRelFillsElement"))}
                if e.is_a("IfcSlab"):   # 슬래브 구멍은 채우는 요소가 없어 구멍의 형상(경계·위치)을 슬래브가 소유한다
                    v["shape"] = self.shape(op)
                voids.append(v)
        if voids:
            out["voids"] = sorted(voids, key=_ENCODE_SORTED)
        if e.is_a("IfcStair") or e.is_a("IfcRoof") or e.is_a("IfcSlab") or e.is_a("IfcCurtainWall"):   # 커튼월의 멀리언·패널(W2 ARC-22)도   # 꺾인 계단의 부속(단 묶음·층참)·지붕의 경사면·슬래브의 파라펫은 그 요소가 소유한다
            kids = [self.shape(k) for r in inv if r.is_a("IfcRelAggregates") and r.RelatingObject == e for k in r.RelatedObjects]
            if kids:
                out["parts"] = sorted(kids, key=_ENCODE_SORTED)
        fills = [r for r in inv if r.is_a("IfcRelFillsElement") and r.RelatedBuildingElement == e]
        if fills:
            ops = []
            for r in fills:
                op = r.RelatingOpeningElement
                if op is None:   # 개구가 빈 채우기 관계(깨진 파일)
                    ops.append({"voids": ["@missing"]})
                    continue
                d = self.shape(op)
                d["voids"] = sorted(self.ref(v.RelatingBuildingElement) for v in self.f.get_inverse(op) if v.is_a("IfcRelVoidsElement"))
                ops.append(d)
            out["opening"] = sorted(ops, key=_ENCODE_SORTED)
        return out

    def digest(self, e, typed: bool = False) -> tuple[str, dict]:
        c = self.of(e, typed)
        blob = _ENCODE_COMPACT(c)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest(), c


def closure_diff(a: dict, b: dict) -> list[str]:
    """두 클로저가 어느 부분에서 다른지(분리 사유)."""
    out = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) == b.get(k):
            continue
        if k == "attrs":
            out += [f"속성 {n}" for n in sorted(set(a[k]) | set(b[k])) if a[k].get(n) != b[k].get(n)]
        elif k == "placement":
            out.append("배치")
        elif k == "opening":
            out.append("개구부 관계")
        elif k == "voids":
            out.append("벽에 뚫린 개구부")
        elif k == "parts":
            out.append("계단 부속(단 묶음·층참)")
        else:
            out.append({"t": "클래스", "contained": "공간 소속", "aggregated": "집합 소속", "typed_by": "타입 지정"}.get(k, k))
    return out


_NS_BYTES = _NS.bytes
# IFC GlobalId 22자는 128비트 수를 6비트씩(첫 글자는 위 2비트) IFC 자모로 적은 것이다. 앞에 0 4비트·뒤에 0 12비트를 붙인 18바이트를
# 표준 base64 로 적으면 앞 22자가 같은 6비트 묶음이 되므로, 자모만 바꿔 끼운다
_GUID64 = bytes.maketrans(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
                          b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$")


def _guid5(name: str) -> str:
    """ifcopenshell.guid.compress(uuid.uuid5(_NS, name).hex) 와 같은 값을 UUID 객체·정규식 없이 바로 계산한다.
    프로젝트를 열 때 벽마다 부속 이름표 수십 개의 GlobalId 를 맞춰 보므로(수십만 회) 이 경로가 열기 시간의 큰 몫이었다.
    같음은 tests/test_guid5.py 가 원래 식과 대조해 지킨다."""
    h = bytearray(hashlib.sha1(_NS_BYTES + name.encode("utf-8")).digest()[:16])
    h[6] = (h[6] & 0x0F) | 0x50   # 판 5
    h[8] = (h[8] & 0x3F) | 0x80   # RFC 4122 변형
    b = (int.from_bytes(h, "big") << 12).to_bytes(18, "big")
    return binascii.b2a_base64(b, newline=False)[:22].translate(_GUID64).decode("ascii")


def part_guid(eid: str, label: str) -> str:
    """투영이 소유하는 부속(꺾인 계단의 단 묶음·층참, 슬래브 구멍)의 GlobalId: 요소 id 와 이름표만의 결정적 함수다(opening_guid 와 같은 이유)."""
    return _guid5(f"part:{eid}:{label}")


def _asm_owned(e) -> bool:
    """투영이 만든 조립품 IfcElementAssembly 인가(W2 열한 번째 PR, foreign.asm_owned 와 같은 판정)."""
    d = getattr(e, "Description", None)
    return isinstance(d, str) and d.startswith(ASM_MARK + " ") and len(d) == len(ASM_MARK) + 23 and e.GlobalId == part_guid(d[-22:], "assembly")


def opening_guid(door_id: str) -> str:
    """저작 문의 개구부 GlobalId: 문 id 만의 결정적 함수다. 프로젝트 UUID 에 기대지 않으므로 내보낸 파일을 다른 프로젝트로 가져와
    다시 투영해도(또는 삭제·실행 취소로 개구부를 다시 만들어도) 같은 값이 나온다(S2)."""
    return ifcopenshell.guid.compress(uuid.uuid5(_NS, f"opening:{door_id}").hex)


# ---------------------------------------------------------------- 외래 부속 스냅숏 (S2)
# 저작 요소를 지우면 remove_product 가 요소에 매달린 외래 관계(타입 지정, 수량 세트, 분류, 문서, 복합 재료, 그룹 등)를 함께 없앤다.
# 실행 취소가 이를 되돌리려면 지우기 전에 그 관계를 효과("att")로 로그에 적어야 한다. 아래는 그 스냅숏(JSON 트리)과 복원이다.
# 코어가 직접 만들고 지우거나 다른 효과(pset·mat)가 기록하는 관계(공간 소속, 집합, 개구부, 일반 속성셋, 단순 재료)는 뺀다.
_CORE_RELS = ("IfcRelContainedInSpatialStructure", "IfcRelAggregates", "IfcRelFillsElement", "IfcRelVoidsElement")


def _is_core_rel(r) -> bool:
    if any(r.is_a(c) for c in _CORE_RELS):
        return True
    if r.is_a("IfcRelDefinesByType") and getattr(r, "Description", None) in (WALLTYPE_MARK, ROOFTYPE_MARK):   # 벽·지붕 유형 지정(W2 일곱·여덟 번째 PR)은 투영이 소유한다
        return True
    if r.is_a("IfcRelConnectsPathElements") and getattr(r, "Description", None) == WALLCONN_MARK:   # 벽 조인 연결(W2 아흔두 번째 PR)도 투영이 소유한다: 요소를 지우고 되돌려도 다음 투영이 다시 맞춘다
        return True
    if r.is_a("IfcRelDefinesByProperties"):
        d = r.RelatingPropertyDefinition
        return isinstance(d, ifcopenshell.entity_instance) and d.is_a("IfcPropertySet")
    if r.is_a("IfcRelAssociatesMaterial"):
        m = r.RelatingMaterial   # 비었으면(파일 결함) 떠 둘 것이 없다
        return m is None or m.is_a("IfcMaterial") or our_usage(m)
    return False


def _broken_value(ex: BaseException) -> bool:
    """ifcopenshell 이 파일의 틀린 값·빈 참조를 만났을 때의 예외인가(그 밖의 실패는 그대로 올려 되돌리고 로그에서 다시 만들게 한다)."""
    text = str(ex)
    return ("does not match actual type" in text or ("Instance #" in text and "not found" in text)) if isinstance(ex, RuntimeError) else "'NoneType' object has no attribute" in text


def _foreign_history(r) -> bool:
    """관계의 OwnerHistory 자리에 IfcOwnerHistory 가 아닌 개체가 들어 있는가(파일 결함)."""
    owner = r.OwnerHistory
    return isinstance(owner, ifcopenshell.entity_instance) and not owner.is_a("IfcOwnerHistory")


def _odd_rel(r) -> bool:
    """관계의 머리 속성(GlobalId·OwnerHistory·Name·Description)에 그 자리의 종류가 아닌 것이 들어 있는가(파일 결함)."""
    owner = r.OwnerHistory
    return (not isinstance(r.GlobalId, str) or not all(v is None or isinstance(v, str) for v in (r.Name, r.Description))
            or (owner is not None and not (isinstance(owner, ifcopenshell.entity_instance) and owner.is_a("IfcOwnerHistory"))))


@functools.lru_cache(maxsize=None)
def _attr_optional(schema: str, cls: str, name: str) -> bool:
    """IFC 스키마에서 클래스의 속성이 선택 속성인가(모르면 선택으로 본다: 관계를 지우지 않는다)."""
    try:
        for a in ifcopenshell.ifcopenshell_wrapper.schema_by_name(schema).declaration_by_name(cls).as_entity().all_attributes():
            if a.name() == name:
                return bool(a.optional())
    except Exception:   # noqa: BLE001  (스키마에 없는 클래스 등)
        pass
    return True


@functools.lru_cache(maxsize=None)
def _single_attrs(schema: str, cls: str) -> tuple:
    """클래스의 집합이 아닌 속성 이름들(관계의 Relating* 같은 단일 참조 속성이 여기 든다)."""
    try:
        return tuple(a.name() for a in ifcopenshell.ifcopenshell_wrapper.schema_by_name(schema).declaration_by_name(cls).as_entity().all_attributes()
                     if not isinstance(a.type_of_attribute(), ifcopenshell.ifcopenshell_wrapper.aggregation_type))
    except Exception:   # noqa: BLE001  (스키마에 없는 클래스 등)
        return ()


def _named_profiles(e) -> list:
    """제품 몸체의 돌출·스윕 솔리드가 쓰는 이름 있는 프로필 정의(IfcProfileDef.ProfileName 이 있는 것)의 엔티티 번호들(불리언 결과는 피연산자를 따라간다).
    ifcopenshell 의 remove_representation 은 이름 있는 프로필을 '프로필 라이브러리'로 보고 지우지 않는다(should_keep_named_profiles). 보의 몸체 프로필은
    단면 표기를 이름으로 가진다(예: R-400x700): 보를 지우면 아무도 안 쓰는 프로필과 그 배치(엔티티 4개)가 고아로 남는다."""
    rep = getattr(e, "Representation", None)
    if rep is None:
        return []
    out: list = []
    stack = [it for r in (rep.Representations or ()) for it in (r.Items or ())]
    while stack:
        it = stack.pop()
        if it.is_a("IfcSweptAreaSolid"):
            pr = it.SweptArea
            if pr is not None and pr.ProfileName:
                out.append(pr.id())
        elif it.is_a("IfcBooleanResult"):
            stack.extend(x for x in (it.FirstOperand, it.SecondOperand) if x is not None)
    return out


def _part_rel(r, own_parts: set) -> bool:
    """호스트 요소와 투영 소유 부속(own_parts: IFC 엔티티 번호들)을 잇는 관계인가: 벽 스윕(IfcCovering)을 벽에 다는 IfcRelCoversBldgElements.
    이런 관계는 투영이 소유한다(부속·관계 모두 요소의 명세에서 다시 만든다, GlobalId = part_guid). 외래 부속으로 떠 두면 요소를 지울 때 부속이 먼저 사라져
    되돌릴 때 대상이 없는 빈 관계(RelatedCoverings 가 비어 IFC 규칙 위반)가 되살아나고, 투영이 같은 GlobalId 의 관계를 하나 더 만든다."""
    if not own_parts or not r.is_a("IfcRelCoversBldgElements"):
        return False
    cov = r.RelatedCoverings or ()
    return bool(cov) and all(c.id() in own_parts for c in cov)


def _tree(f, v, me, top=False):
    """속성 값을 JSON 트리로. me = 지우는 요소({"self"}), 다른 제품은 {"p": GlobalId}, 다른 요소도 쓰는 루트 객체는 {"g": GlobalId} 참조,
    다른 곳에서 쓰는 비루트 객체는 "s" 표시를 단 채 펼친다(복원 때 같은 내용의 기존 객체를 쓴다). top=True 는 이 객체를 반드시 펼친다."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, (tuple, list)):
        return [_tree(f, x, me) for x in v]
    if not isinstance(v, ifcopenshell.entity_instance):
        return str(v)
    if me is not None and v == me:
        return {"self": 1}
    if v.id() == 0:   # 파일에 독립 번호가 없는 값 래퍼(IfcLabel 등)
        return {"w": v.is_a(), "v": _tree(f, v.wrappedValue, me)}
    if v.is_a("IfcProduct"):
        return {"p": v.GlobalId}
    rooted = hasattr(v, "GlobalId")
    shared = len({i.id() for i in f.get_inverse(v)}) > 1
    if shared and rooted and not top:
        return {"g": v.GlobalId}
    info = v.get_info(include_identifier=False, recursive=False)
    t = info.pop("type")
    d: dict = {"t": t, "a": {k: _tree(f, x, me) for k, x in info.items() if k not in ("GlobalId", "OwnerHistory")}}
    if rooted:
        d["gid"] = v.GlobalId
    elif shared:
        d["s"] = 1
    return d


def _strip_flags(t):
    if isinstance(t, list):
        return [_strip_flags(x) for x in t]
    if isinstance(t, dict):
        return {k: _strip_flags(x) for k, x in t.items() if k != "s"}
    return t


class _Missing(Exception):
    """복원할 때 가리키는 제품이 아직 없다(같은 트랜잭션에서 함께 지워진 요소). 해당 항목만 건너뛴다."""


class _Restorer:
    def __init__(self, f, me):
        self.f, self.me = f, me
        self._idx: dict[str, dict[str, Any]] = {}

    def _equal(self, cls: str, t: dict, orphan_only: bool):
        """같은 내용의 기존 객체. 다른 요소가 쓰던 것(공유)이면 어느 것이든, 이 요소만 쓰던 것이면 지우기가 남긴 고아(참조 없음)만 쓴다
        (ifcopenshell 의 재료 지정 해제는 층 구성 같은 하위 객체를 지우지 않고 남긴다: 되살릴 때 중복을 만들지 않는다)."""
        idx = self._idx.get(cls)
        if idx is None:
            idx = self._idx[cls] = {}
            for e in self.f.by_type(cls, include_subtypes=False):
                idx.setdefault(json.dumps(_strip_flags(_tree(self.f, e, None)), sort_keys=True), []).append(e)
        for e in idx.get(json.dumps(_strip_flags(t), sort_keys=True), ()):
            if not orphan_only or not self.f.get_inverse(e):
                return e
        return None

    def build(self, t):
        f = self.f
        if isinstance(t, list):
            out = []
            for x in t:
                try:
                    out.append(self.build(x))
                except _Missing:
                    continue   # 목록의 한 항목만 없으면 그 항목을 뺀다
            return out
        if not isinstance(t, dict):
            return t
        if "self" in t:
            return self.me
        if "p" in t or "g" in t:
            try:
                return f.by_guid(t.get("p") or t["g"])
            except RuntimeError:
                raise _Missing() from None
        if "w" in t:
            return f.create_entity(t["w"], self.build(t["v"]))
        cls = t["t"]
        if t.get("gid"):
            try:
                return f.by_guid(t["gid"])
            except RuntimeError:
                pass
        if not t.get("gid"):
            ex = self._equal(cls, t, orphan_only=not t.get("s"))
            if ex is not None:
                return ex
        kw = {k: self.build(v) for k, v in t["a"].items()}
        if t.get("gid"):
            kw["GlobalId"] = t["gid"]
        return f.create_entity(cls, **kw)


def _has_self(t) -> bool:
    if isinstance(t, list):
        return any(_has_self(x) for x in t)
    return isinstance(t, dict) and "self" in t


class IfcModel:
    def __init__(self, project_guid: str, base: bytes | None = None):
        self.project_guid = project_guid
        self.base_mode = base is not None
        self.ents: dict[str, Any] = {}
        self.openings: dict[str, Any] = {}      # 문 id -> 개구부 엔티티 (투영 소유)
        self.parts: dict[str, dict[str, Any]] = {}   # 요소 id -> {이름표: 부속 엔티티} (꺾인 계단의 단 묶음·층참, 슬래브 구멍. 투영 소유)
        self._cw_sig: dict[str, dict[str, tuple]] = {}   # 커튼월 id -> {이름표: 마지막으로 투영한 부속 명세} (같으면 다시 쓰지 않는다, W2 ARC-22)
        self._cw_axis: dict[str, Any] = {}   # 커튼월 id -> 부속 배치가 함께 쓰는 단위 IfcAxis2Placement3D
        self._cw_mats: dict[str, dict] = {}   # 커튼월 id -> {부속 종류: 재료 이름} 커튼월별 재료(W2 열 번째 PR, 없으면 기본 재료)
        self._wt_sig: dict[str, tuple] = {}   # 벽 유형 id -> 마지막으로 맞춘 (이름, 기능, 두께, 층 구성) (W2 일곱 번째 PR)
        self._wt_scanned = False              # 가져온 파일의 낡은 벽 유형을 한 번 훑었는가
        self._rt_sig: dict[str, tuple] = {}   # 지붕 유형 id -> 마지막으로 맞춘 (이름, 기능, 두께, 층 구성) (W2 여덟 번째 PR)
        self._rt_scanned = False
        self._lt_sig: dict[str, tuple] = {}   # 난간 유형 id -> 마지막으로 맞춘 (이름, 구성) (W2 열세 번째 PR)
        self._lt_scanned = False
        self._bt_sig: dict[str, tuple] = {}   # 보 유형 id -> 마지막으로 맞춘 (이름,) (W2 열다섯 번째 PR)
        self._bt_scanned = False
        self._mt_sig: dict[str, tuple] = {}   # 가새가 쓰는 보 유형 id -> 마지막으로 맞춘 (이름, 재료) (IfcMemberType, W2 스물네 번째 PR)
        self._mt_scanned = False
        self._ft_sig: dict[str, tuple] = {}   # 기초 유형 id -> 마지막으로 맞춘 (이름, 형식) (IfcFootingType, W2 스물아홉 번째 PR)
        self._ft_scanned = False
        self._grid_ent = None                 # 투영한 IfcGrid(W2 열 번째 PR, ARC-38) 또는 None
        self._grid_sig: str | None = None     # 그 IfcGrid 의 명세 서명(Description 끝에 적는다: 같으면 다시 쓰지 않는다)
        self._grid_scanned = False            # 가져온 파일의 투영 IfcGrid 를 한 번 훑었는가
        self._grp_sig: dict[str, tuple] = {}  # 모델 그룹 배치 id -> 마지막으로 맞춘 명세(W2 열한 번째 PR, IfcGroup)
        self._asm_sig: dict[str, tuple] = {}  # 조립품 id -> 마지막으로 맞춘 명세(W2 열한 번째 PR, IfcElementAssembly)
        self._grp_scanned = False             # 가져온 파일의 투영 IfcGroup·IfcElementAssembly 를 한 번 훑었는가
        self._wc: dict[tuple, tuple] = {}     # 벽 조인 (작은 id, 큰 id) -> (Relating 끝, Related 끝, IfcRelConnectsPathElements 엔티티, (Relating 우선순위, Related 우선순위)) (W2 아흔두·아흔세 번째 PR)
        self._wc_idx: dict[str, set] = {}     # 벽 id -> 그 벽이 낀 _wc 쌍들(벽을 지울 때 함께 가는 관계를 상태에서도 뺀다)
        self._wc_scanned = False              # 가져온 파일의 투영 벽 조인 관계를 한 번 훑었는가
        self._eave_mats: dict[str, dict] = {}   # 지붕 id -> {처마 부속 종류: 재료 이름} (W2 아홉 번째 PR, 마지막 투영의 값)
        self._sweep_mats: dict[str, dict] = {}  # 벽 id -> {스윕 부속 이름표: 재료 이름} (W2 서른한 번째 PR, 마지막 투영의 값)
        self.container_of: dict[str, str] = {}  # 요소 id -> 현재 담긴 층 id (투영 상태)
        self._mats: dict[str, Any] = {}         # 재료 이름 -> 엔티티
        self._appearance: dict[str, tuple] = {}   # 재료 외관 정의(W2 다섯 번째 PR): 재료 이름 -> (r,g,b,투명도,광택). 엔진이 정의 행에서 맞춘다
        # 패밀리 투영 상태(S4): 요소 종류, 타입별 IfcRelDefinesByType, 인스턴스의 타입, 평면 문맥(필요할 때만 만든다)
        self.kinds: dict[str, str] = {}
        self.typerels: dict[str, Any] = {}
        self._typerel_gid: dict[str, str] = {}  # 타입 id -> 타입 지정 관계의 GlobalId (가져온 파일의 값을 관계를 다시 만들 때도 유지한다)
        self.type_of: dict[str, str] = {}
        # 일괄 모드(검증용 임시 모델 전용): 층 담기·타입 관계 추가를 모았다가 flush_rels 에서 한 번에 한다. ifcopenshell 은 관계의
        # 대상 목록에 하나를 더할 때마다 목록 전체를 다시 쓰므로(O(N)) 같은 층·타입에 N개를 하나씩 넣으면 이차 시간이다.
        # 켜 두면 관계를 읽기 전에 flush_rels 를 불러야 한다.
        self.defer_rels = False
        self._bulk: dict | None = None   # 묶음 쓰기 장부(begin_bulk ~ end_bulk 사이): (태그, 층 id) -> _RelBulk. 꺼져 있으면 None
        self._pw: PsetWriter | None | bool = None   # 묶음 쓰기 중 의도 속성셋을 만드는 일괄 쓰기기(처음 필요할 때 만든다. 못 쓰는 파일이면 False)
        self._isobj: dict[str, bool] = {}   # IFC 클래스 -> IfcObject 인가(IsDefinedBy 가 있는가)
        self._pend_contain: dict[str, list] = {}   # 층 id -> 담을 요소들
        self._pend_type: dict[str, list] = {}      # 타입 id -> 타입 관계에 더할 인스턴스들
        self.type_maps: dict[str, Any] = {}   # 타입 id -> 지금 붙은 표현 지도의 키(몸체·평면 표현의 해시. 가져온 타입은 True = 키를 모른다). 같은 키면 지도를 다시 만들지 않는다
        self.plan_ctx: Any = None
        self._axis: Any = None                  # 'Axis' 하위 문맥(곡선 벽 W2 ARC-04 이 처음 쓸 때 찾거나 만든다)
        self._axis_own = False                  # 위 문맥을 이 쪽이 만들었는가(만든 것만 쓰는 표현이 없어지면 지운다)
        # 복원까지 실패해 IFC 쪽이 로그와 어긋났을 수 있으면 그 이유가 들어간다. 엔진이 이 표시를 보고 로그에서
        # 투영을 다시 만든다(만들지 못하면 쓰기를 거부한다). 예외를 삼키고 넘어가는 일은 없어야 한다.
        self.tainted: str | None = None
        self.empty_props: set = set()   # 값을 쓰기 전에 값이 비어 있던 속성 (요소, 속성셋, 이름): 되돌릴 때 빈 값으로 돌려놓는다
        self.defs_detached = False   # 그 가운데 결함 파일의 관계 떼기(_detach_defs)를 했는가
        self.detached_broken = False   # 깨진 지정 관계를 떼며 지웠다: 살아 있는 투영이 다시 연 것과 다를 수 있다(엔진이 IFC 를 내기 전에 다시 만든다)
        self.infra: set[str] = set()            # 코어가 만든 뼈대(site/building)의 GlobalId: 요소가 아니다
        self.base_ents: set[str] = set()        # 가져온 파일의 엔티티를 그대로 이어받은 요소 id (아직 이 세션에서 다시 만들지 않은 것)
        self._opening_gid: dict[str, str] = {}  # 문 id -> 개구부 GlobalId (가져온 파일의 값을 다시 투영해도 유지한다)
        self.pending_styles: dict[str, list] = {}   # 지우기를 되돌린 요소 id -> 새 몸체 솔리드에 입힐 스타일 스냅숏
        # 뷰·주석 정의(ADR-0015): IfcProject 의 속성셋 DoBIM_Defs 에서 이 모델이 소유한 속성(이름 = 요소 id)의 현재 텍스트.
        # 소유하지 않은 속성(되살리지 않은 외래·손상 정의)은 건드리지 않는다. 정의가 하나도 없으면 속성셋도 만들지 않는다(정의 없는 프로젝트의 IFC 는 그대로다).
        self._defs_text: dict[str, str] = {}
        # 가져온 파일에 있던, 이 모델이 소유하지 않은 정의 속성의 원본: {이름: (값 타입 이름, 값) | None(단일값 속성이 아니라 복원 불가)}.
        # 같은 id 의 정의를 새로 만들면 이 속성을 덮어쓰고, 그 정의가 사라지면(지우기·되돌리기) 원본을 되돌려 놓는다 → 경로와 무관하게 결과가 같다.
        self._ext_defs: dict[str, tuple | None] = {}
        # 공유 좌표(W2 마흔다섯 번째 PR, COL-06): 처음 읽은 IfcMapConversion·TrueNorth·RefElevation 상태와 마지막으로 맞춘 설정(ifc_georef.py)
        self._geo: Any = None
        self._geo_sig: Any = None
        self._ll0: Any = None   # 연 직후 잰 뼈대 대지 위경도 기준(W2 쉰 번째 PR, ifc_georef.snapshot_latlong). 가져온 파일만 있다
        if base is not None:
            self._open_base(base)
            return
        f = api_project.create_file(version="IFC4")
        self.f = f
        proj = api_root.create_entity(f, ifc_class="IfcProject", name="dobim")
        # 단위는 순서를 고정해 직접 만든다. assign_unit 기본값은 프로세스마다 순서가 달라 파일 바이트가 흔들린다.
        api_unit.assign_unit(f, units=[api_unit.add_si_unit(f, unit_type="LENGTHUNIT", prefix="MILLI"),
                                       api_unit.add_si_unit(f, unit_type="AREAUNIT"),
                                       api_unit.add_si_unit(f, unit_type="VOLUMEUNIT")])
        model = api_context.add_context(f, context_type="Model")
        self._body = api_context.add_context(f, context_type="Model", context_identifier="Body",
                                             target_view="MODEL_VIEW", parent=model)
        site = api_root.create_entity(f, ifc_class="IfcSite", name="Site")
        bldg = api_root.create_entity(f, ifc_class="IfcBuilding", name="Building")
        for e, label in ((proj, "project"), (site, "site"), (bldg, "building")):
            e.GlobalId = derived_guid(project_guid, label)
        site.ObjectPlacement = self._placement(None)
        bldg.ObjectPlacement = self._placement(site.ObjectPlacement)
        api_aggregate.assign_object(f, products=[site], relating_object=proj)
        api_aggregate.assign_object(f, products=[bldg], relating_object=site)
        self.building = bldg
        self.site_root = site                   # 대지 요소(site 종류)가 집합될 뼈대 대지
        self.infra = {site.GlobalId, bldg.GlobalId}

    # ------------------------------------------------------------ 외래 기반 (S2)
    index_ok = True   # 역참조 색인을 믿을 수 있는가: 가져온 원본에 문제가 있던 프로젝트만 엔진이 False 로 둔다(validate_fast.run)

    def _open_base(self, data: bytes) -> None:
        """가져온 파일을 작업 사본으로 연다. 요소는 GlobalId 로 찾아 쓰고(create_identity), 파일 자체는 건드리지 않는다."""
        self.f = open_ifc_bytes(data)
        clean_relations(self.f, data)
        self._body = None
        sk = detect_skeleton(self.f)
        if sk is not None:
            self.infra = {sk[0].GlobalId, sk[1].GlobalId}
        blds = self.f.by_type("IfcBuilding")
        self.building = sk[1] if sk is not None else (blds[0] if blds else None)
        self.site_root = sk[0] if sk is not None else None
        from dobim_core import ifc_georef as GEO
        self._ll0 = GEO.snapshot_latlong(self.f, self.site_root)   # 투영·정의 동기화가 대지를 고치기 전의 위경도(세션 순서와 무관한 기준)
        self._by_gid = {e.GlobalId: e for e in self.f.by_type("IfcProduct")}
        # 패밀리 타입(IfcTypeObject): 가져오기가 의도를 복원한 타입(ftype)만 요소가 된다. 요소가 아닌 타입은 파일에 그대로 남아야 하므로
        # 제품 색인(_by_gid, prune 이 요소 아닌 것을 지운다)과 따로 둔다
        self._types_by_gid = {e.GlobalId: e for e in self.f.by_type("IfcTypeObject") if getattr(e, "GlobalId", None)}
        self._orig_ids = frozenset(self._by_gid) | frozenset(self._types_by_gid)   # 파일을 열 때 있던 것: 지웠다가 되살릴 때는 새 저작이 아니다
        for m in self.f.by_type("IfcMaterial"):
            self._mats.setdefault(m.Name, m)
        # 평면 기호 문맥('Plan' 하위 문맥 FootPrint): 파일에 이미 있으면 그것을 쓴다(패밀리 투영이 중복해서 만들지 않게)
        for c in self.f.by_type("IfcGeometricRepresentationSubContext"):
            if c.ContextType == "Plan" and c.ContextIdentifier == "FootPrint" and c.TargetView == "PLAN_VIEW":
                self.plan_ctx = c
                break

    @property
    def body(self):
        """투영이 쓰는 Body 하위 컨텍스트. 외래 파일이면 처음 필요할 때 찾거나 만든다."""
        if self._body is None:
            f = self.f
            for c in f.by_type("IfcGeometricRepresentationSubContext"):
                if c.ContextIdentifier == "Body" and c.ContextType == "Model" and c.TargetView == "MODEL_VIEW":
                    self._body = c
                    break
            else:
                parents = [c for c in f.by_type("IfcGeometricRepresentationContext")
                           if not c.is_a("IfcGeometricRepresentationSubContext") and c.ContextType == "Model"]
                parent = parents[0] if parents else api_context.add_context(f, context_type="Model")
                self._body = api_context.add_context(f, context_type="Model", context_identifier="Body",
                                                     target_view="MODEL_VIEW", parent=parent)
        return self._body

    def require_authoring(self) -> None:
        """외래 기반 파일에 저작 요소를 새로 만들 수 있는지(건물이 있고 단위가 mm). 투영 값이 mm 이기 때문이다."""
        if self.building is None:
            raise DobimError("UNSUPPORTED", "건물(IfcBuilding)이 없는 파일에는 저작 요소를 추가할 수 없다")
        try:
            scale = uunit.calculate_unit_scale(self.f)
        except Exception:
            scale = None
        if scale is None or abs(scale - 0.001) > 1e-9:
            raise DobimError("UNSUPPORTED", "길이 단위가 밀리미터가 아닌 파일에는 저작 요소를 추가할 수 없다")

    def prune(self, import_types: frozenset | set = frozenset()) -> None:
        """가져온 뒤 지워진 저작 요소의 엔티티를 작업 사본에서 없앤다(요소·뼈대·저작 문의 개구부가 아닌 제품).
        import_types = 시작 상태 기록(seq 0)에 요소(ftype)로 들어 있던 패밀리 타입의 id: 지금 요소가 아니면 지워진 것이다.
        요소로 들어오지 않은 타입(외래 타입)은 제품이 아니므로 건드리지 않는다."""
        keep = (set(self.ents) | self.infra | {o.GlobalId for o in self.openings.values()}
                | {p.GlobalId for ps in self.parts.values() for p in ps.values()} | self.grid_owned_gids())   # 통심선 IfcGrid(W2 열 번째 PR)는 정의 동기화가 맞춘다
        gone = [g for g in self._by_gid if g not in keep]
        mats, lsets = [], []
        for g in sorted(gone, key=lambda g: (not self._by_gid[g].is_a("IfcOpeningElement"), g)):
            try:
                e = self.f.by_guid(g)
            except RuntimeError:
                continue
            if e.is_a("IfcOpeningElement"):
                api_feature.remove_feature(self.f, feature=e)
            else:
                for rel in list(getattr(e, "HasOpenings", None) or ()):   # 지워진 호스트 벽에 뚫렸던 개구부는 remove_product 가 함께 지운다: 아직 있는 문·창이 쥔 개구부(self.openings)에서
                    op = getattr(rel.RelatedOpeningElement, "id", lambda: 0)()   # 먼저 뺀다(remove_identity 와 같다). 안 빼면 분할로 다른 벽에 옮겨진 문을 투영할 때 이미 없는 개구부를 또 지우려다 터진다
                    for d, o in list(self.openings.items()):
                        if o.id() == op:
                            self._unproject_door(d)
                            self.base_ents.discard(d)
                if e.is_a("IfcCurtainWall"):
                    mats += self._drop_cw_material_rels(g)
                m = ue.get_material(e, should_inherit=False)
                if our_usage(m):
                    lsets.append(usage_set(m))
                elif m is not None:
                    mats.append(m)
                self._remove_product(e)
        for m in mats:   # 지운 요소만 쓰던 재료는 세션 안에서 지울 때와 같이 없앤다(다시 열어도 같은 해시)
            try:
                self._gc_material(m)
            except RuntimeError:
                pass   # 이미 지워졌다
        for ls in lsets:
            try:
                self._drop_layer_set(ls)
            except RuntimeError:
                pass
        for g in gone:   # 지운 엔티티를 가리키는 낡은 참조가 남으면 지우기를 되돌릴 때 이미 지워진 엔티티를 이어받는다
            self._by_gid.pop(g, None)
        for g in sorted(import_types - set(self.ents)):   # 제품(인스턴스)을 먼저 지운 뒤라 타입에 매달린 지정 관계는 비어 있다
            t = self._types_by_gid.pop(g, None)
            if t is not None:
                self._remove_product(t)
        # 인스턴스를 모두 지워 대상이 빈 타입 관계는 위에서 파일에서도 지워졌다: 장부(typerels)에서도 뺀다. 안 빼면 이 타입의 새 인스턴스가 사라진 관계에 이어져
        # 인스턴스의 역참조가 지워진 엔티티를 가리키는 IFC 가 된다(GlobalId 는 _typerel_gid 에 남아 새 관계가 같은 값을 쓴다)
        for tid, rel in list(self.typerels.items()):
            try:
                self.f.by_id(rel.id())
            except RuntimeError:
                self.typerels.pop(tid, None)

    def _drop_cw_material_rels(self, eid: str) -> list:
        """지워진 커튼월의 부속 재료 지정 관계(GlobalId = part_guid)를 지우고 그 재료들을 돌려준다. 보통은 부속을 지울 때 함께 가지만, 대상이 빈 채 들어온
        관계(결함 파일)는 남는다: 살아 있는 세션의 지우기(_cw_rels)는 GlobalId 로 찾아 지우므로 다시 열 때도 같게 지운다(W2 백열두 번째 PR)."""
        mats = []
        for c in sorted(self.CW_MATERIALS):
            try:
                r = self.f.by_guid(part_guid(eid, f"material:{c}"))
            except RuntimeError:
                continue
            if r.is_a("IfcRelAssociatesMaterial") and not r.RelatedObjects:
                if r.RelatingMaterial is not None:
                    mats.append(r.RelatingMaterial)
                self.f.remove(r)
        return mats

    def _remove_product(self, e) -> None:
        """제품을 지우고, 그 때문에 대상이 비게 된 외래 관계(분류·문서·그룹 등)도 지운다(빈 관계는 IFC 로 유효하지 않다).
        제품이 관계의 필수 단일 속성(예: IfcRelCoversBldgElements.RelatingBuildingElement)이었다면 관계도 쓸모없어지므로 지운다:
        ifcopenshell 의 remove_product 는 덮개 관계처럼 모르는 관계에는 그 속성을 비운 채(IFC4 `Attribute not optional` 위반) 남긴다.
        지우는 요소의 관계는 지우기 전 스냅숏(capture_attachments)이 떠 두므로 되돌리면 그대로 되살아난다."""
        f = self.f
        self._bulk_sync_all()   # 묶음 쓰기 중이면 모아 둔 관계 목록 갱신을 먼저 쓴다(지우기가 목록을 읽고 고친다)
        if self._pend_type or self._pend_contain:
            self.flush_rels()
        rels = []   # (관계 엔티티 번호, 지우는 제품을 가리키던 단일 속성 이름들)
        if self.base_mode:
            for r in f.get_inverse(e):
                if r.is_a("IfcRelationship") and not _is_core_rel(r):
                    rels.append((r.id(), [k for k in _single_attrs(f.schema_identifier, r.is_a()) if getattr(r, k) == e]))   # 집합 속성은 읽지 않는다(대상이 수만 개인 관계도 있다)
        named = _named_profiles(e)
        self._drop_foreign_history(e)
        self._leave_shared_psets(e)
        try:
            api_root.remove_product(f, product=e)
        except (RuntimeError, AttributeError) as ex:   # 결함 파일: 속성셋·재료 값이 틀리거나 비었으면 라이브러리가 그것을 치우다 멈춘다. 그 지정만 먼저 떼고 다시 지운다
            if not _broken_value(ex):
                raise
            self._detach_defs(e)
            api_root.remove_product(f, product=e)
        for i in named:   # 이름 있는 프로필은 ifcopenshell 이 프로필 라이브러리로 보고 남긴다: 이 요소만 쓰던 것이면 고아로 남지 않게 치운다(새로 연 엔진에는 없다)
            try:
                pr = f.by_id(i)
            except RuntimeError:
                continue
            if not f.get_inverse(pr):
                pos = getattr(pr, "Position", None)
                f.remove(pr)
                if pos is not None and not f.get_inverse(pos):
                    ue.remove_deep2(f, pos)
        for i, held in rels:
            try:
                r = f.by_id(i)
            except RuntimeError:
                continue
            info = r.get_info(recursive=False)
            if (any(isinstance(v, tuple) and not v and k.startswith("Related") for k, v in info.items())
                    or any(info.get(k) is None and not _attr_optional(f.schema_identifier, r.is_a(), k) for k in held)):
                ue.remove_deep2(f, r)

    def _leave_shared_psets(self, e) -> None:
        """지우는 제품만 담은 속성 관계가 다른 관계·타입도 쓰는 속성셋을 가리키면 그 관계만 먼저 지운다(W2 백열다섯 번째 PR, baseline.md 174절).
        라이브러리의 remove_pset 은 관계마다의 대상 수만 보아, 관계를 나눠 둔 공유 속성셋을 통째로 지워 다른 요소의 속성까지 없앤다."""
        if not self.base_mode:
            return
        f = self.f
        for r in list(getattr(e, "IsDefinedBy", None) or ()):
            if not r.is_a("IfcRelDefinesByProperties") or len(r.RelatedObjects or ()) != 1:
                continue
            ps = r.RelatingPropertyDefinition
            if isinstance(ps, ifcopenshell.entity_instance) and ps.is_a("IfcPropertySet") and f.get_total_inverses(ps) > 1:
                history = r.OwnerHistory
                f.remove(r)
                if isinstance(history, ifcopenshell.entity_instance) and history.is_a("IfcOwnerHistory") and not f.get_total_inverses(history):
                    ue.remove_deep2(f, history)

    def _drop_foreign_history(self, e) -> None:
        """결함 파일: 속성·재료 지정 관계의 OwnerHistory 자리에 다른 개체가 들어 있으면 그 자리를 비운다. 라이브러리는 대상이 비게 된 관계의 '이력'을
        깊게 지우므로, 자리에 든 것이 자기 자신이면 지우던 제품까지 없애고 멈추고, 다른 속성 관계면 그 속성을 잃는다.
        제품을 지우는 길과 재료를 떼는 길(element.delete 는 재료를 먼저 뗀다)이 모두 지나야 살아 있는 세션과 다시 연 세션이 같다."""
        for r in self.f.get_inverse(e):
            if (r.is_a("IfcRelDefinesByProperties") or r.is_a("IfcRelAssociatesMaterial")) and _foreign_history(r):
                r.OwnerHistory = None

    def _detach_defs(self, e, removing: bool = True) -> None:
        """요소를 속성 정의·재료 지정 관계에서만 뺀다(대상이 비면 관계를 지운다). 속성셋·재료 개체는 읽지 않는다(값이 깨져 있을 수 있다).
        removing=False(재료만 바꾸거나 뗄 때)는 재료 관계만 건드린다: 요청받지 않은 속성 지정은 그대로 둔다(W2 백열여섯 번째 PR, baseline.md 175절)."""
        f = self.f
        kinds = ("IfcRelDefinesByProperties", "IfcRelAssociatesMaterial") if removing else ("IfcRelAssociatesMaterial",)
        self.detached_broken = True
        self.defs_detached = True   # 결함 파일: 어느 요소의 읽기가 달라지는지 좁힐 수 없다(Engine._settle)
        for r in list(f.get_inverse(e)):
            mine = any(r.is_a(k) for k in kinds)
            # GlobalId 자리에 다른 개체·값이 든 관계는 라이브러리가 지우지 못한다: 요청받은 일에 걸린 것만 번호에서 만든 값으로 바꾼다
            if (mine or removing and r.is_a("IfcRelationship")) and not isinstance(r.GlobalId, str):
                r.GlobalId = part_guid(str(e.GlobalId), f"guid:{r.id()}")
            if mine:
                rest = [x for x in (r.RelatedObjects or ()) if x != e]
                if rest:
                    r.RelatedObjects = rest
                else:
                    f.remove(r)

    # ------------------------------------------------------------ 저수준 도우미
    def _placement(self, rel_to, origin=(0.0, 0.0, 0.0), xdir=(1.0, 0.0, 0.0)):
        f = self.f
        return f.createIfcLocalPlacement(rel_to, f.createIfcAxis2Placement3D(
            f.createIfcCartesianPoint([float(v) for v in origin]), f.createIfcDirection([0.0, 0.0, 1.0]),
            f.createIfcDirection([float(v) for v in xdir])))

    def _mk(self, cls: str, *vals):
        """`f.create_entity(cls, *vals)` 와 같은 엔티티를 더 싸게 만든다(속성 값을 위치 순서로, None 은 건너뛴다: 새 엔티티의 속성은 이미 비어 있다).
        create_entity 는 호출마다 파이썬 쪽에서 속성 이름 해석·되돌리기 기록 확인·값마다 래퍼 속성 접근을 해 한 번에 약 10µs 인데, 투영은 요소마다 이런 엔티티를
        수십 개 만든다. 같은 엔티티를 같은 순서로 만들어 STEP 번호·내용이 같다(시험이 파일 바이트로 견준다). 되돌리기 기록 중이거나 이 라이브러리에 빠른 값 쓰기가
        없으면 예전 경로(create_entity)로 간다."""
        f = self.f
        if not _RAW_SET or f.transaction is not None:
            return f.create_entity(cls, *vals)
        e = f.create(cls)
        sv = e.set_attribute_value_py
        i = 0
        for v in vals:
            if v is not None:
                sv(i, v)
            i += 1
        return e

    def _set(self, e, name: str, value) -> None:
        """`setattr(e, name, value)` 와 같다. 래퍼의 속성 접근(이름 해석·되돌리기 기록 확인에 파일 래퍼를 두 번 만든다, 호출당 약 7µs)을 건너뛰어 더 싸다.
        되돌리기 기록 중이거나 빠른 쓰기가 없거나 이 클래스에 없는 속성이면 setattr 로 간다(같은 오류가 난다)."""
        if _RAW_SET and self.f.transaction is None:
            i = e.get_argument_index(name)
            if i != 0xFFFFFFFF:
                e.set_attribute_value_py(i, value)
                return
        setattr(e, name, value)

    def _place(self, e, rel_to, origin, xdir):
        """배치를 (다시) 지정한다. 배치 엔티티는 유지해 이를 참조하는 다른 요소의 관계가 끊기지 않는다."""
        f = self.f
        mk = self._mk
        axis = mk("IfcAxis2Placement3D", mk("IfcCartesianPoint", [float(v) for v in origin]),
                  mk("IfcDirection", [0.0, 0.0, 1.0]),
                  mk("IfcDirection", [float(v) for v in xdir]))
        pl = e.ObjectPlacement
        if pl is None:
            self._set(e, "ObjectPlacement", mk("IfcLocalPlacement", rel_to, axis))
            return
        old = pl.RelativePlacement
        prev = pl.PlacementRelTo
        pl.PlacementRelTo = rel_to
        pl.RelativePlacement = axis
        if old is not None:
            ue.remove_deep2(f, old)
        if prev is not None and prev != rel_to and not f.get_total_inverses(prev):
            # 호스트를 옮겨 탄 요소(분할로 다른 벽에 옮겨진 문 등): 옛 호스트가 이미 지워졌다면(remove_product 는 다른 배치가 가리키는 배치를 남긴다)
            # 그 배치를 이제 아무도 가리키지 않으니 치운다. 안 치우면 라이브에만 고아 배치가 남는다(새로 연 엔진에는 없다)
            ue.remove_deep2(f, prev)

    def attach_opening(self, op, wall, filled, origin, xdir) -> None:
        """이미 `_place` 로 배치를 놓은 새 개구부 `op` 를 호스트 `wall` 에 잇고(IfcRelVoidsElement) `filled`(문·창)로 채운 뒤, 배치 값을 입력(origin·xdir)으로 되돌려 놓는다.

        ifcopenshell 의 `feature.add_feature` 는 개구부에 이미 배치가 있으면 그 배치를 4x4 행렬로 왕복 재계산해
        (`edit_object_placement(matrix=get_local_placement(…))`: 단위 변환·역행렬·방향 재정규화) 새 `IfcLocalPlacement` 로 갈아 끼운다. 이 왕복이 점 좌표·방향
        비율의 마지막 자리에 잡음(1e-13 안팎)을 넣어, 같은 값을 `_place` 로 제자리 수정한 라이브 엔진과 파일에서 새로 투영한 엔진의 개구부 배치가 비트까지
        달랐다(호스트 벽이 대각선·곡선·소수 좌표이거나 옮겨진 경우, baseline.md 158절). 그래서 관계를 이은 뒤 갈아 끼워진 배치의 점·방향 값을 입력 값 그대로 다시 쓴다.
        엔티티를 새로 만들거나 지우지 않고 값만 쓰므로 STEP 번호 배정은 그대로(잡음이 없던 파일의 바이트는 변하지 않는다)이고, 라이브러리가 배치를 갈아 끼우든
        말든(행렬 왕복을 하든 건너뛰든) 결과 값이 같다. 문 본체(`_place` 만 한다)·제자리 수정과 같은 값이 된다."""
        f = self.f
        assert op.ObjectPlacement is not None, "attach_opening 은 `_place` 로 배치를 놓은 개구부에 쓴다"
        if self._bulk is not None and self._attach_fast(op, wall, filled, origin, xdir):
            return
        api_feature.add_feature(f, feature=op, element=wall)
        api_feature.add_filling(f, opening=op, element=filled)
        pl = op.ObjectPlacement
        if pl.PlacementRelTo != wall.ObjectPlacement:   # 라이브러리가 상위 배치를 다르게 잡았다면 `_place` 와 같게 바로잡는다
            pl.PlacementRelTo = wall.ObjectPlacement
        ax = pl.RelativePlacement
        ax.Location.Coordinates = tuple(float(v) for v in origin)
        ax.Axis.DirectionRatios = (0.0, 0.0, 1.0)
        ax.RefDirection.DirectionRatios = tuple(float(v) for v in xdir)

    def _attach_fast(self, op, wall, filled, origin, xdir) -> bool:
        """`attach_opening` 의 API 경로(add_feature·add_filling 뒤 값 다시 쓰기)와 같은 엔티티를 같은 순서로·같은 값으로 만든다. 묶음 쓰기 중에만 쓴다(소유자 기록이 없는
        IFC4·되돌리기 기록 없음이 확인된 파일: begin_bulk). 못 하면 False(아무것도 바꾸지 않았다: 호출 쪽이 API 경로로 간다).

        API 경로가 하는 일: (1) IfcRelVoidsElement 를 만든다 (2) 개구부의 배치를 4x4 행렬로 왕복 계산해 새 배치(점·방향 둘·축·IfcLocalPlacement)로 갈아 끼우고 옛 배치를 지운다
        (3) IfcRelFillsElement 를 만든다 (4) 그 값을 입력으로 되돌려 쓴다. (2)의 행렬 계산(호출당 열 번 안팎의 numpy 연산, 약 1ms)은 (4)가 결과를 덮어써 값에 영향이 없다:
        그래서 새 배치를 처음부터 입력 값으로 만들고 옛 배치를 같은 방식(remove_deep2)으로 지운다. STEP 번호는 엔티티를 만든 순서·개수가 정하므로(번호는 재사용하지 않는다) 같다.
        전제가 어긋나면(이미 관계가 있다, 옛 배치를 다른 곳이 참조한다 등) API 가 하는 일이 달라지므로 쓰지 않는다."""
        f = self.f
        old = op.ObjectPlacement
        rel_to = wall.ObjectPlacement
        if (rel_to is None or not old.is_a("IfcLocalPlacement") or op.VoidsElements or filled.FillsVoids
                or f.get_total_inverses(old) != 1 or old.RelativePlacement is None):
            return False
        guid_new = ifcopenshell.guid.new
        mk = self._mk
        mk("IfcRelVoidsElement", guid_new(), None, None, None, wall, op)
        point = mk("IfcCartesianPoint", [float(v) for v in origin])
        axis = mk("IfcAxis2Placement3D", point, mk("IfcDirection", [0.0, 0.0, 1.0]), mk("IfcDirection", [float(v) for v in xdir]))
        new = mk("IfcLocalPlacement", rel_to, axis)
        self._set(op, "ObjectPlacement", new)   # 옛 배치는 이제 개구부가 가리키지 않는다(API 경로는 비웠다가 다시 채운다: 결과 같음)
        self._set(old, "PlacementRelTo", None)
        # 옛 배치(`_place` 가 만든 점·방향 둘·축·배치)를 remove_deep2 와 같게 지운다. 그 다섯 엔티티가 서로에게만 참조되는 흔한 꼴이면 바로 지우고(remove_deep2 는
        # 하위 그래프를 훑는 파이썬 함수라 호출당 약 0.3ms), 아니면(다른 곳이 참조하는 하위 엔티티가 있다) remove_deep2 에 맡긴다
        oax = old.RelativePlacement
        parts = (oax.Location, oax.Axis, oax.RefDirection) if oax is not None and oax.is_a("IfcAxis2Placement3D") else None
        if (parts is not None and None not in parts and f.get_total_inverses(oax) == 1 and all(f.get_total_inverses(p) == 1 for p in parts)
                and len({p.id() for p in parts}) == 3):
            f.remove(old)
            f.remove(oax)
            for p in parts:
                f.remove(p)
        else:
            ue.remove_deep2(f, old)
        mk("IfcRelFillsElement", guid_new(), None, None, None, op, filled)
        return True

    def _solid(self, pts, depth, z0=0.0):
        mk = self._mk
        pl = mk("IfcPolyline", [mk("IfcCartesianPoint", [float(x), float(y)]) for x, y in list(pts) + [pts[0]]])
        prof = mk("IfcArbitraryClosedProfileDef", "AREA", None, pl)
        pos = mk("IfcAxis2Placement3D", mk("IfcCartesianPoint", [0.0, 0.0, float(z0)]), None, None)
        return mk("IfcExtrudedAreaSolid", prof, pos, mk("IfcDirection", [0.0, 0.0, 1.0]), float(depth))

    def _set_body(self, product, solid):
        """기존 표현이 있으면 항목만 교체한다. 표현·배치 엔티티는 유지해 다른 요소의 참조가 끊기지 않는다. solid 는 목록일 수 있다(스타일은 첫 항목에 입힌다)."""
        f = self.f
        items = list(solid) if isinstance(solid, (list, tuple)) else [solid]
        solid = items[0]
        shape = product.Representation
        if shape is None:
            mk = self._mk
            rep = mk("IfcShapeRepresentation", self.body, "Body", "SweptSolid", items)
            self._set(product, "Representation", mk("IfcProductDefinitionShape", None, None, [rep]))
            self._restore_style(product, solid)
            return
        rep = shape.Representations[0]
        old = list(rep.Items)
        rep.Items = items
        # 외부 도구가 몸체에 붙인 스타일(색)·레이어 지정은 새 솔리드로 옮긴다: 외형은 의도가 정한 형상이 아니라 요소가 가진 속성이다.
        # 형상이 실제로 바뀌어 다시 투영해도 스타일은 유지한다(항목이 여럿이면 첫 스타일만, 나머지는 버린다)
        moved = False
        for o in old:
            for st in list(o.StyledByItem or ()):
                if moved:
                    ue.remove_deep2(f, st)
                else:
                    st.Item = solid
                    moved = True
            for lay in [x for x in f.get_inverse(o) if x.is_a("IfcPresentationLayerAssignment")]:
                lay.AssignedItems = tuple(solid if x == o else x for x in lay.AssignedItems)
        for o in old:
            ue.remove_deep2(f, o)
        if not moved:
            self._restore_style(product, solid)

    def _restore_style(self, product, solid) -> None:
        """지우기를 되돌린 요소의 스타일 스냅숏이 있으면 새 솔리드에 입힌다(요소가 처음 투영될 때 한 번)."""
        pend = self.pending_styles.pop(product.GlobalId, None)
        if not pend:
            return
        rs = _Restorer(self.f, None)
        item = pend[0]
        styles = rs.build(item["styles"])
        if styles:
            self.f.createIfcStyledItem(solid, styles, item.get("name"))

    # ------------------------------------------------------------ 신원 (즉시)
    def _adopt_family_state(self, eid: str, kind: str, e) -> None:
        """가져온 파일의 패밀리 타입·인스턴스가 이미 갖고 있는 투영 상태(타입 지정 관계, 표현 지도 유무)를 이어받는다.
        이어받지 않으면 첫 재투영이 타입 지정 관계를 하나 더 만든다(같은 인스턴스가 관계 두 개에 걸린다)."""
        if kind == "finst":
            for r in _rels_of(e, self.f.get_inverse(e), "IsTypedBy", "IfcRelDefinesByType", "RelatedObjects"):
                tid = r.RelatingType.GlobalId
                self.type_of[eid] = tid
                self.typerels.setdefault(tid, r)
                self._typerel_gid.setdefault(tid, r.GlobalId)
                break
        elif kind == "ftype":
            if e.RepresentationMaps:
                self.type_maps[eid] = True
            for r in self.f.get_inverse(e):
                if r.is_a("IfcRelDefinesByType") and r.RelatingType == e:
                    self.typerels.setdefault(eid, r)
                    self._typerel_gid.setdefault(eid, r.GlobalId)
                    break

    def create_identity(self, eid: str, kind: str, ifc_class: str | None = None) -> None:
        f = self.f
        if self.base_mode:
            e = (self._types_by_gid if kind == "ftype" else self._by_gid).get(eid)
            if e is not None:   # 가져온 파일에 이미 있는 요소: 새로 만들지 않고 이어받는다
                self.kinds[eid] = kind
                self.ents[eid] = e
                self.base_ents.add(eid)
                if kind in ("space", "site"):   # 공간은 층에, 대지는 뼈대 대지에 집합(IfcRelAggregates)으로 분해된다
                    if e.Decomposes:
                        self.container_of[eid] = e.Decomposes[0].RelatingObject.GlobalId
                elif kind != "ftype":
                    c = ue.get_container(e, should_get_direct=True)
                    if c is not None:
                        self.container_of[eid] = c.GlobalId
                if kind in ("door", "finst"):
                    for r in f.get_inverse(e):
                        if r.is_a("IfcRelFillsElement") and r.RelatedBuildingElement == e and r.RelatingOpeningElement is not None:   # 빈 끝 = 깨진 파일
                            self.openings[eid] = r.RelatingOpeningElement
                            self._opening_gid[eid] = r.RelatingOpeningElement.GlobalId
                if kind in ("slab", "stair", "roof", "wall", "railing", "solid"):   # 난간 부재(W2 열세 번째 PR), 천장판 개구(W2 열네 번째 PR)
                    self._adopt_parts(eid, kind, e)
                elif kind == "curtwall":   # 커튼월 부속(W2 ARC-22)
                    self._cw_adopt(eid, e)
                self._adopt_family_state(eid, kind, e)
                return
            if kind == "foreign":
                raise DobimError("INTERNAL", f"가져온 파일에 외래 요소가 없다: {eid}")
            # 가져온 파일에 있던 요소를 되살리는 것(지우기 되돌리기)은 새 저작이 아니다: 다시 연 세션은 그 요소를 이어받으므로 같게 만든다
            if eid not in self._orig_ids:
                self.require_authoring()
        e = api_root.create_entity(f, ifc_class=IFC_CLASS.get(kind) or ifc_class)
        self.kinds[eid] = kind
        e.GlobalId = eid
        if kind == "level" and self.building is not None:   # 건물이 없는 파일의 층은 되살릴 때만 여기에 온다
            api_aggregate.assign_object(f, products=[e], relating_object=self.building)
            e.ObjectPlacement = self._placement(self.building.ObjectPlacement)
        self.ents[eid] = e

    # 만들 때 기본값을 더 채우는 클래스(ifcopenshell.api.root.create_entity 의 handle_4_defaults 가 만지는 것). 이 클래스는 일괄 경로가 맡지 않는다
    _IDENTITY_DEFAULTED = ("IfcElementType", "IfcDoorStyle", "IfcWindowStyle", "IfcDoorType", "IfcWindowType", "IfcFurnitureType")

    def _identity_bulk_ok(self) -> bool:
        """신원을 `f.create_entity` 로 바로 만들어도 `api_root.create_entity` 와 같은 엔티티가 나오는 파일인가.
        API 는 IFC4 에서 사람·조직(IfcPersonAndOrganization)과 응용(IfcApplication)이 모두 있을 때만 소유자 기록을 붙이므로(create_owner_history),
        둘 중 하나라도 없으면 GlobalId 만 채운 엔티티가 같다. 외래 기반(가져온 파일의 이어받기)·되돌리기 기록 중에는 예전 경로로 간다."""
        f = self.f
        return (not self.base_mode and f.schema_identifier == "IFC4" and f.transaction is None
                and not f.by_type("IfcPersonAndOrganization") and not f.by_type("IfcApplication"))

    def create_identities(self, items) -> None:
        """신원을 요소마다 `create_identity` 로 만든 것과 같은 결과(STEP 번호·순서·내용)를 낸다. items = [(요소 id, 종류, IFC 클래스), ...] 순서 그대로.
        요소마다 `api_root.create_entity` 를 부르는 비용(래퍼·소유자 기록 조회·기본값 판정, 호출당 약 100µs)이 5만 요소 모델을 여는 시간의 대부분이었다.
        클래스마다 첫 요소는 예전 경로로 만들어 기본값을 더 채우는 클래스인지 확인하고, 아니면 같은 클래스의 나머지는 GlobalId 만 채워 바로 만든다
        (API 가 하는 일은 소유자 기록 없음·`Name = None`(이미 비어 있음)·기본값 없음뿐이라 같은 엔티티다: 시험이 STEP 텍스트까지 대조한다)."""
        fast = self._identity_bulk_ok() and hasattr(ifcopenshell.entity_instance, "set_attribute_value_py")
        make = self.f.create
        plain: dict[str, bool] = {}   # IFC 클래스 -> 일괄로 만들어도 되는가
        kinds, ents = self.kinds, self.ents
        for eid, kind, ifc_class in items:
            if fast and kind != "level":
                cls = IFC_CLASS.get(kind) or ifc_class
                if plain.get(cls):
                    e = make(cls)
                    e.set_attribute_value_py(0, eid)   # IfcRoot 의 첫 속성이 GlobalId 다(아래 판정이 IfcRoot 인 클래스만 통과시킨다)
                    ents[eid] = e
                    kinds[eid] = kind
                    continue
                self.create_identity(eid, kind, ifc_class)
                if cls not in plain:
                    e = ents[eid]
                    plain[cls] = e.is_a("IfcRoot") and not any(e.is_a(c) for c in self._IDENTITY_DEFAULTED)
                continue
            self.create_identity(eid, kind, ifc_class)

    def _mapped_by_others(self, t) -> bool:
        """타입 t 의 표현 지도를 패밀리 인스턴스가 아닌 제품(다른 도구가 만든 요소)의 매핑 항목이 쓰는가."""
        f = self.f
        for m in t.RepresentationMaps or ():
            for it in f.get_inverse(m):
                if not it.is_a("IfcMappedItem"):
                    continue
                for rep in f.get_inverse(it):
                    for shape in (getattr(rep, "OfProductRepresentation", None) or ()) if rep.is_a("IfcRepresentation") else ():
                        for owner in getattr(shape, "ShapeOfProduct", None) or ():
                            if self.kinds.get(owner.GlobalId) != "finst":
                                return True
        return False

    def remove_identity(self, eid: str) -> list:
        """요소의 IFC 신원을 지운다. 벽이면 그 벽에 뚫린 개구부가 (ifcopenshell 의 remove_product 로) 함께 사라지므로,
        그 개구부를 투영 상태(self.openings)에서도 먼저 뺀다: 안 그러면 다음 투영이 이미 없는 개구부를 또 지우려다 터진다
        (분할로 문이 새 벽으로 옮겨진 뒤 투영하고 분할을 undo 하면 새 벽이 지워지는 경로). 개구부를 잃은 문 id 목록을 돌려주면
        엔진이 그 문의 투영 스탬프를 지워 다음 투영 때 다시 만들게 한다(스펙이 되돌아와도 스탬프가 같아 건너뛰는 일을 막는다)."""
        f = self.f
        e = self.ents[eid]
        self._unproject_door(eid)
        if self.kinds.get(eid) == "curtwall":   # 커튼월 부속(멀리언·패널, W2 ARC-22)과 집합·재료 관계
            self._cw_sync(eid, None)
            self._cw_axis.pop(eid, None)
            self._cw_mats.pop(eid, None)
        if eid in self.parts:   # 부속(단 묶음·층참·슬래브 구멍)이 먼저 간다
            self._sync_parts(eid, {})
            self._sync_sweep_mats(eid, {})   # 벽 스윕 부속의 재료 지정(W2 서른한 번째 PR). 스윕이 없으면 아무것도 하지 않는다
        self._gc_names(self._eave_mats.pop(eid, None) or {})
        lost = []
        for rel in list(getattr(e, "HasOpenings", None) or ()):
            op = getattr(rel.RelatedOpeningElement, "id", lambda: 0)()   # 엔티티 래퍼는 접근할 때마다 새로 만들어지므로 번호로 비교한다
            for d, o in list(self.openings.items()):
                if o.id() == op:
                    self._unproject_door(d)
                    self.base_ents.discard(d)   # 개구부를 잃었다: 가져온 엔티티가 그대로 유효하다는 가정(투영 건너뛰기)이 깨졌으니 다시 투영해야 한다
                    lost.append(d)
        kind = self.kinds.get(eid)
        if kind == "finst":
            fp.unproject_inst(self, eid)
        elif kind == "ftype":
            # 타입을 지우면 표현 지도가 사라져, 아직 이 타입을 가리키는 인스턴스의 매핑 항목이 끊긴다. 평소에는 인스턴스가 없을 때만 타입을 지우지만
            # family.type.delete(W2 마흔아홉 번째 PR)는 같은 실행에서 인스턴스를 다른 유형으로 옮기고 지운다: dry_run·실패 롤백은 투영 없이 되돌리므로
            # 인스턴스 스탬프가 그대로라 끊긴 채 남는다. 이 타입을 가리키던 인스턴스를 알려 다시 투영하게 한다(인스턴스가 없으면 아무 일도 없다)
            users = sorted(i for i, t in self.type_of.items() if t == eid)
            for d in users:
                self.base_ents.discard(d)
            lost += users
            # 다른 도구가 만든 요소가 이 타입의 표현 지도를 매핑해 그리면 지도를 여기서 먼저 지우지 않는다: 지도만 지우면 그 매핑 항목의 MappingSource 가
            # 빈 채 남아(무효 IFC) 다시 연 결과와 갈라진다. 아래 _remove_product 가 다시 열 때(prune)와 같은 길로 지도와 그 매핑 표현을 함께 치운다
            fp.unproject_type(self, eid, keep_maps=self.base_mode and self._mapped_by_others(e))
        cur_mat = ue.get_material(e, should_inherit=False)
        lset = usage_set(cur_mat) if our_usage(cur_mat) else None
        self._remove_product(e)   # 실패하면 ents 가 그대로라 상태가 설명 가능하다(순서: 지운 뒤에 목록에서 뺀다)
        if self._axis is not None:   # 마지막 곡선 벽을 지웠으면 그 축 문맥도 치운다
            self._gc_axis_ctx()
        if self._wc_idx:   # 벽 조인 연결(W2 아흔두 번째 PR)은 remove_product 가 함께 지웠다: 상태에서도 뺀다(되돌려 벽이 돌아오면 다음 투영이 다시 만든다)
            self._wc_forget(eid)
        if lset is not None:   # 요소와 함께 사라진 코어 층 구성(고아)을 치운다: 재료 목록이 상태의 함수여야 한다
            self._drop_layer_set(lset)
        self.ents.pop(eid)
        self.kinds.pop(eid, None)
        self.container_of.pop(eid, None)
        self.base_ents.discard(eid)
        self._opening_gid.pop(eid, None)
        self.pending_styles.pop(eid, None)
        if self.base_mode:
            self._by_gid.pop(eid, None)   # 지운 엔티티를 실행 취소가 이어받지 않게
            self._types_by_gid.pop(eid, None)
        return sorted(lost)

    # ------------------------------------------------------------ 외래 부속 (S2)
    def capture_attachments(self, eid: str) -> dict | None:
        """지우기 전에 요소에 매달린 외래 부속(타입·수량 세트·분류·복합 재료 등의 관계, 몸체 스타일, 개구부 GlobalId)을 JSON 으로 뜬다.
        외래 기반 프로젝트에서만 의미가 있다. 없으면 None."""
        if not self.base_mode:
            return None
        f, e = self.f, self.ents[eid]
        kind = self.kinds.get(eid)
        # 패밀리 인스턴스의 타입 지정 관계와 패밀리 타입 자신의 지정 관계(인스턴스를 모은 것)는 투영 소유다
        own_type_rel = self.typerels.get(self.type_of.get(eid)) if kind == "finst" else self.typerels.get(eid) if kind == "ftype" else None
        own_parts = {p.id() for p in (self.parts.get(eid) or {}).values()}   # 투영 소유 부속(벽 스윕 덮개 등): 요소를 지울 때 부속과 그 관계가 먼저 사라지고 되돌리면 투영이 다시 만든다
        rels = []
        for r in f.get_inverse(e):
            if (r.is_a("IfcRelationship") and not _is_core_rel(r) and (own_type_rel is None or r.id() != own_type_rel.id())
                    and not _part_rel(r, own_parts)):
                t = _tree(f, r, e, top=True)
                try:   # 결함 파일의 관계(GlobalId·값 자리에 다른 개체가 든 것)는 글로 뜰 수 없다: 건너뛴다(다시 열 때는 원본 개체를 쓴다)
                    rels.append((json.dumps(t, sort_keys=True), t))
                except (TypeError, ValueError):
                    continue
        out: dict = {}
        if rels:
            out["rels"] = [t for _, t in sorted(rels, key=lambda x: x[0])]
        styles = []
        if not e.is_a("IfcTypeObject") and e.Representation is not None:   # 타입 객체는 몸체 표현이 아니라 표현 지도를 가진다(투영이 다시 만든다)
            for shape in e.Representation.Representations or ():
                for it in shape.Items or ():
                    for st in it.StyledByItem or ():
                        styles.append({"name": st.Name, "styles": [_tree(f, x, e) for x in st.Styles]})
        if styles:
            out["styles"] = styles
        op = self.openings.get(eid)
        # 되돌리기로 막 되살아나 아직 투영하지 않은 문·창은 개구부 엔티티가 없고 이어받을 GlobalId(_opening_gid)만 있다: 그것을 다시 떠 둔다
        # (안 그러면 투영 전에 다시 지우고 되돌릴 때 파일에 있던 개구부 GlobalId 를 잃어 새로 열기와 갈라진다)
        gid = op.GlobalId if op is not None else self._opening_gid.get(eid)
        if gid is not None and gid != opening_guid(eid):
            out["opening_gid"] = gid
        return out or None

    def restore_attachments(self, eid: str, blob: dict) -> None:
        """capture_attachments 가 뜬 부속을 되살린다(지우기를 되돌릴 때). 관계는 바로, 스타일은 몸체가 투영될 때 입힌다."""
        f, e = self.f, self.ents[eid]
        rs = _Restorer(f, e)
        for t in blob.get("rels", ()):
            try:
                self._restore_rel(rs, e, t)
            except _Missing:
                continue   # 가리키는 제품이 아직 없다: 그 제품의 부속이 되살아날 때 이 관계가 함께 만들어진다
            except (RuntimeError, TypeError, ValueError, AttributeError):   # 결함 파일의 관계: 스냅숏의 값을 그 자리에 다시 쓸 수 없다. 원본에서 다시 만든다
                self.detached_broken = self.defs_detached = True
        if blob.get("styles"):
            self.pending_styles[eid] = blob["styles"]
        if blob.get("opening_gid"):
            self._opening_gid[eid] = blob["opening_gid"]
        if blob.get("held"):   # 값 하나로 되살릴 수 없는 속성셋(held_psets): 여기서 만들지 않고 다음 flush 가 원본과 로그에서 투영을 다시 만든다
            self.detached_broken = True

    def _restore_rel(self, rs, e, t: dict) -> None:
        f = self.f
        try:
            ex = f.by_guid(t["gid"])
        except RuntimeError:
            ex = None
        if ex is not None:   # 다른 요소와 공유하던 관계가 남아 있다: 이 요소를 대상에 되돌려 넣는다
            for k, v in t["a"].items():
                if not _has_self(v):
                    continue
                cur = getattr(ex, k)
                if isinstance(v, list):
                    if e not in (cur or ()):
                        setattr(ex, k, list(cur or ()) + [e])
                elif cur != e:
                    setattr(ex, k, e)
            return
        kw = {k: rs.build(v) for k, v in t["a"].items()}
        kw["GlobalId"] = t["gid"]
        f.create_entity(t["t"], **kw)

    def foreign_voids(self, eid: str) -> list[str]:
        """벽을 뚫는 개구부 중 코어가 만들지 않은 것(외래)의 GlobalId. 벽을 지우면 이것들도 함께 지워진다."""
        e = self.ents[eid]
        own = {o.GlobalId for o in self.openings.values()} | {p.GlobalId for ps in self.parts.values() for p in ps.values()}
        return sorted(r.RelatedOpeningElement.GlobalId for r in self.f.get_inverse(e)
                      if r.is_a("IfcRelVoidsElement") and r.RelatingBuildingElement == e and r.RelatedOpeningElement is not None
                      and r.RelatedOpeningElement.GlobalId not in own)

    def foreign_typed(self, eid: str) -> list[str]:
        """패밀리 타입에 타입 지정(IfcRelDefinesByType)으로 붙은 요소 중 코어의 패밀리 인스턴스가 아닌 것(외래)의 GlobalId.
        타입을 지우면 이것들의 타입 지정이 사라진다."""
        e = self.ents[eid]
        own = {g for g, t in self.type_of.items() if t == eid}
        return sorted({o.GlobalId for r in self.f.get_inverse(e) if r.is_a("IfcRelDefinesByType") and r.RelatingType == e
                       for o in r.RelatedObjects if o.GlobalId not in own})

    def has_complex_material(self, eid: str) -> bool:
        """재료가 단일 IfcMaterial 이 아니다(층 구성·프로파일 등). 이름 하나로 되살릴 수 없어 부속 스냅숏이 맡는다."""
        m = ue.get_material(self.ents[eid], should_inherit=False)
        return m is not None and not m.is_a("IfcMaterial") and not our_usage(m)

    # ------------------------------------------------------------ 속성셋·재료 (정본)
    def get_psets(self, eid: str) -> dict:
        out = {}
        for name, props in ue.get_psets(self.ents[eid], psets_only=True, should_inherit=False).items():
            if name == INTENT_PSET:
                continue
            if self.f.by_id(props["id"]).is_a("IfcPreDefinedPropertySet"):   # 창 패널(24단계) 같은 정의 속성셋은 투영(의도)의 몫이다: 일반 속성으로 읽지 않는다
                continue
            out[name] = {k: plain(v) for k, v in props.items() if k != "id"}
        return out

    @staticmethod
    def _bulk_rel_kind(rel):
        """속성 관계 하나의 정의를 일괄 읽기가 맡을 수 있는 모양으로 푼다: (속성셋 이름, {속성: 값}) / _SKIP(get_psets 가 속성셋만 읽을 때 건너뛰는 것) / None(맡지 않는다).
        값은 ifcopenshell.util.element.get_properties 가 만드는 값과 같다: 단일 값(단위는 값에 영향이 없다)·열거·목록 속성이고, 값이 없으면 None 이다.
        속성셋을 get_info(recursive=True)(C++ 한 번)로 읽는다: 속성마다 이름·클래스·값을 파이썬 래퍼로 따로 읽는 것보다 4배 정도 빠르다.
        그 밖의 속성(범위·표·복합)·정의 속성셋·속성 정의 묶음·이름 없음·'id' 라는 이름·이름 겹침·속성이 하나도 없음은 None 이라 호출 쪽이 get_psets 로 읽는다."""
        ps = rel.RelatingPropertyDefinition
        if ps is None:
            return None
        cls = ps.is_a()
        if cls == "IfcElementQuantity":   # 수량 집합: get_psets(psets_only=True) 가 건너뛴다
            return _SKIP
        if cls != "IfcPropertySet":
            return None
        info = ps.get_info(recursive=True)
        name = info["Name"]
        if not isinstance(name, str):
            return None
        if name == INTENT_PSET:   # 투영이 소유하는 예약 속성셋: get_psets 가 건너뛴다
            return _SKIP
        props: dict = {}
        try:
            for p in info["HasProperties"] or ():
                pn = p["Name"]
                if not isinstance(pn, str) or pn == "id" or pn in props:
                    return None
                pc = p["type"]
                if pc == "IfcPropertySingleValue":
                    v = p["NominalValue"]
                    props[pn] = plain(v["wrappedValue"]) if v else None
                elif pc == "IfcPropertyEnumeratedValue":
                    vs = p["EnumerationValues"]
                    props[pn] = plain([v["wrappedValue"] for v in vs]) if vs else None
                elif pc == "IfcPropertyListValue":
                    vs = p["ListValues"]
                    props[pn] = plain([v["wrappedValue"] for v in vs]) if vs else None
                else:
                    return None
        except (KeyError, TypeError):   # 값이 뜻밖의 모양이면 맡지 않는다(get_psets 가 읽는다)
            return None
        return (name, props) if props else None

    def psets_bulk(self, eids) -> dict:
        """eids 각각의 get_psets 값을 한 번에 구한다(요소마다 부르지 않는다). 값은 요소마다 get_psets(eid) 와 같고(키 순서까지),
        IFC 에 없는 요소(ents 에 없음)는 {} 다(그래프 입력 로더와 같다). 속성 관계(IfcRelDefinesByProperties)를 한 번 훑어
        관계가 걸린 요소만 읽는다: 걸리지 않은 요소는 속성셋이 없다(관계가 하나도 없으면 훑지도 않는다). 관계마다 정의를 한 번만 읽고(여러 요소가 공유해도),
        흔한 모양(_bulk_rel_kind: 속성셋·수량 집합·예약 속성셋, 속성셋 이름이 겹치지 않음)은 get_psets 와 같은 값을 바로 만들고 나머지는 get_psets 로 읽는다.
        속성셋이 둘 이상이면 get_psets 가 요소의 IsDefinedBy 순서로 키를 쌓으므로 같은 순서로 쌓는다(관계 집합이 같지 않으면 get_psets).
        클래스가 제품인지는 클래스 이름마다 한 번만 묻는다(요소마다 is_a(이름)을 부르는 것보다 빠르다).
        캐시가 아니다: 부른 순간의 IFC 를 읽어 값을 돌려줄 뿐 아무것도 남기지 않는다."""
        ents = self.ents
        out: dict = {}
        objs: list = []   # (eid, 엔티티): 요소(제품)의 속성은 속성 관계로만 걸린다. 타입 객체 등은 직접 가진 속성셋이 있어 get_psets 에 맡긴다
        is_obj: dict = {}   # 클래스 이름 -> 제품(IfcObject)인가
        for e in eids:
            ent = ents.get(e)
            if ent is None:
                out[e] = {}
                continue
            c = ent.is_a()
            flag = is_obj.get(c)
            if flag is None:
                flag = is_obj[c] = ent.is_a("IfcObject")
            if flag:
                objs.append((e, ent))
            else:
                out[e] = self.get_psets(e)
        if not objs:
            return out
        rel_list = self.f.by_type("IfcRelDefinesByProperties")
        if not rel_list:   # 속성 관계가 하나도 없으면 어떤 제품도 속성셋이 없다
            for e, _ in objs:
                out[e] = {}
            return out
        want: dict = {ent.id(): (e, ent) for e, ent in objs}   # 엔티티 번호 -> (eid, 엔티티)
        kinds: dict = {}   # 관계 번호 -> _bulk_rel_kind (요소를 가리키는 관계만, 관계마다 한 번)
        rels: dict = {}    # 요소 번호 -> [관계 번호]
        for rel in rel_list:
            rid = None
            for o in rel.RelatedObjects or ():
                i = o.id()
                if i in want:
                    if rid is None:
                        rid = rel.id()
                        kinds[rid] = self._bulk_rel_kind(rel)
                    rels.setdefault(i, []).append(rid)
        for i, (e, ent) in want.items():
            rs = rels.get(i)
            if rs is None:
                out[e] = {}
                continue
            v = self._assemble_psets(ent, rs, kinds)
            out[e] = v if v is not None else self.get_psets(e)
        return out

    @staticmethod
    def _assemble_psets(ent, rs: list, kinds: dict) -> dict | None:
        """요소 하나의 속성 관계 번호(rs)를 get_psets 와 같은 {속성셋 이름: {속성: 값}} 로 쌓는다. 맡지 않는 모양이면 None."""
        if len(rs) > 1:
            have = set(rs)
            seq = [r for r in (r.id() for r in ent.IsDefinedBy) if r in have]   # IsDefinedBy 순서(get_psets 가 키를 쌓는 순서)
            if len(have) != len(rs) or len(seq) != len(rs):
                return None
            rs = seq
        res: dict = {}
        for rid in rs:
            k = kinds[rid]
            if k is None:
                return None
            if k is _SKIP:
                continue
            if k[0] in res:   # 같은 이름의 속성셋 둘: get_psets 는 합친다
                return None
            res[k[0]] = k[1]
        return res
    def materials_bulk(self, eids) -> dict:
        """eids 각각의 get_material 값을 한 번에 구한다: 재료 지정(IfcRelAssociatesMaterial)이 걸린 요소만 get_material 로 읽고
        나머지는 None 이다(재료가 없다. 재료 지정이 하나도 없으면 관계를 훑지도 않는다). IFC 에 없는 요소는 None(그래프 입력 로더와 같다). 아무것도 남기지 않는다."""
        ents = self.ents
        out: dict = {}
        objs: list = []
        is_def: dict = {}   # 클래스 이름 -> IfcObjectDefinition 인가(클래스마다 한 번만 묻는다)
        for e in eids:
            ent = ents.get(e)
            if ent is None:
                out[e] = None
                continue
            c = ent.is_a()
            flag = is_def.get(c)
            if flag is None:
                flag = is_def[c] = ent.is_a("IfcObjectDefinition")
            if flag:
                objs.append((e, ent))
            else:
                out[e] = self.get_material(e)
        if not objs:
            return out
        rel_list = self.f.by_type("IfcRelAssociatesMaterial")
        if not rel_list:
            for e, _ in objs:
                out[e] = None
            return out
        want: dict = {ent.id(): e for e, ent in objs}
        assoc: set = set()
        for rel in rel_list:
            for o in rel.RelatedObjects or ():
                i = o.id()
                if i in want:
                    assoc.add(i)
        for i, e in want.items():
            out[e] = self.get_material(e) if i in assoc else None
        return out

    def prop_map(self, pset: str, props: tuple) -> dict:
        """속성셋 pset 을 가진 요소 -> props 순서대로 속성 값(없으면 None)의 튜플 (W2 예순 번째 PR, 위상 표). 값은 글(IfcLabel·IfcText 등)만 받고 다른 형식은 None 이다.
        요소마다 속성셋을 읽지 않고 속성 관계(IfcRelDefinesByProperties)를 한 번 훑는다: 5만 요소에서도 한 번에 끝난다. 속성셋이 없는 요소는 들어 있지 않다."""
        out = {}
        for rel in self.f.by_type("IfcRelDefinesByProperties"):
            ps = rel.RelatingPropertyDefinition
            if ps is None or getattr(ps, "Name", None) != pset or not ps.is_a("IfcPropertySet"):   # 속성 정의가 묶음(IfcPropertySetDefinitionSet)이면 이름이 없어 건너뛴다
                continue
            vals = dict.fromkeys(props)
            for p in ps.HasProperties or ():
                if p.Name in vals and p.is_a("IfcPropertySingleValue") and p.NominalValue is not None:
                    w = p.NominalValue.wrappedValue
                    vals[p.Name] = w if isinstance(w, str) else None
            tup = tuple(vals[k] for k in props)
            for o in rel.RelatedObjects or ():
                gid = getattr(o, "GlobalId", None)
                if gid is not None:
                    out[gid] = tup
        return out

    def phase_marks(self, pset: str = "Phasing") -> dict:
        """외래 IFC 가 요소마다 실은 위상 정보: 요소 GlobalId -> (생성 위상 이름, 철거 위상 이름) 원문(없으면 None). 속성 관계를 한 번 훑는다(W2 일흔일곱 번째 PR, baseline.md 136절).
        속성셋 이름·속성 이름은 phase_adopt.norm 으로 견준다(Revit 의 `Phasing`/`Phase Created`·`Phase Demolished`, DoBIM 의 `PhaseCreated`). 글 값(IfcLabel·IfcText 등)만 받는다.
        같은 요소에 DoBIM 이름과 다른 표기가 함께 있으면 DoBIM 이름이 이기고, 같은 우선순위의 값이 여럿이면 먼저 읽은 것(관계 번호 순)이다. 읽기만 한다."""
        from dobim_core import phase_adopt as PA
        from dobim_core import phases as PH
        want = PA.norm(pset)
        names = ((PA.KEY_C, PH.P_CREATED), (PA.KEY_D, PH.P_DEMOLISHED))
        best: dict = {}   # 요소 -> [생성, 철거, 생성이 DoBIM 이름인가, 철거가 DoBIM 이름인가]
        for rel in self.f.by_type("IfcRelDefinesByProperties"):
            ps = rel.RelatingPropertyDefinition
            if ps is None or not ps.is_a("IfcPropertySet") or PA.norm(ps.Name or "") != want:
                continue
            vals = [None, None]
            own = [False, False]
            for p in ps.HasProperties or ():
                if not p.is_a("IfcPropertySingleValue") or p.NominalValue is None or not isinstance(p.NominalValue.wrappedValue, str):
                    continue
                k = PA.norm(p.Name or "")
                for i, (key, exact) in enumerate(names):
                    if k == key and (vals[i] is None or (p.Name == exact and not own[i])):
                        vals[i], own[i] = p.NominalValue.wrappedValue, p.Name == exact
            if vals[0] is None and vals[1] is None:
                continue
            for o in rel.RelatedObjects or ():
                gid = getattr(o, "GlobalId", None)
                if gid is None:
                    continue
                cur = best.setdefault(gid, [None, None, False, False])
                for i in (0, 1):
                    if vals[i] is not None and (cur[i] is None or (own[i] and not cur[2 + i])):
                        cur[i], cur[2 + i] = vals[i], own[i]
        return {g: (v[0], v[1]) for g, v in best.items()}

    def get_material(self, eid: str) -> str | None:
        m = ue.get_material(self.ents[eid], should_inherit=False)
        return None if our_usage(m) else material_label(m)   # 코어가 투영한 층 구성은 의도(층 구성)가 정본이다: 재료 이름 입력으로는 읽지 않는다

    _MEASURE_UNIT = {"area": ("AREAUNIT", "SQUARE_METRE"), "volume": ("VOLUMEUNIT", "CUBIC_METRE")}   # IfcAreaMeasure·IfcVolumeMeasure 값이 기대는 프로젝트 단위(W2 쉰아홉 번째 PR)

    def measure_unit_ok(self, kind: str) -> bool:
        """프로젝트 면적(area)·체적(volume) 단위가 SI 제곱미터·세제곱미터(접두어 없음)인가. DoBIM 이 만든 프로젝트는 항상 그렇다(아래 초기화).
        외래 기반은 파일의 단위 지정을 따른다: 지정이 없거나 다른 단위(제곱피트·접두어 붙은 단위 등)면 거짓이라 면적·체적 속성 형식을 쓰지 않는다."""
        got = self.__dict__.setdefault("_unit_ok", {})
        if kind not in got:
            ut, nm = self._MEASURE_UNIT[kind]
            ok = False
            projs = self.f.by_type("IfcProject")
            ua = projs[0].UnitsInContext if projs else None
            for u in (ua.Units if ua is not None else None) or ():
                if u.is_a("IfcSIUnit") and u.UnitType == ut:
                    ok = u.Name == nm and u.Prefix is None
                    break
            got[kind] = ok
        return got[kind]

    def pset_writer(self) -> PsetWriter | None:
        """열기 때 속성셋을 일괄로 만드는 쓰기기(PsetWriter). 이 파일에서 쓸 수 없으면 None(호출 쪽이 set_prop 으로 간다)."""
        w = PsetWriter(self)
        return w if w.ok else None

    def _add_pset(self, e, name: str):
        """api.pset.add_pset. 정의가 빈 속성 관계(깨진 파일: IfcRelDefinesByProperties.RelatingPropertyDefinition 이 비었다)는 먼저 지운다:
        API 가 같은 이름을 찾으며 빈 정의의 Name 을 읽다가 죽는다. 그 관계는 아무 정보도 담지 않는다."""
        for r in list(getattr(e, "IsDefinedBy", None) or ()):
            if r.is_a("IfcRelDefinesByProperties") and r.RelatingPropertyDefinition is None:
                self.f.remove(r)
        return api_pset.add_pset(self.f, product=e, name=name)

    def _prop_type_for(self, ps_name: str, prop: str, value) -> str:
        """edit_pset 이 새 속성을 만들 때 고르는 값 형식: 표준 속성셋의 템플릿이 먼저, 없으면 파이썬 값 종류."""
        tpl = ifcopenshell.util.pset.get_template(self.f.schema_identifier).get_by_name(ps_name)
        for t in (tpl.HasPropertyTemplates if tpl is not None else ()) or ():
            if t.Name == prop:
                return t.PrimaryMeasureType or "IfcLabel"
        return "IfcBoolean" if isinstance(value, bool) else "IfcInteger" if isinstance(value, int) else "IfcReal" if isinstance(value, float) else "IfcLabel"

    def _castable(self, measure_type: str, value) -> bool:
        """edit_pset 이 값을 measure_type 으로 바꿔 만들 수 있는가. 파일을 건드리지 않고 빈 파일에 만들어 본다."""
        scratch = self.__dict__.get("_scratch")
        if scratch is None:
            scratch = self._scratch = ifcopenshell.file(schema=self.f.schema_identifier)
        if measure_type == "IfcLogical" and isinstance(value, bool):   # 라이브러리는 참거짓을 글로 바꿔 거절하지만 set_prop 이 직접 만든다
            return True
        try:
            uc = _EditPset()
            uc.file = scratch
            scratch.create_entity(measure_type, uc.cast_value_to_primary_measure_type(value, measure_type))
        except Exception:
            return False
        return True

    def check_prop_edit(self, eid: str, pset: str, prop: str, value) -> None:
        """속성 편집 커맨드가 IFC 를 건드리기 전에, 라이브러리가 처리하지 못하는 조합을 원인을 알 수 있는 오류로 거절한다
        (W2 백열네 번째 PR, baseline.md 173절). 단일 값이 아닌 속성(열거·목록·범위·표·복합·참조)은 UNSUPPORTED,
        값을 기존 형식이나 표준 템플릿의 형식으로 바꿀 수 없으면 CONSTRAINT 다. 판정은 set_prop + edit_pset 의 갈래를 그대로 따른다."""
        e = self.ents[eid]
        cur = ue.get_pset(e, pset, should_inherit=False)
        ps = None if cur is None else self.f.by_id(cur["id"])
        if ps is not None and not ps.is_a("IfcPropertySet"):
            return
        p = None if ps is None else next((x for x in ps.HasProperties or () if x.Name == prop), None)
        old = None if cur is None else cur.get(prop)
        shared = p is not None and self.f.get_total_inverses(p) > 1   # 다른 속성셋과 나눠 쓰는 속성: edit_pset 은 고치지 않고 새로 만든다
        replaced = value is None or (old is not None and type(old) is not type(value))
        if p is not None and not shared:
            single = p.is_a("IfcPropertySingleValue")
            if not single:
                raise DobimError("UNSUPPORTED", f"단일 값이 아닌 속성은 바꾸거나 지울 수 없다: {pset}.{prop} 은 {p.is_a()} 다", path="/prop")
            if not replaced and p.NominalValue is not None:
                t = p.NominalValue.is_a()
                if not self._castable(t, value):
                    raise DobimError("CONSTRAINT", f"속성 {pset}.{prop} 의 형식 {t} 에 쓸 수 없는 값이다: {_value_word(value)}", path="/value")
                return
        if value is None:
            return
        t = self._prop_type_for(pset if ps is None else ps.Name, prop, value)
        if not self._castable(t, value):
            raise DobimError("CONSTRAINT", f"속성 {pset}.{prop} 의 형식 {t} 에 쓸 수 없는 값이다: {_value_word(value)}", path="/value",
                             hint="표준 속성셋의 속성은 정해진 형식의 값만 받는다")

    def held_psets(self, eid: str) -> list:
        """지우기가 속성을 하나씩 비우지 않고 통째로 두어야 하는 속성셋의 이름(W2 백열다섯 번째 PR, baseline.md 174절): 단일 값이 아닌 속성(열거·목록·범위·표·복합·참조)이
        있거나, 다른 요소·타입과 나눠 쓰는 속성셋이다. 속성을 비우면 되살릴 수 없거나 함께 쓰는 쪽까지 바뀐다. 요소를 지우면 라이브러리가 지정째 치우고,
        되돌리면 원본과 로그에서 투영을 다시 만들어(restore_attachments) 다시 연 것과 같은 속성이 돌아온다. 타입 객체는 속성셋을 직접 가져 대상이 아니다."""
        e = self.ents[eid]
        if e.is_a("IfcTypeObject"):
            return []
        out = []
        for r in getattr(e, "IsDefinedBy", None) or ():
            if not r.is_a("IfcRelDefinesByProperties"):
                continue
            ps = r.RelatingPropertyDefinition
            if not isinstance(ps, ifcopenshell.entity_instance) or not ps.is_a("IfcPropertySet") or ps.Name == INTENT_PSET:
                continue
            if (len(r.RelatedObjects or ()) > 1 or self.f.get_total_inverses(ps) > 1
                    or any(isinstance(p, ifcopenshell.entity_instance) and not p.is_a("IfcPropertySingleValue") for p in ps.HasProperties or ())):
                out.append(ps.Name)
        return out

    def read_sig(self, eid: str) -> tuple | None:
        """요소의 속성·재료가 지금 어떻게 읽히는가(W2 백열다섯 번째 PR, baseline.md 174절): (get_psets, get_material, 쓰기가 보는 것).
        지우기·속성 쓰기 전과 되돌린 뒤를 견줘, 같은 것은 다시 만들지 않고 읽는다. 읽지 못하면 None(같다고 보지 않는다).
        쓰기가 보는 것 = 속성셋마다 함께 쓰는 수와 속성의 클래스·값 형식·값·설명·단위(값이 같아도 형식이 다르면 판정이 달라진다),
        재료 지정, 지우기가 로그에 뜨는 부속(capture_attachments). 모두 같으면 새 개체가 됐어도 쓰기가 같은 것을 남긴다. 투영이 채우는 것
        (이름·배치·몸체, DoBIM_Intent)은 쓰기가 읽지 않고 되살린 직후에는 아직 비어 있어 견주지 않는다."""
        try:
            e = self.ents[eid]
            shape = []
            for r in getattr(e, "IsDefinedBy", None) or ():
                if r.is_a("IfcRelDefinesByProperties"):
                    ps = r.RelatingPropertyDefinition
                    if ps.is_a("IfcPropertySet") and ps.Name != "DoBIM_Intent":
                        shape.append(repr((ps.Name, len(r.RelatedObjects or ()), self.f.get_total_inverses(ps),
                                           [p.get_info(recursive=True, include_identifier=False) for p in ps.HasProperties or ()])))
            mats = [(r.is_a(), r.RelatingMaterial.is_a()) for r in getattr(e, "HasAssociations", None) or () if r.is_a("IfcRelAssociatesMaterial")]
            write = (tuple(sorted(shape)), tuple(sorted(mats)), json.dumps(self.capture_attachments(eid), sort_keys=True))
            return repr(self.get_psets(eid)), repr(self.get_material(eid)), write
        except Exception:   # noqa: BLE001  결함 파일: 읽지 못하면 안전한 쪽(다시 만들기)으로
            return None

    def shared_with(self, eid: str) -> set | None:
        """이 요소와 속성셋(또는 속성 개체)을 함께 쓰는 다른 요소·타입의 GlobalId. 좁힐 수 없으면 None."""
        try:
            f, e = self.f, self.ents[eid]
            sets = [r.RelatingPropertyDefinition for r in getattr(e, "IsDefinedBy", None) or () if r.is_a("IfcRelDefinesByProperties")]
            sets += list(getattr(e, "HasPropertySets", None) or ())
            for ps in list(sets):
                for p in getattr(ps, "HasProperties", None) or ():
                    if f.get_total_inverses(p) > 1:
                        sets += [o for o in f.get_inverse(p) if o.is_a("IfcPropertySet")]
            out = set()
            for ps in sets:
                for o in f.get_inverse(ps):
                    if o.is_a("IfcRelDefinesByProperties"):
                        out.update(x.GlobalId for x in o.RelatedObjects or ())
                    elif o.is_a("IfcTypeObject"):
                        out.add(o.GlobalId)
            out.discard(eid)
            return out
        except Exception:   # noqa: BLE001
            return None

    def check_props_removable(self, eid: str) -> None:
        """요소를 지우기 전에, 지우는 길(속성을 하나씩 비운다)이 처리하지 못하는 속성(값이 있는 열거·목록·범위·표·복합)이 있으면
        아무것도 바꾸기 전에 거절한다: 값 하나로 되살릴 수 없어 되돌리기가 되지 않는다(W2 백열네 번째 PR)."""
        for name, values in ue.get_psets(self.ents[eid], psets_only=True, should_inherit=False).items():
            if name == INTENT_PSET:
                continue
            ps = self.f.by_id(values["id"])
            if not ps.is_a("IfcPropertySet"):
                continue
            for p in ps.HasProperties or ():
                # 값이 None 으로 읽히는 속성(참조·빈 목록 등)은 지우는 길이 건드리지 않는다
                if p.is_a("IfcPropertySingleValue") or values.get(p.Name) is None or self.f.get_total_inverses(p) > 1:
                    continue
                raise DobimError("UNSUPPORTED", f"단일 값이 아닌 속성이 있는 요소는 지울 수 없다: {name}.{p.Name} 은 {p.is_a()} 다", path="/id",
                                 hint="원본 도구에서 그 속성을 단일 값으로 바꾸거나 지워 다시 가져오세요")
    def set_prop(self, eid: str, pset: str, prop: str, value, measure: str | None = None) -> None:
        """속성 하나를 쓴다. 실패하면 원래 값으로 복원하고 예외를 다시 던진다(삭제 뒤 실패해도 속성이 사라지지 않는다).
        복원마저 실패하면 삼키지 않고 self.tainted 에 남긴다(엔진이 로그에서 투영을 다시 만든다).
        measure("IfcAreaMeasure"·"IfcVolumeMeasure")를 주면 수 값을 그 측정 형식으로 싣는다(속성 형식이 다른 기존 속성은 지우고 새로 만든다). 생략하면 이전과 같다."""
        check_value(value)
        f = self.f
        e = self.ents[eid]
        wrapped = None
        if measure is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(value)
            wrapped = f.create_entity(measure, value)
        cur = ue.get_pset(e, pset, should_inherit=False)   # 인스턴스가 타입의 속성셋을 물려받아 보이므로 끈다(타입 것을 고치면 안 된다)
        if cur is None:
            if value is None:
                return
            ps = self._add_pset(e, pset)
            old = None
        else:
            ps = f.by_id(cur["id"])
            if any(r.is_a("IfcRelDefinesByProperties") and len(r.RelatedObjects) > 1 for r in f.get_inverse(ps)):
                # 값이 지금과 같으면 쓸 것이 없다. 함께 쓰던 요소를 지운 동안 고치고 모두 되돌린 이력은, 다시 열 때 원래 값을 공유 속성셋에 다시 쓴다:
                # 여기서 거절하면 그 프로젝트가 열리지 않는다(W2 백열다섯 번째 PR, baseline.md 174절)
                now = cur.get(prop)
                if now == value and type(now) is type(value):
                    return
                raise DobimError("UNSUPPORTED", f"여러 요소가 공유하는 속성셋은 고칠 수 없다: {pset}", path="/pset")
            old = cur.get(prop)
        # 값이 비어 있는($) 속성: 값을 썼다가 되돌리면 속성을 지우지 않고 빈 값으로 돌려놓는다(다시 연 세션·dry_run 과 같게). pset.delete 는 빈 값에 아무 일도 하지 않는다
        empty = None if cur is None else next((p for p in (ps.HasProperties or ()) if p.Name == prop and p.is_a("IfcPropertySingleValue") and p.NominalValue is None), None)
        if empty is not None:
            if value is None:
                return
            self.empty_props.add((eid, pset, prop))
        elif value is None and (eid, pset, prop) in self.empty_props:
            for p in (ps.HasProperties or ()):
                if p.Name == prop and p.is_a("IfcPropertySingleValue"):
                    p.NominalValue = None
                    return
        # edit_pset 은 기존 속성의 타입을 따라 값을 강제 변환한다(1 다음 2.5 가 2 로 저장). 타입이 바뀌면
        # 속성을 먼저 지우고 새로 만들어 저장값이 입력과 정확히 같게 한다.
        retype = wrapped is not None and any(p.is_a("IfcPropertySingleValue") and p.Name == prop and p.NominalValue is not None and p.NominalValue.is_a() != measure
                                             for p in (ps.HasProperties or ()))   # 이미 있는 속성의 형식이 다르면(예: IfcReal) 새로 만든다
        if wrapped is None and value is not None and (old is None or type(old) is type(value)):
            # 기존 형식을 잇는 길. 커맨드는 check_prop_edit 가 걸렀지만 다시 열기·되돌리기는 형식을 바꾼 이력의 마지막 값만 원본에 쓴다:
            # 원본의 형식이 그 값을 받지 못하면(논리·이진) 새 속성으로 만든다. 논리 속성의 참거짓은 라이브러리가 글로 바꿔 죽으므로 직접 만든다
            for p in (ps.HasProperties or ()):
                if p.Name == prop and p.is_a("IfcPropertySingleValue") and p.NominalValue is not None:
                    t = p.NominalValue.is_a()
                    if t == "IfcLogical" and isinstance(value, bool):
                        wrapped = f.create_entity(t, value)
                    elif not self._castable(t, value):
                        retype = True
        try:
            if (old is not None and value is not None and type(old) is not type(value)) or retype:
                api_pset.edit_pset(f, pset=ps, properties={prop: None})
            api_pset.edit_pset(f, pset=ps, properties={prop: value if wrapped is None else wrapped})
        except BaseException:
            try:   # 지운 뒤 실패했을 수 있으니 원래 값을 되살린다
                api_pset.edit_pset(f, pset=ps, properties={prop: None})
                if old is not None:
                    api_pset.edit_pset(f, pset=ps, properties={prop: old})
            except BaseException as ex:
                self.tainted = f"속성 복원 실패 {pset}/{prop}: {type(ex).__name__}: {ex}"
            try:   # 실패해도 빈 속성셋을 남기지 않는다 (상태는 속성 맵의 함수여야 한다)
                self._drop_empty_pset(e, pset, ps)
            except BaseException as ex:
                self.tainted = self.tainted or f"빈 속성셋 정리 실패 {pset}: {type(ex).__name__}: {ex}"
            raise
        self._drop_empty_pset(e, pset, ps)   # 성공 경로: 실패하면 호출자(엔진)가 실패로 다룬다

    def _drop_empty_pset(self, e, pset: str, ps) -> None:
        remain = ue.get_pset(e, pset, should_inherit=False)
        if remain is not None and not [k for k in remain if k != "id"]:
            for r in getattr(e, "IsDefinedBy", None) or ():   # 결함 파일: GlobalId 자리에 다른 값이 든 관계는 라이브러리가 지우지 못한다
                if r.is_a("IfcRelDefinesByProperties") and r.RelatingPropertyDefinition == ps and not isinstance(r.GlobalId, str):
                    r.GlobalId = part_guid(str(e.GlobalId), f"guid:{r.id()}")
            api_pset.remove_pset(self.f, product=e, pset=ps)

    def set_material(self, eid: str, name: str | None) -> None:
        try:
            self._set_material(eid, name)
        except (RuntimeError, AttributeError) as ex:   # 결함 파일: 기존 재료 지정·값이 깨져 라이브러리가 떼다 멈춘다. 지정만 먼저 떼고 다시 한다
            if not _broken_value(ex):
                raise
            self._detach_defs(self.ents[eid], removing=False)
            self._set_material(eid, name)

    def _set_material(self, eid: str, name: str | None) -> None:
        f = self.f
        e = self.ents[eid]
        cur = ue.get_material(e, should_inherit=False)
        if name is None:
            self._drop_foreign_history(e)
            if cur is not None and not our_usage(cur):   # 코어가 투영한 층 구성은 재료 이름을 뗀다고 떼지 않는다(투영이 정한다)
                api_material.unassign_material(f, products=[e])
                self._gc_material(cur)
                if eid in self.parts:
                    self._mirror_material(eid)
            return
        # 결함 파일: 이미 같은 재료인데 지정 관계의 이름·소유 이력 자리에 다른 것이 들어 있으면 다시 지정하지 않는다. 관계를 새로 만들면 원본의 그 값이 사라지고,
        # 옛 관계를 지울 때 그 자리가 가리키던 다른 개체(층의 속성 관계 등)까지 함께 지워진다(지우기를 되돌리면 다시 열 때 여기를 지난다)
        if (cur is not None and cur.is_a("IfcMaterial") and cur.Name == name
                and any(_odd_rel(r) for r in (getattr(e, "HasAssociations", None) or ()) if r.is_a("IfcRelAssociatesMaterial"))):
            if eid in self.parts:
                self._mirror_material(eid)
            return
        mat = self._named_material(name)
        ls = usage_set(cur) if our_usage(cur) else None
        api_material.assign_material(f, products=[e], material=mat)
        if ls is not None:
            self._drop_layer_set(ls)
        elif cur is not None and cur != mat:
            self._gc_material(cur)
        if eid in self.parts:   # 집합 부속(계단 조각·지붕 경사면 등)도 따른다(W2 실사용 결함 6)
            self._mirror_material(eid)

    def _named_material(self, name: str):
        mat = self._mats.get(name)
        if mat is None:
            mat = api_material.add_material(self.f, name=name)
            self._mats[name] = mat
            self._add_style(mat, name)
        return mat

    # ------------------------------------------------------------ 재료 외관(18단계 표 + W2 다섯 번째 PR 외관 정의, DATA-05·VIS-07)
    def style_want(self, name: str):
        """재료 이름 name 의 IfcMaterial 이 가져야 할 표면 스타일 서명. 외관 정의가 있으면 ("R", r, g, b, 투명도, 광택)(IfcSurfaceStyleRendering),
        없고 18단계 표에 맞으면 ("S", r, g, b)(IfcSurfaceStyleShading, 기존 그대로), 둘 다 아니면 None(스타일 없음)."""
        ap = self._appearance.get(name)
        if ap is not None:
            return ("R",) + tuple(ap)
        rgb = AP.material_rgb(name)
        return None if rgb is None else ("S",) + tuple(rgb)

    def _add_style(self, mat, name: str) -> None:
        want = self.style_want(name)
        if want is None:
            return
        f = self.f
        st = api_style.add_style(f, name=name)
        if want[0] == "S":   # 겉모습 표에 있는 재료(벽돌·동판·석재·유리 등, 18단계): 재료에 표면 스타일 색을 붙인다
            api_style.add_surface_style(f, style=st, ifc_class="IfcSurfaceStyleShading",
                                        attributes={"SurfaceColour": {"Name": None, "Red": want[1] / 255.0, "Green": want[2] / 255.0, "Blue": want[3] / 255.0}})
        else:   # 외관 정의: 색·투명도·광택(광택 = 반사 색 비율, 거칠기 = 1 - 광택. 광택 0 이면 둘 다 비운다)
            _, r, g, b, t, s = want
            col = f.createIfcColourRgb(None, r / 255.0, g / 255.0, b / 255.0)
            spec = f.create_entity("IfcNormalisedRatioMeasure", s) if s > 0 else None
            rough = f.create_entity("IfcSpecularRoughness", round(1.0 - s, 6)) if s > 0 else None
            rend = f.createIfcSurfaceStyleRendering(col, t, None, None, None, None, spec, rough, "NOTDEFINED")
            st.Styles = list(st.Styles or ()) + [rend]
        api_style.assign_material_style(f, material=mat, style=st, context=self.body)

    @staticmethod
    def style_sig(mat):
        """재료에 지금 붙은 표면 스타일의 서명(style_want 와 같은 꼴). 스타일이 없으면 None, 코어가 만들 수 없는 모양(여러 스타일·텍스처·
        IFC2x3 의 스타일 묶음 등)이면 "other"."""
        reps = list(getattr(mat, "HasRepresentation", None) or ())
        if not reps:
            return None
        items = [it for rep in reps for r in rep.Representations for it in r.Items]
        sts = [st for it in items for st in (getattr(it, "Styles", None) or ())]
        if len(sts) == 1 and sts[0].is_a("IfcPresentationStyleAssignment"):   # IFC2x3 에서 올린 파일: 스타일 묶음 하나는 벗겨 본다
            sts = list(sts[0].Styles or ())
        if len(reps) != 1 or len(items) != 1 or len(sts) != 1 or not sts[0].is_a("IfcSurfaceStyle") or len(sts[0].Styles or ()) != 1:
            return "other"
        ss = sts[0].Styles[0]
        c = getattr(ss, "SurfaceColour", None)
        if c is None or not c.is_a("IfcColourRgb"):
            return "other"
        rgb = tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in (c.Red, c.Green, c.Blue))
        if ss.is_a() == "IfcSurfaceStyleShading":
            return ("S",) + rgb if getattr(ss, "Transparency", None) is None else "other"
        if ss.is_a() == "IfcSurfaceStyleRendering":
            sp = ss.SpecularColour
            s = float(sp.wrappedValue) if sp is not None and sp.is_a("IfcNormalisedRatioMeasure") else 0.0
            if (sp is not None and not sp.is_a("IfcNormalisedRatioMeasure")) or any(getattr(ss, k) is not None for k in (
                    "DiffuseColour", "TransmissionColour", "DiffuseTransmissionColour", "ReflectionColour")):
                return "other"
            return ("R",) + rgb + (float(ss.Transparency or 0.0), s)
        return "other"

    def appearance_owned(self, name: str) -> bool:
        """이 이름의 재료 스타일을 코어가 바꿔도 되는가: IFC 에 그 재료가 없거나, 붙은 스타일이 지금 코어가 만들 모양과 같다.
        가져온 파일의 재료가 다른 도구의 스타일(텍스처·여러 스타일 등)을 가지면 False(외관 정의가 그 스타일을 지우지 않게 한다)."""
        mat = self._mats.get(name)
        return mat is None or self.style_sig(mat) == self.style_want(name)

    def appearance_of(self, name: str):
        """IFC 재료에 지금 붙은 외관 {"color", "transparency", "shininess"} 또는 None(재료나 읽을 수 있는 색이 없다). 조회용."""
        mat = self._mats.get(name)
        sig = None if mat is None else self.style_sig(mat)
        if sig is None or sig == "other":
            return None
        return {"color": list(sig[1:4]), "transparency": sig[4] if sig[0] == "R" else 0.0, "shininess": sig[5] if sig[0] == "R" else 0.0}

    def set_appearance(self, amap: dict, restyle: bool = True) -> None:
        """외관 정의 표({재료 이름: (r,g,b,투명도,광택)})를 바꾼다. restyle 이면 값이 달라진 이름의 IFC 재료 스타일을 다시 붙인다
        (재료가 IFC 에 없으면 할 일이 없다: 처음 지정될 때 _named_material 이 새 표로 붙인다). 로그에서 투영을 다시 만들 때는 재료를
        만들기 전에 restyle=False 로 표만 놓는다."""
        old, self._appearance = self._appearance, dict(amap)
        if not restyle:
            return
        for name in sorted(set(old) | set(amap)):
            if old.get(name) == amap.get(name) or name not in self._mats:
                continue
            mat = self._mats[name]
            if self.style_sig(mat) == self.style_want(name):
                continue
            self._strip_styles(mat)
            self._add_style(mat, name)

    def _strip_styles(self, mat) -> None:
        """재료 표현(IfcMaterialDefinitionRepresentation)·표현·스타일 항목·스타일 묶음과, 다른 곳이 쓰지 않는 스타일을 지운다(고아 엔티티를 남기지 않는다)."""
        f = self.f
        for mdr in list(mat.HasRepresentation or ()):
            reps = list(mdr.Representations or ())
            items = [it for r in reps for it in (r.Items or ())]
            psas, styles = [], []
            for it in items:
                for st in it.Styles or ():
                    if st.is_a("IfcPresentationStyleAssignment"):
                        psas.append(st)
                        styles.extend(st.Styles or ())
                    else:
                        styles.append(st)
            f.remove(mdr)
            for x in reps + items + psas:   # 앞의 것을 지워야 뒤의 것이 고아가 된다(재료 표현 -> 표현 -> 항목 -> 묶음)
                if not f.get_inverse(x):
                    f.remove(x)
            seen = set()
            for st in styles:
                if st.id() not in seen and not f.get_inverse(st):
                    seen.add(st.id())
                    api_style.remove_style(f, style=st)

    def _gc_names(self, names: dict) -> None:
        """처마 부속 종류별 재료(W2 아홉 번째 PR) 가운데 이제 아무도 쓰지 않는 것을 지운다. 부속을 지울 때 관계가 함께 사라져
        _mirror_material 이 옛 재료를 보지 못하는 경로(지붕 삭제·처마 부속 떼기·재료 바꾸기)를 맡는다."""
        for name in sorted(set(names.values())):
            mat = self._mats.get(name)
            if mat is not None:
                try:
                    self._gc_material(mat)
                except RuntimeError:
                    pass   # 이미 지웠다

    def _gc_material(self, mat) -> None:
        """사용처가 없는 재료는 지운다. 재료 목록이 상태의 함수가 되어야 취소 후 해시가 복원된다."""
        if mat is None:   # 결함 파일: 재료 지정 관계에 재료가 비어 있다
            return
        if mat.is_a("IfcMaterial") and not [x for x in self.f.get_inverse(mat) if not x.is_a("IfcMaterialDefinitionRepresentation")]:
            self._mats.pop(mat.Name, None)
            # 재료의 표면 스타일(18단계)도 함께 치운다(취소 후 해시 복원): 표현·스타일 항목은 remove_material 이 지우고, 스타일 자체는 여기서 지운다
            styles = [st for rep in (mat.HasRepresentation or ()) for r in rep.Representations for it in r.Items for st in (it.Styles or ())]
            api_material.remove_material(self.f, material=mat)
            for st in styles:
                if not self.f.get_inverse(st):
                    api_style.remove_style(self.f, style=st)
        elif our_usage(mat) and not self.f.get_inverse(mat):   # 지정이 끊긴 코어 층 구성: 층·층 집합·쓰던 재료까지 치운다
            self._drop_layer_set(usage_set(mat))
        elif mat.is_a("IfcMaterialLayerSet") and getattr(mat, "Description", None) == LAYER_MARK:   # 지붕 부속이 쓰던 층 집합(W2 아홉 번째 PR)
            self._drop_layer_set(mat)

    def _drop_layer_set(self, ls) -> None:
        """코어 층 구성(IfcMaterialLayerSet)을 지운다. 다른 지정이 아직 쓰면 둔다. 층이 쓰던 재료는 사용처가 없으면 함께 지운다.
        보의 단면 재료 집합(IfcMaterialProfileSet, W2 열여덟 번째 PR)도 같은 규칙이다(_drop_profile_set)."""
        if ls.is_a("IfcMaterialProfileSet"):
            self._drop_profile_set(ls)
            return
        if any(r.is_a("IfcMaterialLayerSetUsage") or r.is_a("IfcRelAssociatesMaterial") for r in self.f.get_inverse(ls)):
            return   # 아직 쓰는 지정이 있다(층 사용, 또는 지붕 부속의 층 집합 지정: W2 아홉 번째 PR)
        mats = [ly.Material for ly in ls.MaterialLayers if ly.Material is not None]
        api_material.remove_material_set(self.f, material=ls)
        for m in mats:
            try:
                self._gc_material(m)
            except RuntimeError:
                pass   # 이미 지웠다(같은 재료를 쓴 층이 여럿)

    def _assign_layers(self, e, layers, axis: str, sense: str, offset: float, label: str) -> None:
        """요소(벽·슬래브)에 층 구성 지정(IfcMaterialLayerSetUsage)을 맞춘다. layers = ((재료, 두께), ...) 를 IFC 순서(기준선에서 멀어지는 방향)로 준다.
        이미 같은 구성이 지정돼 있으면 건드리지 않는다(멱등: 가져온 파일을 다시 투영해도 같다). 다른 재료 지정(외래 재료 포함)은 대체한다:
        층 구성이 있는 요소의 재료는 층 구성이다. label = 층 집합 이름(가장 두꺼운 층의 재료 = kinds.layers_label)."""
        f = self.f
        cur = ue.get_material(e, should_inherit=False)
        want = [(n, float(t)) for n, t in layers]
        if our_usage(cur) and cur.is_a("IfcMaterialLayerSetUsage"):
            have = [(ly.Material.Name, float(ly.LayerThickness)) for ly in cur.ForLayerSet.MaterialLayers]
            if (have == want and cur.ForLayerSet.LayerSetName == label and cur.LayerSetDirection == axis and cur.DirectionSense == sense
                    and abs(float(cur.OffsetFromReferenceLine or 0.0) - offset) < 1e-6):
                return
        old_ls = usage_set(cur) if our_usage(cur) else None
        ls = api_material.add_material_set(f, name=label, set_type="IfcMaterialLayerSet")
        ls.Description = LAYER_MARK
        for n, t in want:
            ly = api_material.add_layer(f, layer_set=ls, material=self._named_material(n))
            api_material.edit_layer(f, layer=ly, attributes={"LayerThickness": t})
        api_material.assign_material(f, products=[e], type="IfcMaterialLayerSetUsage", material=ls)
        usage = ue.get_material(e, should_inherit=False)
        api_material.edit_layer_usage(f, usage=usage, attributes={"LayerSetDirection": axis, "DirectionSense": sense, "OffsetFromReferenceLine": float(offset)})
        if old_ls is not None:
            self._drop_layer_set(old_ls)
        elif cur is not None:
            self._gc_material(cur)

    def _clear_layers(self, e) -> None:
        """투영한 층 구성이 있으면 뗀다(요소가 층 구성을 잃었다). 단일 재료 지정(재료 이름)은 그대로 둔다."""
        cur = ue.get_material(e, should_inherit=False)
        if our_usage(cur):
            ls = usage_set(cur)
            api_material.unassign_material(self.f, products=[e])
            self._drop_layer_set(ls)

    # ------------------------------------------------------------ 보의 단면 재료(W2 열여덟 번째 PR, IFC4 IfcMaterialProfileSet + Usage)
    def _drop_profile_set(self, ps) -> None:
        """코어 단면 재료 집합(IfcMaterialProfileSet, Description = LAYER_MARK 또는 보 유형 표식)을 지운다. 다른 지정이 아직 쓰면 둔다.
        단면 재료(IfcMaterialProfile)·그 프로필(집합 전용 사본)·사용처가 없어진 재료도 함께 지운다."""
        f = self.f
        if any(r.is_a("IfcMaterialProfileSetUsage") or r.is_a("IfcRelAssociatesMaterial") for r in f.get_inverse(ps)):
            return
        mps = list(ps.MaterialProfiles or ())
        mats = [mp.Material for mp in mps if mp.Material is not None]
        profs = [mp.Profile for mp in mps if mp.Profile is not None]
        f.remove(ps)
        for mp in mps:
            if not f.get_inverse(mp):
                f.remove(mp)
        for pr in profs:
            if not f.get_inverse(pr):
                pos = getattr(pr, "Position", None)
                f.remove(pr)
                if pos is not None and not f.get_inverse(pos):
                    ue.remove_deep2(f, pos)
        for m in mats:
            try:
                self._gc_material(m)
            except RuntimeError:
                pass   # 이미 지웠다

    @staticmethod
    def _profile_args(sc: dict) -> tuple:
        """단면 -> (IFC 매개변수 프로필 클래스, 치수 속성들): 사각 IfcRectangleProfileDef·H IfcIShapeProfileDef·ㄷ IfcUShapeProfileDef·
        ㄱ IfcLShapeProfileDef·각형 강관 IfcRectangleHollowProfileDef·원형 강관 IfcCircleHollowProfileDef. 모두 IFC2X3 에도 있다."""
        sh = sc["shape"]
        w, d = float(sc["width"]), float(sc["depth"])
        if sh == "h":
            return "IfcIShapeProfileDef", {"OverallWidth": w, "OverallDepth": d, "WebThickness": float(sc["web"]), "FlangeThickness": float(sc["flange"])}
        if sh == "c":
            return "IfcUShapeProfileDef", {"Depth": d, "FlangeWidth": w, "WebThickness": float(sc["web"]), "FlangeThickness": float(sc["flange"])}
        if sh == "l":
            return "IfcLShapeProfileDef", {"Depth": d, "Width": w, "Thickness": float(sc["thickness"])}
        if sh == "box":
            return "IfcRectangleHollowProfileDef", {"XDim": w, "YDim": d, "WallThickness": float(sc["thickness"])}
        if sh == "pipe":
            return "IfcCircleHollowProfileDef", {"Radius": w / 2.0, "WallThickness": float(sc["thickness"])}
        return "IfcRectangleProfileDef", {"XDim": w, "YDim": d}

    def _beam_profile(self, sc: dict, name: str, pos):
        """단면 -> IFC 매개변수 프로필 엔티티(_profile_args). pos = 프로필 배치(없으면 None)."""
        cls, attrs = self._profile_args(sc)
        return self.f.create_entity(cls, ProfileType="AREA", ProfileName=name, Position=pos, **attrs)

    def _profile_set(self, mat: str, label: str, sc: dict, mark: str):
        """재료 하나 + 단면 프로필 하나의 IfcMaterialProfileSet(이름 = 단면 표기, Description = mark). 프로필은 집합 전용 사본(배치 없음:
        단면 가운데가 원점, 몸체의 맞춤·회전은 사용(Usage)의 CardinalPoint·몸체 배치가 담는다)."""
        f = self.f
        mp = f.create_entity("IfcMaterialProfile", Name=label, Material=self._named_material(mat), Profile=self._beam_profile(sc, label, None))
        return f.create_entity("IfcMaterialProfileSet", Name=label, Description=mark, MaterialProfiles=[mp])

    @staticmethod
    def _profile_sig(ps) -> tuple | None:
        """단면 재료 집합의 비교용 서명 (재료 이름, 집합 이름, 프로필 클래스, 치수 속성들)."""
        mps = ps.MaterialProfiles or ()
        if len(mps) != 1 or mps[0].Material is None or mps[0].Profile is None:
            return None
        pr = mps[0].Profile
        info = pr.get_info(include_identifier=False, recursive=False)
        return (mps[0].Material.Name, ps.Name, pr.is_a(), tuple(sorted((k, float(v)) for k, v in info.items() if isinstance(v, float))))

    def _want_sig(self, mat: str, label: str, sc: dict) -> tuple:
        cls, attrs = self._profile_args(sc)
        return (mat, label, cls, tuple(sorted(attrs.items())))

    def _assign_profiles(self, eid: str, mat: str, label: str, sc: dict, cardinal: int) -> None:
        """보에 단면 재료 지정(IfcMaterialProfileSetUsage, 보마다 집합 하나)을 맞춘다. 이미 같으면 건드리지 않는다(멱등: 엔티티를 만들지 않고 비교한다).
        다른 재료 지정(단일 재료·외래 재료)은 대체한다: 구조 재료가 있는 보의 재료는 그것이다(벽 층 구성과 같은 규칙). 관계 GlobalId = part_guid(보, "beam:mat")."""
        f = self.f
        e = self.ents[eid]
        cur = ue.get_material(e, should_inherit=False)
        if our_usage(cur) and cur.is_a("IfcMaterialProfileSetUsage") and self._profile_sig(cur.ForProfileSet) == self._want_sig(mat, label, sc) \
                and cur.CardinalPoint == cardinal:
            return
        old_set = usage_set(cur) if our_usage(cur) else None
        if cur is not None:
            api_material.unassign_material(f, products=[e])   # 사용(Usage)도 함께 지운다
        new = self._profile_set(mat, label, sc, LAYER_MARK)
        usage = f.create_entity("IfcMaterialProfileSetUsage", ForProfileSet=new, CardinalPoint=cardinal)
        f.create_entity("IfcRelAssociatesMaterial", GlobalId=part_guid(eid, "beam:mat"), RelatedObjects=[e], RelatingMaterial=usage)
        if old_set is not None:
            self._drop_layer_set(old_set)
        elif cur is not None:
            self._gc_material(cur)

    # ------------------------------------------------------------ 투영 (늦게)
    def project(self, eid: str, spec: dict) -> None:
        kind = spec["kind"]
        {"level": self._project_level, "wall": self._project_wall, "door": self._project_door, "slab": self._project_slab, "stair": self._project_stair, "space": self._project_space, "railing": self._project_railing, "elevator": self._project_elevator, "roof": self._project_roof,
         "site": self._project_site, "solid": self._project_solid, "curtwall": self._project_curtwall, "stackwall": self._project_stackwall, "beam": self._project_beam, "beamsys": self._project_beamsys, "truss": self._project_truss, "foundation": self._project_foundation, "spacesep": self._project_spacesep, "ftype": lambda i, sp: fp.project_type(self, i, sp), "finst": lambda i, sp: fp.project_inst(self, i, sp)}[kind](eid, spec)
        # 의도를 IFC 에도 복제한다. 정본은 의도 저장소이고 이 속성셋은 매번 덮어쓴다.
        e = self.ents[eid]
        text = json.dumps(spec["intent"], sort_keys=True, separators=(",", ":"))
        pw = None
        if self._bulk is not None:
            cls = e.is_a()
            isobj = self._isobj.get(cls)
            if isobj is None:   # 타입 객체에는 IsDefinedBy 가 없다(HasPropertySets): 예전 경로. 클래스마다 한 번만 묻는다
                isobj = self._isobj[cls] = e.is_a("IfcObject")
            if isobj and not e.IsDefinedBy:   # 속성 관계가 하나도 없는 요소(처음 투영)
                pw = self._pw
                if pw is None:
                    w = PsetWriter(self, scan=False)   # 속성 관계가 없는 요소에만 쓰므로 같은 이름의 속성셋이 이미 걸린 일이 없다(IsDefinedBy 훑기·판정 생략)
                    pw = self._pw = w if w.ok else False
        if pw and pw.add(eid, INTENT_PSET, [("Intent", text)]):   # 묶음 쓰기 중 처음 쓰는 의도 속성셋은 API 를 거치지 않고 같은 엔티티를 같은 순서로 만든다(PsetWriter)
            # identity 맞추기: ifcopenshell 엔티티의 해시는 프로세스 전체의 인스턴스 생성 순번(identity: id 가 없는 값 래퍼도 센다)에서 나오고, 관계 목록의 순서는 그 해시가
            # 정한다. API 경로(add_pset·edit_pset)는 값 래퍼를 하나 더(id 없이) 만들어 속성셋 하나가 순번을 2 늘리는데 PsetWriter 는 1 이다. 이 차이가 이후에 만드는 요소의
            # 해시를 바꿔 층 관계 목록의 순서(= 내보낸 파일의 바이트)가 main 과 달라지므로 같은 수만큼 값 래퍼를 만들어 버린다(시험 3 이 단계별 IFC 텍스트로 확인한다)
            self.f.create_entity("IfcLabel", text)
            return
        cur = ue.get_pset(e, INTENT_PSET, should_inherit=False)
        if cur is None or cur.get("Intent") != text:
            self.set_prop(eid, INTENT_PSET, "Intent", text)

    def _project_level(self, eid, spec):
        e = self.ents[eid]
        e.Name = spec["name"]
        e.Elevation = float(spec["elevation"])
        e.ObjectPlacement.RelativePlacement.Location.Coordinates = (0.0, 0.0, float(spec["elevation"]))

    def _contain(self, eid, level_id):
        """요소를 층에 담는다. 층이 바뀐 경우에만 관계를 다시 만든다."""
        f = self.f
        e = self.ents[eid]
        if self.container_of.get(eid) == level_id:
            return
        if self.defer_rels and eid not in self.container_of:
            self._pend_contain.setdefault(level_id, []).append(e)
            self.container_of[eid] = level_id
            return
        fresh = eid not in self.container_of
        if self._bulk is not None:   # 묶음 쓰기(W2 백 번째 PR): 새 요소는 관계의 대상 목록 갱신을 모았다가 flush 끝에 한 번에 쓴다
            if fresh and self._bulk_add("c", level_id, e):
                self.container_of[eid] = level_id
                return
            if fresh:
                self._bulk_sync("c", level_id)   # 이 층의 모아 둔 요소가 있으면 먼저 쓴다(예전 경로가 같은 관계의 목록을 고친다)
            else:
                self._bulk_sync_all()
        self.flush_rels()
        if eid in self.container_of:
            api_spatial.unassign_container(f, products=[e])
        rel = api_spatial.assign_container(f, products=[e], relating_structure=self.ents[level_id])
        self.container_of[eid] = level_id
        if fresh and self._bulk is not None:
            self._bulk_open("c", level_id, rel)

    def _uncontain(self, eid) -> None:
        """요소를 층에서 뺀다(담겨 있을 때만)."""
        if eid in self.container_of:
            self._bulk_sync_all()
            self.flush_rels()
            api_spatial.unassign_container(self.f, products=[self.ents[eid]])
            self.container_of.pop(eid)

    # ------------------------------------------------------------ 묶음 쓰기(W2 백 번째 PR, baseline.md 159절)
    def begin_bulk(self) -> bool:
        """flush 한 번 동안 새 요소를 층에 담는(IfcRelContainedInSpatialStructure) 호출과 공간을 층에 집합하는(IfcRelAggregates) 호출의 관계 목록 갱신을 모았다가
        `end_bulk` 에서 관계마다 한 번에 쓴다. ifcopenshell 의 assign_container·assign_object 는 요소 하나를 더할 때마다 대상 목록 전체를 읽어
        `list(set(기존) | {새 요소})` 로 다시 쓰므로(요소마다 O(N)), 같은 층에 N개를 하나씩 담으면 이차 시간이다(열기 뒤 첫 flush 의 대부분).

        결과는 같은 호출을 하나씩 한 것과 STEP 번호·목록 순서까지 같다: 관계 엔티티는 예전 경로로 첫 요소를 담을 때 같은 자리에서 만들고, 그 뒤 요소의 목록 순서는
        집합 반복 순서(해시로 정해진다)라 같은 `list(set(L) | {p})` 를 가벼운 열쇠(_OrdKey: 엔티티와 같은 해시)로 되풀이해 정한다(`_seq_union`).
        소유자 기록이 만들어지는 파일(사람·조직과 응용이 있다)·되돌리기 기록 중·IFC4 가 아닌 파일은 쓰지 않는다(False). 이미 켜져 있으면 False(켠 쪽이 끝낸다)."""
        f = self.f
        if (self._bulk is not None or f.schema_identifier != "IFC4" or f.transaction is not None
                or f.by_type("IfcPersonAndOrganization") or f.by_type("IfcApplication")):
            return False
        self._bulk = {}
        self._pw = None   # 의도 속성셋 쓰기기는 처음 필요할 때 만든다(project)
        return True

    def end_bulk(self) -> None:
        """모아 둔 관계 목록 갱신을 쓰고 묶음 쓰기를 끈다(켜져 있지 않으면 아무것도 하지 않는다). 쓰다 실패해도 끈다."""
        if self._bulk is None:
            return
        try:
            self.flush_rels()   # 타입 관계에 모아 둔 인스턴스(덧붙이기)
            self._bulk_sync_all()
        finally:
            self._bulk = None
            self._pw = None

    def _bulk_add(self, tag: str, key: str, e) -> bool:
        """새 요소 e 의 관계 갱신을 모은다. 이 관계(tag: "c" 담기·"a" 집합, key: 층 id)를 이미 장부에 올렸고 e 가 새 요소(아무 관계도 배치도 없다)이면 모으고 True.
        아니면 아무것도 바꾸지 않고 False(호출 쪽이 예전 경로로 간다)."""
        bk = self._bulk.get((tag, key))
        if bk is None or self.f.get_total_inverses(e) or e.ObjectPlacement is not None:
            return False
        bk.add(e)
        return True

    def _bulk_open(self, tag: str, key: str, rel) -> None:
        """예전 경로로 첫 요소를 담은 직후: 그 관계를 장부에 올려 다음 요소부터 모은다(소유자 기록이 붙은 관계는 올리지 않는다)."""
        if rel is None or rel.OwnerHistory is not None:
            return
        self._bulk[(tag, key)] = _RelBulk(rel, "RelatedElements" if tag == "c" else "RelatedObjects")

    def _bulk_sync(self, tag: str, key: str) -> None:
        """이 관계에 모아 둔 요소가 있으면 지금 쓰고 장부에서 뺀다(다음에 이 관계에 더하는 요소는 예전 경로로 다시 올린다)."""
        bk = self._bulk.pop((tag, key), None)
        if bk is not None and bk.pend:
            bk.write()

    def _bulk_sync_all(self) -> None:
        """모아 둔 것을 모두 쓰고 장부를 비운다(관계 목록을 다른 경로가 읽거나 고치기 전에 부른다)."""
        b = self._bulk
        if not b:
            return
        items = list(b.values())
        b.clear()
        for bk in items:
            if bk.pend:
                bk.write()

    # ------------------------------------------------------------ 스택 벽(W2 일곱 번째 PR, ARC-09)
    # 스택 벽 = 형상 없는 IfcWall(층에 담긴다) + 부분 벽 IfcWall 들의 IfcRelAggregates(GlobalId = part_guid(스택 벽, "agg"), 대상은 구간 순서).
    # Revit 의 IFC 내보내기와 같은 짜임이다(스택 벽 = 부분 벽을 모은 집합 요소). 부분 벽은 층에 담지 않는다(집합의 부분은 전체만 층에 담긴다)
    def _project_stackwall(self, eid, spec):
        e = self.ents[eid]
        e.Name = spec["name"]
        self._contain(eid, spec["level"])
        lp = self.ents[spec["level"]].ObjectPlacement
        if e.ObjectPlacement is None:
            self._place(e, lp, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        elif e.ObjectPlacement.PlacementRelTo != lp:
            e.ObjectPlacement.PlacementRelTo = lp
        self._stack_rel(eid, spec["parts"])

    # ------------------------------------------------------------ 보 시스템(W2 스물네 번째 PR, STR-02 후속)
    # 보 시스템 = 형상 없는 IfcElementAssembly(ObjectType BEAM_SYSTEM, PredefinedType USERDEFINED, 층에 담긴다) + 자식 IfcBeam 들의 IfcRelAggregates(GlobalId =
    # part_guid(시스템, "agg"), 대상은 보 순서). 근거: IFC 의 요소 조립(IfcElementAssembly)은 요소를 모은 하나의 요소이고 분해 관계 IfcRelAggregates 로 부분을 단다.
    # IFC4 의 IfcElementAssemblyTypeEnum 에는 보 시스템 값이 없어 USERDEFINED + ObjectType 으로 알린다. 부분 보는 층에 담지 않는다(집합의 부분은 전체만 층에 담긴다)
    def _project_beamsys(self, eid, spec):
        e = self.ents[eid]
        e.Name = spec["name"]
        if hasattr(e, "ObjectType") and e.ObjectType != "BEAM_SYSTEM":
            e.ObjectType = "BEAM_SYSTEM"
        if hasattr(e, "PredefinedType") and e.PredefinedType != "USERDEFINED":
            e.PredefinedType = "USERDEFINED"
        if hasattr(e, "AssemblyPlace") and e.AssemblyPlace != "NOTDEFINED":
            e.AssemblyPlace = "NOTDEFINED"
        self._contain(eid, spec["level"])
        lp = self.ents[spec["level"]].ObjectPlacement
        if e.ObjectPlacement is None:
            self._place(e, lp, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        elif e.ObjectPlacement.PlacementRelTo != lp:
            e.ObjectPlacement.PlacementRelTo = lp
        self._stack_rel(eid, spec["parts"])

    # ------------------------------------------------------------ 트러스(W2 스물다섯 번째 PR, STR-08)
    # 트러스 = 형상 없는 IfcElementAssembly(PredefinedType TRUSS, AssemblyPlace NOTDEFINED, 층에 담긴다) + 자식 부재(현 IfcBeam, 웹 IfcMember BRACE)의 IfcRelAggregates
    # (GlobalId = part_guid(트러스, "agg"), 대상은 자식 순서). 근거: IFC4·IFC2X3 의 IfcElementAssemblyTypeEnum 에 TRUSS 가 있고(스키마로 확인), 요소 조립의 분해는
    # IfcRelAggregates 로 단다. 보 시스템과 달리 ObjectType 은 쓰지 않는다(열거값이 있다). 부분 부재는 층에 담지 않는다(집합의 부분은 전체만 층에 담긴다)
    def _project_truss(self, eid, spec):
        e = self.ents[eid]
        e.Name = spec["name"]
        if hasattr(e, "PredefinedType") and e.PredefinedType != "TRUSS":
            e.PredefinedType = "TRUSS"
        if hasattr(e, "AssemblyPlace") and e.AssemblyPlace != "NOTDEFINED":
            e.AssemblyPlace = "NOTDEFINED"
        self._contain(eid, spec["level"])
        lp = self.ents[spec["level"]].ObjectPlacement
        if e.ObjectPlacement is None:
            self._place(e, lp, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        elif e.ObjectPlacement.PlacementRelTo != lp:
            e.ObjectPlacement.PlacementRelTo = lp
        self._stack_rel(eid, spec["parts"])

    def _stack_rel(self, eid: str, parts) -> None:
        f = self.f
        e = self.ents[eid]
        gid = part_guid(eid, "agg")
        rel = next((r for r in (getattr(e, "IsDecomposedBy", None) or ()) if r.GlobalId == gid), None)
        want = [self.ents[c] for c in parts if c in self.ents]
        if not want:
            if rel is not None:
                f.remove(rel)
        elif rel is None:
            f.createIfcRelAggregates(gid, None, None, None, e, want)
        elif [x.id() for x in rel.RelatedObjects] != [x.id() for x in want]:
            rel.RelatedObjects = want

    # ------------------------------------------------------------ 벽 유형(W2 일곱 번째 PR, ARC-11)
    # 벽 유형 = IfcWallType(GlobalId = part_guid(유형 id, "walltype"), PredefinedType STANDARD, ElementType = 기능) + 유형에 붙는 IfcMaterialLayerSet
    # (IfcRelAssociatesMaterial, GlobalId = part_guid(유형, "walltype:mat")) + 그 유형의 벽들을 묶는 IfcRelDefinesByType(GlobalId = part_guid(유형, "walltype:rel"),
    # 대상은 벽 id 순서). 벽 자신의 층 구성 지정(IfcMaterialLayerSetUsage)은 이전과 같다. 정의(이름·층 구성)는 DoBIM_Defs 가 정본이고 이것은 투영이다.
    # 유형이 하나도 없으면 아무것도 만들지 않는다(기존 프로젝트의 IFC 그대로)
    def _by_guid(self, gid: str):
        try:
            return self.f.by_guid(gid)
        except RuntimeError:
            return None

    def sync_wall_types(self, m: dict) -> None:
        """m = {유형 id: (이름, 기능, 두께, 층 구성, 벽 id 들)} 에 IFC 를 맞춘다(엔진 flush 가 투영 뒤에 부른다)."""
        if self.base_mode and not self._wt_scanned:
            self._wt_scanned = True
            self._wt_scan_base({part_guid(t, "walltype") for t in m})
        if not m and not self._wt_sig:
            return
        for tid in sorted(set(self._wt_sig) - set(m)):
            self._wt_drop(tid)
        for tid in sorted(m):
            name, func, _thick, layers, walls = m[tid]
            sig = m[tid][:4]
            t = self._by_guid(part_guid(tid, "walltype"))
            if t is None:
                t = self.f.create_entity("IfcWallType", GlobalId=part_guid(tid, "walltype"), Name=name, Tag=tid, PredefinedType="STANDARD")
                self._wt_sig.pop(tid, None)
            if self._wt_sig.get(tid) != sig:
                if t.Tag != tid:   # Tag = 유형 id(GlobalId 가 그 id 의 결정적 함수라 투영 소유를 알아본다)
                    t.Tag = tid
                if t.Name != name:
                    t.Name = name
                if t.ElementType != func:
                    t.ElementType = func
                if t.PredefinedType != "STANDARD":
                    t.PredefinedType = "STANDARD"
                self._wt_material(tid, t, name, layers)
                self._wt_sig[tid] = sig
            self._wt_rel(tid, t, walls)

    def _wt_material(self, tid: str, t, name: str, layers, sfx: str = "walltype", mark: str = WALLTYPE_MARK) -> None:
        f = self.f
        mr = self._by_guid(part_guid(tid, f"{sfx}:mat"))
        cur = mr.RelatingMaterial if mr is not None else None
        if cur is not None and cur.is_a("IfcMaterialLayerSet") and cur.LayerSetName == name and \
                [(ly.Material.Name if ly.Material is not None else None, float(ly.LayerThickness)) for ly in cur.MaterialLayers] == [tuple(x) for x in layers]:
            return
        if mr is not None:
            f.remove(mr)
            if cur is not None and cur.is_a("IfcMaterialLayerSet") and not f.get_inverse(cur):
                self._drop_type_set(cur)
        if not layers:
            return
        lys = [f.create_entity("IfcMaterialLayer", Material=self._named_material(n), LayerThickness=float(th)) for n, th in layers]
        ls = f.create_entity("IfcMaterialLayerSet", MaterialLayers=lys, LayerSetName=name, Description=mark)
        f.create_entity("IfcRelAssociatesMaterial", GlobalId=part_guid(tid, f"{sfx}:mat"), RelatedObjects=[t], RelatingMaterial=ls)

    def _drop_type_set(self, ls) -> None:
        """유형 층 집합(Description = WALLTYPE_MARK)과 층을 지우고, 쓰던 재료가 다른 데서 안 쓰이면 함께 지운다."""
        f = self.f
        lys = list(ls.MaterialLayers)
        mats = [ly.Material for ly in lys if ly.Material is not None]
        f.remove(ls)
        for ly in lys:
            if not f.get_inverse(ly):
                f.remove(ly)
        for m_ in mats:
            try:
                self._gc_material(m_)
            except RuntimeError:
                pass

    def _wt_rel(self, tid: str, t, walls, sfx: str = "walltype", mark: str = WALLTYPE_MARK) -> None:
        f = self.f
        rel = self._by_guid(part_guid(tid, f"{sfx}:rel"))
        want = [self.ents[w] for w in walls if w in self.ents]
        if not want:
            if rel is not None:
                f.remove(rel)
        elif rel is None:
            f.create_entity("IfcRelDefinesByType", GlobalId=part_guid(tid, f"{sfx}:rel"), Description=mark, RelatedObjects=want, RelatingType=t)
        elif [x.id() for x in rel.RelatedObjects] != [x.id() for x in want] or rel.RelatingType != t:
            rel.RelatedObjects = want
            rel.RelatingType = t

    def _wt_drop(self, tid: str) -> None:
        t = self._by_guid(part_guid(tid, "walltype"))
        if t is not None:
            self._wt_drop_ent(t)
        self._wt_sig.pop(tid, None)

    @staticmethod
    def _wt_owned(f, t, sfx: str = "walltype", mark: str = WALLTYPE_MARK) -> bool:
        """투영이 만든 벽(지붕) 유형인가: Tag 가 유형 id 이고 GlobalId 가 그 id 의 결정적 값이다(또는 표식 붙은 타입 지정 관계·유형 층 집합이 있다)."""
        tag = getattr(t, "Tag", None)
        if isinstance(tag, str) and len(tag) == 22 and t.GlobalId == part_guid(tag, sfx):
            return True
        for r in f.get_inverse(t):
            if r.is_a("IfcRelDefinesByType") and r.Description == mark:
                return True
            if r.is_a("IfcRelAssociatesMaterial") and (r.RelatingMaterial.is_a("IfcMaterialLayerSet") or r.RelatingMaterial.is_a("IfcMaterialProfileSet")) \
                    and r.RelatingMaterial.Description == mark:   # 보 유형 단면 재료 집합(W2 열여덟 번째 PR)
                return True
        return False

    def _wt_drop_ent(self, t, mark: str = WALLTYPE_MARK) -> None:
        """벽(지붕) 유형 엔티티와 그 타입 지정 관계·유형 층 집합을 지운다."""
        f = self.f
        gid = t.GlobalId
        for r in list(f.get_inverse(t)):
            if r.is_a("IfcRelDefinesByType") and r.Description == mark:
                f.remove(r)
            elif r.is_a("IfcRelAssociatesMaterial") and r.RelatingMaterial.is_a("IfcMaterialLayerSet") and r.RelatingMaterial.Description == mark:
                ls = r.RelatingMaterial
                f.remove(r)
                if not f.get_inverse(ls):
                    self._drop_type_set(ls)
            elif r.is_a("IfcRelAssociatesMaterial") and r.RelatingMaterial.is_a("IfcMaterialProfileSet") and r.RelatingMaterial.Description == mark:
                ps = r.RelatingMaterial   # 보 유형 단면 재료 집합(W2 열여덟 번째 PR)
                f.remove(r)
                self._drop_profile_set(ps)
        if f.get_inverse(t):   # 다른 도구가 붙인 관계(속성셋 등)가 남았다: 제품 지우기가 함께 치운다
            api_root.remove_product(f, product=t)
        else:
            f.remove(t)
        if self.base_mode:
            self._types_by_gid.pop(gid, None)

    def _wt_scan_base(self, keep: set, cls: str = "IfcWallType", sfx: str = "walltype", mark: str = WALLTYPE_MARK) -> None:
        """가져온 파일(작업 사본)에 남은, 투영이 만든 벽(지붕) 유형 중 지금 유형이 아닌 것을 지운다(가져온 뒤 지운 유형: 다시 열어도 같은 IFC)."""
        for t in list(self.f.by_type(cls)):
            if t.GlobalId not in keep and self._wt_owned(self.f, t, sfx, mark):
                self._wt_drop_ent(t, mark)

    # ------------------------------------------------------------ 난간 유형(W2 열세 번째 PR, ARC-31): 벽·지붕 유형과 같은 투영
    # IfcRailingType(GlobalId = part_guid(유형 id, "railtype"), PredefinedType = 발루스터가 있으면 BALUSTRADE 아니면 GUARDRAIL, Tag = 유형 id) + 그 유형의
    # 난간(IfcRailing)들을 묶는 IfcRelDefinesByType(part_guid(유형, "railtype:rel")). IFC2X3 에도 IfcRailingType 이 있어 그대로 나간다. 유형 재료 집합은 두지 않는다
    def sync_rail_types(self, m: dict) -> None:
        """m = {유형 id: (이름, 발루스터 있음, 난간 id 들)} 에 IFC 를 맞춘다. 유형이 없으면 아무것도 하지 않는다."""
        if self.base_mode and not self._lt_scanned:
            self._lt_scanned = True
            self._wt_scan_base({part_guid(t, "railtype") for t in m}, "IfcRailingType", "railtype", RAILTYPE_MARK)
        if not m and not self._lt_sig:
            return
        for tid in sorted(set(self._lt_sig) - set(m)):
            t = self._by_guid(part_guid(tid, "railtype"))
            if t is not None:
                self._wt_drop_ent(t, RAILTYPE_MARK)
            self._lt_sig.pop(tid, None)
        for tid in sorted(m):
            name, bal, rails = m[tid]
            pre = "BALUSTRADE" if bal else "GUARDRAIL"
            t = self._by_guid(part_guid(tid, "railtype"))
            if t is None:
                t = self.f.create_entity("IfcRailingType", GlobalId=part_guid(tid, "railtype"), Name=name, Tag=tid, PredefinedType=pre)
                self._lt_sig.pop(tid, None)
            if self._lt_sig.get(tid) != (name, bal):
                if t.Tag != tid:
                    t.Tag = tid
                if t.Name != name:
                    t.Name = name
                if t.PredefinedType != pre:
                    t.PredefinedType = pre
                self._lt_sig[tid] = (name, bal)
            self._wt_rel(tid, t, rails, "railtype", RAILTYPE_MARK)

    # ------------------------------------------------------------ 기초 유형(W2 스물아홉 번째 PR, STR-05): 난간 유형과 같은 투영
    # IfcFootingType(GlobalId = part_guid(유형 id, "fndtype"), PredefinedType = PAD_FOOTING(독립)·STRIP_FOOTING(줄), Tag = 유형 id) + 그 유형의 기초(IfcFooting)들을
    # 묶는 IfcRelDefinesByType(part_guid(유형, "fndtype:rel")). IFC2X3 에는 IfcFootingType 이 없어 변환(ifc2x3.to_ifc2x3)이 유형과 관계를 뺀다(손실로 알린다)
    def sync_foundation_types(self, m: dict) -> None:
        """m = {유형 id: (이름, 형식, 기초 id 들)} 에 IFC 를 맞춘다. 유형이 없으면 아무것도 하지 않는다."""
        if self.base_mode and not self._ft_scanned:
            self._ft_scanned = True
            self._wt_scan_base({part_guid(t, "fndtype") for t in m}, "IfcFootingType", "fndtype", FOOTINGTYPE_MARK)
        if not m and not self._ft_sig:
            return
        for tid in sorted(set(self._ft_sig) - set(m)):
            t = self._by_guid(part_guid(tid, "fndtype"))
            if t is not None:
                self._wt_drop_ent(t, FOOTINGTYPE_MARK)
            self._ft_sig.pop(tid, None)
        for tid in sorted(m):
            name, form, fnds = m[tid]
            pre = "PAD_FOOTING" if form == "isolated" else "STRIP_FOOTING"
            t = self._by_guid(part_guid(tid, "fndtype"))
            if t is None:
                t = self.f.create_entity("IfcFootingType", GlobalId=part_guid(tid, "fndtype"), Name=name, Tag=tid, PredefinedType=pre)
                self._ft_sig.pop(tid, None)
            if self._ft_sig.get(tid) != (name, form):
                if t.Tag != tid:
                    t.Tag = tid
                if t.Name != name:
                    t.Name = name
                if t.PredefinedType != pre:
                    t.PredefinedType = pre
                self._ft_sig[tid] = (name, form)
            self._wt_rel(tid, t, fnds, "fndtype", FOOTINGTYPE_MARK)

    # ------------------------------------------------------------ 보 유형(W2 열다섯 번째 PR, STR-02): 난간 유형과 같은 투영
    # IfcBeamType(GlobalId = part_guid(유형 id, "beamtype"), PredefinedType BEAM, Tag = 유형 id) + 그 유형의 보(IfcBeam)들을 묶는
    # IfcRelDefinesByType(part_guid(유형, "beamtype:rel")). IFC2X3 에도 IfcBeamType(BEAM)이 있어 그대로 나간다. 단면은 보마다의 몸체 프로필이 담는다
    def sync_beam_types(self, m: dict, braces: dict | None = None) -> None:
        """m = {유형 id: (이름, 보 id 들, 재료 묶음)} 에 IFC 를 맞춘다. 유형이 없으면 아무것도 하지 않는다.
        braces(W2 스물네 번째 PR) = 가새가 쓰는 유형의 같은 표: IfcMemberType(PredefinedType BRACE, GlobalId = part_guid(유형, "beamtype:member"))로 묶는다
        (IFC 는 IfcMember 가 IfcBeamType 을 쓰는 것을 허용하지 않는다). 가새가 없으면 이전과 같다."""
        self._sync_btypes(m, "IfcBeamType", "beamtype", "BEAM", self._bt_sig, "_bt_scanned")
        self._sync_btypes(braces or {}, "IfcMemberType", "beamtype:member", "BRACE", self._mt_sig, "_mt_scanned")

    def _sync_btypes(self, m: dict, cls: str, sfx: str, pre: str, sigs: dict, scanned_attr: str) -> None:
        if self.base_mode and not getattr(self, scanned_attr):
            setattr(self, scanned_attr, True)
            self._wt_scan_base({part_guid(t, sfx) for t in m}, cls, sfx, BEAMTYPE_MARK)
        if not m and not sigs:
            return
        for tid in sorted(set(sigs) - set(m)):
            t = self._by_guid(part_guid(tid, sfx))
            if t is not None:
                self._wt_drop_ent(t, BEAMTYPE_MARK)
            sigs.pop(tid, None)
        for tid in sorted(m):
            name, beams, mat = m[tid]
            t = self._by_guid(part_guid(tid, sfx))
            if t is None:
                t = self.f.create_entity(cls, GlobalId=part_guid(tid, sfx), Name=name, Tag=tid, PredefinedType=pre)
                sigs.pop(tid, None)
            if sigs.get(tid) != (name, mat):
                if t.Tag != tid:
                    t.Tag = tid
                if t.Name != name:
                    t.Name = name
                if t.PredefinedType != pre:
                    t.PredefinedType = pre
                self._bt_material(tid, t, mat, sfx)
                sigs[tid] = (name, mat)
            self._wt_rel(tid, t, beams, sfx, BEAMTYPE_MARK)

    def _bt_material(self, tid: str, t, mat, sfx: str = "beamtype") -> None:
        """보 유형 재료(W2 열여덟 번째 PR): IfcBeamType 에 IfcMaterialProfileSet(재료 + 단면 프로필, Description = BEAMTYPE_MARK)을
        IfcRelAssociatesMaterial(part_guid(유형, "beamtype:mat"))로 붙인다. mat = (재료, 단면 표기, 단면 (키, 값) 들) 또는 None(재료 없음 = 붙이지 않는다).
        보마다의 사용(IfcMaterialProfileSetUsage)은 보 투영이 소유한다(벽 유형 층 집합과 벽의 층 사용처럼 따로 둔다)."""
        f = self.f
        mr = self._by_guid(part_guid(tid, f"{sfx}:mat"))
        cur = mr.RelatingMaterial if mr is not None else None
        if mat is not None:
            sc = dict(mat[2])
            if cur is not None and cur.is_a("IfcMaterialProfileSet") and self._profile_sig(cur) == self._want_sig(mat[0], mat[1], sc):
                return
        if mr is not None:
            f.remove(mr)
            if cur is not None and cur.is_a("IfcMaterialProfileSet"):
                self._drop_profile_set(cur)
        if mat is None:
            return
        ps = self._profile_set(mat[0], mat[1], dict(mat[2]), BEAMTYPE_MARK)
        f.create_entity("IfcRelAssociatesMaterial", GlobalId=part_guid(tid, f"{sfx}:mat"), RelatedObjects=[t], RelatingMaterial=ps)

    # ------------------------------------------------------------ 지붕 유형(W2 여덟 번째 PR): 벽 유형과 같은 투영
    # IfcRoofType(GlobalId = part_guid(유형 id, "rooftype"), PredefinedType NOTDEFINED, ElementType = 기능, Tag = 유형 id) + 유형 IfcMaterialLayerSet
    # (part_guid(유형, "rooftype:mat")) + 그 유형의 지붕(IfcRoof)들을 묶는 IfcRelDefinesByType(part_guid(유형, "rooftype:rel")). IFC2x3 은 IfcSlabType(ROOF)로 내린다
    def sync_roof_types(self, m: dict) -> None:
        """m = {유형 id: (이름, 기능, 두께, 층 구성, 지붕 id 들)} 에 IFC 를 맞춘다(엔진 flush 가 투영 뒤에 부른다). 유형이 없으면 아무것도 하지 않는다."""
        if self.base_mode and not self._rt_scanned:
            self._rt_scanned = True
            keep = {part_guid(t, "rooftype") for t in m}
            self._wt_scan_base(keep, "IfcRoofType", "rooftype", ROOFTYPE_MARK)
            self._wt_scan_base(keep, "IfcSlabType", "rooftype", ROOFTYPE_MARK)   # IFC2x3 에서 올린 파일: 지붕 유형이 IfcSlabType(ROOF)로 왔다
        if not m and not self._rt_sig:
            return
        for tid in sorted(set(self._rt_sig) - set(m)):
            t = self._by_guid(part_guid(tid, "rooftype"))
            if t is not None:
                self._wt_drop_ent(t, ROOFTYPE_MARK)
            self._rt_sig.pop(tid, None)
        for tid in sorted(m):
            name, func, _thick, layers, roofs = m[tid]
            sig = m[tid][:4]
            t = self._by_guid(part_guid(tid, "rooftype"))
            if t is not None and not t.is_a("IfcRoofType"):   # IFC2x3 에서 올린 IfcSlabType(ROOF): IFC4 는 IfcRoof 의 유형이 IfcRoofType 이어야 한다
                self._wt_drop_ent(t, ROOFTYPE_MARK)
                t = None
            if t is None:
                t = self.f.create_entity("IfcRoofType", GlobalId=part_guid(tid, "rooftype"), Name=name, Tag=tid, PredefinedType="NOTDEFINED")
                self._rt_sig.pop(tid, None)
            if self._rt_sig.get(tid) != sig:
                if t.Tag != tid:
                    t.Tag = tid
                if t.Name != name:
                    t.Name = name
                if t.ElementType != func:
                    t.ElementType = func
                if t.PredefinedType != "NOTDEFINED":
                    t.PredefinedType = "NOTDEFINED"
                self._wt_material(tid, t, name, layers, "rooftype", ROOFTYPE_MARK)
                self._rt_sig[tid] = sig
            self._wt_rel(tid, t, roofs, "rooftype", ROOFTYPE_MARK)

    # ------------------------------------------------------------ 통심선 IfcGrid(W2 열 번째 PR, ARC-38)
    # 통심선(grid)은 비 IFC 의도 요소(정의는 DoBIM_Defs)이고 이것은 그 투영이다: 모델 전체에 IfcGrid 하나(GlobalId = part_guid(건물, "grid"),
    # 건물에 담긴다(IfcRelContainedInSpatialStructure, part_guid(건물, "grid:contain")), 배치 = 건물 좌표계). 축은 IfcGridAxis(AxisTag = 기호,
    # 직선 = 2D IfcPolyline, 원호 = IfcTrimmedCurve(IfcCircle, 끝은 직교 좌표 점)). U 축 = 세로에 가까운 직선(|dy| > |dx|), V 축 = 나머지 직선과 원호,
    # 축마다 기호·id 순서. IFC 는 U·V 축이 모두 하나 이상이어야 해서 한 방향 통심선만 있으면 IfcGrid 를 내보내지 않는다. 형상 표현은 두지 않는다(축 곡선이 정본).
    # 명세 서명을 Description("DoBIM grid <서명>")에 적어, 가져온 파일의 IfcGrid 가 지금 명세와 같으면 그대로 둔다(내보내기 바이트가 같다)
    def _grid_owned(self, e) -> bool:
        d = getattr(e, "Description", None)
        return self.building is not None and e.GlobalId == part_guid(self.building.GlobalId, "grid") and isinstance(d, str) and d.startswith(GRID_MARK)

    @staticmethod
    def grid_want(m: dict):
        """{통심선 id: (기호, 선분, 원호 정보 또는 None)} -> (U 축들, V 축들) 또는 None(한 방향만). 축 = (기호, ("line", x1, y1, x2, y2) | ("arc", ...))."""
        us, vs = [], []
        for gid in sorted(m, key=lambda k: (m[k][0], k)):
            name, ln, ai = m[gid]
            if ai is not None:
                cx, cy, r, a0, sg, sw = ai
                p0, p1 = (float(ln[0]), float(ln[1])), (float(ln[2]), float(ln[3]))
                vs.append((name, ("arc", float(cx), float(cy), float(r), p0, p1, sg > 0)))
            else:
                ax = (name, ("line",) + tuple(float(x) for x in ln))
                (us if abs(ln[3] - ln[1]) > abs(ln[2] - ln[0]) else vs).append(ax)
        if (not us or not vs) and len(us) + len(vs) >= 2:   # 한 묶음뿐(방사 통심선 부채꼴 등): 방향각(0~180도) 평균의 양쪽으로 나눈다
            allx = [x for x in us + vs if x[1][0] == "line"]
            if len(allx) == len(us) + len(vs):
                def ang(x):
                    _, x1, y1, x2, y2 = x[1]
                    return AG.atan2(y2 - y1, x2 - x1) % AG.PI
                mean = sum(ang(x) for x in allx) / len(allx)
                us = [x for x in allx if ang(x) < mean - 1e-9]
                vs = [x for x in allx if ang(x) >= mean - 1e-9]
        if not us or not vs:
            return None
        return (tuple(us), tuple(vs))

    def _grid_drop(self, e) -> None:
        f = self.f
        for ax in list(e.UAxes or ()) + list(e.VAxes or ()) + list(getattr(e, "WAxes", None) or ()):
            cur = ax.AxisCurve
            f.remove(ax)
            ue.remove_deep2(f, cur)
        for r in list(f.get_inverse(e)):
            if r.is_a("IfcRelContainedInSpatialStructure"):
                if len(r.RelatedElements) <= 1:
                    f.remove(r)
                else:
                    r.RelatedElements = [x for x in r.RelatedElements if x != e]
        pl = e.ObjectPlacement
        f.remove(e)
        if pl is not None and not f.get_inverse(pl):
            ue.remove_deep2(f, pl)

    def sync_grids(self, m: dict) -> None:
        """m = {통심선 id: (기호, 선분 [x1,y1,x2,y2], 원호 정보 (cx,cy,r,a0,sg,sw) 또는 None)} 에 IfcGrid 를 맞춘다(엔진 flush 가 투영 뒤에 부른다).
        통심선이 없으면(투영한 적도 없으면) 아무것도 하지 않는다(기존 프로젝트의 IFC 그대로)."""
        if self.building is None:
            return
        want = self.grid_want(m) if m else None
        sig = None if want is None else hashlib.sha256(json.dumps(want).encode("utf-8")).hexdigest()[:16]
        if self.base_mode and not self._grid_scanned:
            self._grid_scanned = True
            for e in list(self.f.by_type("IfcGrid")):
                if self._grid_owned(e):
                    if sig is not None and e.Description == f"{GRID_MARK} {sig}" and self._grid_ent is None:
                        self._grid_ent, self._grid_sig = e, sig
                    else:
                        self._grid_drop(e)
        if sig == self._grid_sig:
            return
        if self._grid_ent is not None:
            self._grid_drop(self._grid_ent)
            self._grid_ent, self._grid_sig = None, None
        if want is None:
            return
        f = self.f
        bg = self.building.GlobalId

        def curve(c):
            if c[0] == "line":
                return f.createIfcPolyline([f.createIfcCartesianPoint([c[1], c[2]]), f.createIfcCartesianPoint([c[3], c[4]])])
            _, cx, cy, r, p0, p1, ccw = c
            circ = f.createIfcCircle(f.createIfcAxis2Placement2D(f.createIfcCartesianPoint([cx, cy]), None), r)
            return f.createIfcTrimmedCurve(circ, [f.createIfcCartesianPoint(list(p0))], [f.createIfcCartesianPoint(list(p1))], ccw, "CARTESIAN")
        us = [f.createIfcGridAxis(name, curve(c), True) for name, c in want[0]]
        vs = [f.createIfcGridAxis(name, curve(c), True) for name, c in want[1]]
        pl = f.createIfcLocalPlacement(self.building.ObjectPlacement, f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, 0.0, 0.0]), None, None))
        e = f.create_entity("IfcGrid", GlobalId=part_guid(bg, "grid"), Name="Grid", Description=f"{GRID_MARK} {sig}", ObjectPlacement=pl, UAxes=us, VAxes=vs)
        f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=part_guid(bg, "grid:contain"), RelatedElements=[e], RelatingStructure=self.building)
        self._grid_ent, self._grid_sig = e, sig

    def grid_owned_gids(self) -> set:
        """투영이 만든 IfcGrid·조립품 IfcElementAssembly(W2 열한 번째 PR)의 GlobalId(가져오기·가지치기가 요소로 세지 않는다)."""
        return {e.GlobalId for e in self.f.by_type("IfcGrid") if self._grid_owned(e)} | self._asm_owned_gids()

    # ------------------------------------------------------------ 모델 그룹·조립품(W2 열한 번째 PR, ARC-46·COL-11)
    # 모델 그룹 배치 = IfcGroup(GlobalId = part_guid(배치 id, "mgroup"), Name = 배치 이름, ObjectType = 정의 이름, Description = "DoBIM model group <배치 id>")
    #   + IfcRelAssignsToGroup(part_guid(배치, "mgroup:rel"), 부속 = 부속 번호 순서). 그룹은 제품이 아니라 배치·형상이 없다(부속이 형상의 정본).
    # 조립품 = IfcElementAssembly(part_guid(조립품 id, "assembly"), Name, ObjectType = 유형 이름, PredefinedType USERDEFINED, AssemblyPlace NOTDEFINED,
    #   Description = "DoBIM assembly <조립품 id>", 배치 = 첫 부속의 층 좌표계 원점, 형상 없음) + 그 층(없으면 건물)에 담는 IfcRelContainedInSpatialStructure
    #   (part_guid(조립품, "assembly:contain")) + 부속을 모으는 IfcRelAggregates(part_guid(조립품, "assembly:agg"), 부속 순서). 부속의 층 담기는 그대로 둔다.
    # 정의(DoBIM_Defs)가 정본이고 이것은 투영이다. 그룹·조립품이 없으면 아무것도 만들지 않는다(기존 프로젝트의 IFC 그대로)
    def _asm_owned_gids(self) -> set:
        return {e.GlobalId for e in self.f.by_type("IfcElementAssembly") if _asm_owned(e)}

    @staticmethod
    def _grp_owned(e) -> bool:
        d = getattr(e, "Description", None)
        return isinstance(d, str) and d.startswith(GROUP_MARK + " ") and len(d) == len(GROUP_MARK) + 23 and e.GlobalId == part_guid(d[-22:], "mgroup")

    def _grp_drop(self, e) -> None:
        f = self.f
        for r in list(f.get_inverse(e)):
            if r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup == e:
                f.remove(r)
        if f.get_inverse(e):   # 다른 도구가 붙인 관계(속성셋 등)
            api_root.remove_product(f, product=e)
        else:
            f.remove(e)

    def _asm_drop(self, e) -> None:
        f = self.f
        for r in list(f.get_inverse(e)):
            if r.is_a("IfcRelAggregates") and r.RelatingObject == e:
                f.remove(r)
            elif r.is_a("IfcRelContainedInSpatialStructure"):
                if len(r.RelatedElements) <= 1:
                    f.remove(r)
                else:
                    r.RelatedElements = [x for x in r.RelatedElements if x != e]
        pl = e.ObjectPlacement
        if f.get_inverse(e):
            api_root.remove_product(f, product=e)
        else:
            f.remove(e)
            if pl is not None and not f.get_inverse(pl):
                ue.remove_deep2(f, pl)

    def _grp_scan(self, keep: set) -> None:
        """가져온 파일(작업 사본)에 남은, 투영이 만든 그룹·조립품 중 지금 것이 아닌 것을 지운다(가져온 뒤 지운 것: 다시 열어도 같은 IFC)."""
        for e in list(self.f.by_type("IfcGroup")):
            if e.is_a() == "IfcGroup" and self._grp_owned(e) and e.GlobalId not in keep:
                self._grp_drop(e)
        for e in list(self.f.by_type("IfcElementAssembly")):
            if _asm_owned(e) and e.GlobalId not in keep:
                self._asm_drop(e)

    def _members_rel(self, gid: str, cls: str, src_attr: str, dst_attr: str, owner, want: list) -> None:
        """owner 의 묶음 관계(GlobalId gid)를 부속 want 에 맞춘다. 부속이 없으면 관계를 지운다."""
        f = self.f
        rel = self._by_guid(gid)
        if not want:
            if rel is not None:
                f.remove(rel)
        elif rel is None:
            f.create_entity(cls, GlobalId=gid, **{src_attr: owner, dst_attr: want})
        elif [x.id() for x in getattr(rel, dst_attr)] != [x.id() for x in want] or getattr(rel, src_attr) != owner:
            setattr(rel, dst_attr, want)
            setattr(rel, src_attr, owner)

    def sync_groups(self, groups: dict, asms: dict) -> None:
        """groups = {배치 id: (이름, 정의 이름, 부속 id 들)}, asms = {조립품 id: (이름, 유형, 층 id 또는 None, 부속 id 들)} 에 IFC 를 맞춘다(엔진 flush 가 투영 뒤에 부른다)."""
        if self.base_mode and not self._grp_scanned:
            self._grp_scanned = True
            self._grp_scan({part_guid(g, "mgroup") for g in groups} | {part_guid(a, "assembly") for a in asms})
        if not groups and not asms and not self._grp_sig and not self._asm_sig:
            return
        f = self.f
        for gid in sorted(set(self._grp_sig) - set(groups)):
            e = self._by_guid(part_guid(gid, "mgroup"))
            if e is not None:
                self._grp_drop(e)
            self._grp_sig.pop(gid)
        for aid in sorted(set(self._asm_sig) - set(asms)):
            e = self._by_guid(part_guid(aid, "assembly"))
            if e is not None:
                self._asm_drop(e)
            self._asm_sig.pop(aid)
        for gid in sorted(groups):
            name, tname, members = groups[gid]
            want = [self.ents[m] for m in members if m in self.ents]
            sig = (name, tname, tuple(x.id() for x in want))
            e = self._by_guid(part_guid(gid, "mgroup"))
            if e is not None and self._grp_sig.get(gid) == sig:
                continue
            if e is None:
                e = f.create_entity("IfcGroup", GlobalId=part_guid(gid, "mgroup"), Name=name, Description=f"{GROUP_MARK} {gid}", ObjectType=tname)
            else:
                for k, v in (("Name", name), ("ObjectType", tname), ("Description", f"{GROUP_MARK} {gid}")):
                    if getattr(e, k) != v:
                        setattr(e, k, v)
            self._members_rel(part_guid(gid, "mgroup:rel"), "IfcRelAssignsToGroup", "RelatingGroup", "RelatedObjects", e, want)
            self._grp_sig[gid] = sig
        for aid in sorted(asms):
            name, tname, level, members = asms[aid]
            want = [self.ents[m] for m in members if m in self.ents]
            host = self.ents[level] if level in self.ents else self.building
            sig = (name, tname, level, tuple(x.id() for x in want))
            e = self._by_guid(part_guid(aid, "assembly"))
            if e is not None and self._asm_sig.get(aid) == sig:
                continue
            rel_to = host.ObjectPlacement if host is not None else None
            if e is None:
                e = f.create_entity("IfcElementAssembly", GlobalId=part_guid(aid, "assembly"), Name=name, Description=f"{ASM_MARK} {aid}", ObjectType=tname,
                                    ObjectPlacement=self._placement(rel_to), AssemblyPlace="NOTDEFINED", PredefinedType="USERDEFINED")
            else:
                for k, v in (("Name", name), ("ObjectType", tname), ("Description", f"{ASM_MARK} {aid}"), ("AssemblyPlace", "NOTDEFINED"), ("PredefinedType", "USERDEFINED")):
                    if getattr(e, k) != v:
                        setattr(e, k, v)
                if e.ObjectPlacement is None:
                    e.ObjectPlacement = self._placement(rel_to)
                elif e.ObjectPlacement.PlacementRelTo != rel_to:
                    e.ObjectPlacement.PlacementRelTo = rel_to
            if host is not None:
                cg = part_guid(aid, "assembly:contain")
                cur = [r for r in f.get_inverse(e) if r.is_a("IfcRelContainedInSpatialStructure")]
                if not (len(cur) == 1 and cur[0].GlobalId == cg and cur[0].RelatingStructure == host and list(cur[0].RelatedElements) == [e]):
                    for r in cur:
                        if len(r.RelatedElements) <= 1:
                            f.remove(r)
                        else:
                            r.RelatedElements = [x for x in r.RelatedElements if x != e]
                    f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=cg, RelatedElements=[e], RelatingStructure=host)
            self._members_rel(part_guid(aid, "assembly:agg"), "IfcRelAggregates", "RelatingObject", "RelatedObjects", e, want)
            self._asm_sig[aid] = sig

    # ------------------------------------------------------------ 벽 조인 연결(W2 아흔두 번째 PR, baseline.md 151절)
    # 저작 벽끼리의 조인(joins) 하나마다 IfcRelConnectsPathElements 하나(GlobalId = part_guid(작은 id, "wconn:큰 id"), Description = WALLCONN_MARK,
    # RelatingElement = 작은 id 벽, RelatedElement = 큰 id 벽, 끝 종류 = commands.join_conn). 조인·T 표식·벽 축이 정본이고 이것은 투영이다
    # (DoBIM_Intent 가 왕복을 맡는다: 가져올 때 이 관계는 읽지 않고, 첫 투영이 의도에서 다시 맞춘다). 조인이 하나도 없으면 아무것도 만들지 않는다
    def _wc_forget(self, eid: str) -> None:
        for pair in self._wc_idx.pop(eid, ()):
            self._wc.pop(pair, None)
            for w in pair:
                s = self._wc_idx.get(w)
                if s is not None:
                    s.discard(pair)
                    if not s:
                        del self._wc_idx[w]

    def _wc_put(self, pair: tuple, a: str, b: str, rel, pri: tuple = ((), ())) -> None:
        self._wc[pair] = (a, b, rel, pri)
        for w in pair:
            self._wc_idx.setdefault(w, set()).add(pair)

    def _wc_drop(self, pair: tuple) -> None:
        a, b, rel, _pri = self._wc.pop(pair)
        for w in pair:
            s = self._wc_idx.get(w)
            if s is not None:
                s.discard(pair)
                if not s:
                    del self._wc_idx[w]
        self.f.remove(rel)

    @staticmethod
    def _wc_owned(r) -> bool:
        return getattr(r, "Description", None) == WALLCONN_MARK and r.RelatingElement is not None and r.RelatedElement is not None

    def sync_wall_connects(self, want: dict, authored=None, touched=None, dirty=None) -> None:
        """want = {(작은 벽 id, 큰 벽 id): (Relating 끝, Related 끝[, Relating 우선순위, Related 우선순위])} 에 IFC 를 맞춘다(엔진 flush 가 투영 뒤에 부른다). 끝 = ATSTART|ATEND|ATPATH.
        우선순위(층마다 값 하나, 0..100 정수)는 접합 순서를 정한 L 모서리에만 붙는다: 모서리를 닫는 벽이 더 높다. 없으면 빈 목록(이전 출력과 같다).
        authored(id) 는 그 벽이 저작 요소인가: 가져온 파일에 남은 투영 소유 관계 중 지금 조인이 아닌 것은 지우되, 한쪽이라도 저작이 아니면(외래·분리 벽) 그대로 둔다.
        조인이 없고 투영한 관계도 없으면 아무것도 하지 않는다(조인 없는 프로젝트의 IFC 그대로).
        touched·dirty(W2 아흔네 번째 PR)를 주면 증분이다: 지난 맞춤 뒤 want 가 달라졌을 수 있는 쌍(touched)과 신원·행이 바뀐 벽(dirty)이 낀 관계만 본다.
        want 는 늘 전체 표다. 안 주면(None) 전체를 본다. 가져온 파일의 관계를 처음 훑는 호출은 늘 전체다."""
        f = self.f
        if self.base_mode and not self._wc_scanned:
            touched = None   # 파일에서 읽은 관계가 상태에 처음 올라온다: 표와 전체를 견줘야 한다
            self._wc_scanned = True
            for r in list(f.by_type("IfcRelConnectsPathElements")):
                if not self._wc_owned(r):
                    # 결함 파일(W2 백열두 번째 PR): 투영 표식이 있고 한쪽 끝이 빈 관계는 연결이 아니다. 그대로 두면 그 쌍이 조인인 동안의 세션은 같은 GlobalId 로
                    # 새것을 만들며 지우지만, 벽을 지운 뒤 다시 연 세션에는 남아 같은 모델의 IFC 가 갈렸다. 남은 끝이 저작 벽이거나 없으면 처음 훑을 때 치운다
                    if getattr(r, "Description", None) == WALLCONN_MARK and (r.RelatingElement is None or r.RelatedElement is None):
                        gid = getattr(r.RelatingElement or r.RelatedElement, "GlobalId", None)
                        if (r.RelatingElement is None and r.RelatedElement is None) or authored is None or authored(gid):
                            f.remove(r)
                    continue
                pair = (r.RelatingElement.GlobalId, r.RelatedElement.GlobalId)
                if pair in self._wc or pair[0] not in self.ents or pair[1] not in self.ents:
                    if pair in self._wc:   # 같은 쌍의 중복 관계: 하나만 둔다
                        f.remove(r)
                    continue
                self._wc_put(pair, r.RelatingConnectionType, r.RelatedConnectionType, r, (tuple(r.RelatingPriorities or ()), tuple(r.RelatedPriorities or ())))
        if not want and not self._wc:
            return
        if touched is None:
            drops, ups = sorted(set(self._wc) - set(want)), sorted(want)
        else:   # 증분: 다시 볼 쌍 = 표가 달라졌을 수 있는 쌍 + 행이 바뀐 벽이 낀 기존 관계(그 벽이 지워졌다 돌아오면 관계 상태가 비어 있다). 나머지는 전체 맞춤이 건드리지 않는 쌍이다
            cand = set(touched)
            for w in dirty or ():
                cand.update(self._wc_idx.get(w, ()))
            drops = sorted(p for p in cand if p in self._wc and p not in want)
            ups = sorted(p for p in cand if p in want)
        for pair in drops:
            if authored is None or (authored(pair[0]) and authored(pair[1])):
                self._wc_drop(pair)
        for pair in ups:
            self._wc_upsert(pair, want[pair])

    def _wc_upsert(self, pair: tuple, val: tuple) -> None:
        """표의 한 쌍에 IFC 를 맞춘다: 관계가 있으면 끝 종류·우선순위만 고치고, 없으면 만든다."""
        f = self.f
        a, b, *pr = val   # 접합 순서(W2 아흔세 번째 PR)를 정한 쌍만 (.., Relating 우선순위, Related 우선순위) 가 더 붙는다: 정하지 않은 쌍은 빈 목록(이전과 같다)
        pri = (tuple(pr[0]), tuple(pr[1])) if pr else ((), ())
        have = self._wc.get(pair)
        if have is not None:
            if (have[0], have[1], have[3]) != (a, b, pri):
                rel = have[2]
                rel.RelatingConnectionType, rel.RelatedConnectionType = a, b
                if have[3] != pri:
                    rel.RelatingPriorities, rel.RelatedPriorities = list(pri[0]), list(pri[1])
                self._wc[pair] = (a, b, rel, pri)
            return
        lo, hi = pair
        if lo not in self.ents or hi not in self.ents:
            return
        gid = part_guid(lo, f"wconn:{hi}")
        old = self._by_guid(gid)
        if old is not None:   # 같은 GlobalId 의 연결 관계가 파일에 이미 있다(표식을 잃은 이전 투영 등): 새로 만들 것으로 갈음한다. 다른 클래스면 GlobalId 가 겹치는 외래 개체라 건드리지 않는다
            if not old.is_a("IfcRelConnectsPathElements"):
                return
            f.remove(old)
        rel = f.create_entity("IfcRelConnectsPathElements", GlobalId=gid, Description=WALLCONN_MARK, RelatingElement=self.ents[lo],
                              RelatedElement=self.ents[hi], RelatingPriorities=list(pri[0]), RelatedPriorities=list(pri[1]), RelatedConnectionType=b, RelatingConnectionType=a)
        self._wc_put(pair, a, b, rel, pri)

    def flush_rels(self) -> None:
        """일괄 모드에서 모아 둔 층 담기·타입 관계 추가를 반영한다(모은 것이 없으면 아무것도 하지 않는다)."""
        pend, self._pend_contain = self._pend_contain, {}
        for level_id, els in pend.items():
            if self._bulk is not None:   # 묶음 쓰기가 이 층의 요소를 모아 두었으면 먼저 쓴다: 아래 호출이 같은 관계의 목록에 더한 것을 나중의 모아 쓰기가 덮어쓴다
                self._bulk_sync("c", level_id)
            api_spatial.assign_container(self.f, products=els, relating_structure=self.ents[level_id])
        pend, self._pend_type = self._pend_type, {}
        for tid, els in pend.items():
            rel = self.typerels[tid]
            rel.RelatedObjects = list(rel.RelatedObjects) + els

    def _project_wall(self, eid, spec):
        e = self.ents[eid]
        self._set(e, "Name", spec["name"])
        x, y = spec["origin"]
        c, sn = spec["xdir"]
        # 층에 담는 호출이 배치를 건드릴 수 있으므로 담은 뒤에 배치를 확정한다
        if "part_of" in spec:   # 스택 벽 부분 벽(W2 일곱 번째 PR): 층이 아니라 스택 벽(전체)에 집합된다. 층에는 전체만 담긴다
            self._uncontain(eid)
        else:
            self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (x, y, 0.0), (c, sn, 0.0))
        if "arc" in spec:   # 곡선 벽(W2 ARC-04): 바깥·안쪽 호와 양 끝 선의 닫힌 복합 곡선을 돌출하고, 축 표현(IfcTrimmedCurve(IfcCircle))을 단다
            rep0 = e.Representation.Representations[0] if e.Representation is not None else None
            if "top" in spec:   # 상단 윤곽(W2 세 번째 PR): 윗변이 기울어 돌출이 아니다. 조각마다 닫힌 다면체(IfcFacetedBrep) 여럿, 표현 종류 Brep
                self._set_body(e, self._arc_top_breps(spec))
                e.Representation.Representations[0].RepresentationType = "Brep"
            else:
                self._set_body(e, self._arc_solid(spec))
                if rep0 is not None and rep0.RepresentationType == "Brep":   # 상단 윤곽을 뗐다: 돌출로 되돌린다
                    rep0.RepresentationType = "SweptSolid"
            self._set_axis(e, self._arc_curve(spec["arc"], spec["footprint"][0][0], spec["footprint"][1][0], 0.0))
        elif "top" in spec:   # 벽 상단 윤곽(21단계): 지역 (u, z) 수직 윤곽(바닥 ~ 상단 윤곽)을 두께 방향으로 돌출한다(평면 윤곽은 늘 직사각형이라 같은 형상)
            self._set_body(e, self._vprofile_solid(spec["top"], spec["thickness"] / 2.0, spec["thickness"]))
        else:
            self._set_body(e, self._solid(spec["footprint"], spec["height"], spec.get("base", 0.0)))   # 바닥 오프셋(22단계): 배치는 레벨 그대로, 몸체만 올리고 내린다
        if "cuts" in spec:   # 벽 잘라내기(23단계): 몸체 = IfcBooleanResult(DIFFERENCE) 사슬(상자 하나씩 뺀다), 표현 종류 CSG. 없으면 몸체는 이전과 같다
            self._cut_body(e, spec["cuts"], spec["cut_range"])
        elif e.Representation.Representations[0].RepresentationType == "CSG":   # 잘라내기를 뗐다: 표현 종류를 돌출로 되돌린다
            e.Representation.Representations[0].RepresentationType = "SweptSolid"
        layers = spec.get("layers")   # 벽 층 구성: 지역 +v 방향 순서(첫 층 = -v 면), 기준선(축선)에서 -두께/2 만큼 떨어져 시작한다
        if layers:
            self._assign_layers(e, layers, "AXIS2", "POSITIVE", -sum(t for _, t in layers) / 2.0, pairs_label(layers))
        else:
            self._clear_layers(e)
        # 모양 개구부(18단계): 벽 지역 (u, z) 윤곽을 두께 방향(지역 y)으로 벽보다 양쪽 10mm 더 길게 돌출한 IfcOpeningElement. 없으면 부속도 없다(이전과 같다)
        ops = spec.get("openings", ())
        xops = spec.get("xopenings", ())   # 다른 벽의 창이 함께 자르는 개구부(25단계): 부속 키는 인스턴스 id 라 순서가 바뀌어도 GlobalId 가 같다
        sweeps = spec.get("sweeps", ())   # 벽 스윕·리빌(W2 서른한 번째 PR, ARC-10): 스윕 = IfcCovering(+IfcRelCoversBldgElements), 리빌 = IfcOpeningElement RECESS. 없으면 이전과 같다
        if ops or xops or spec.get("voids") or sweeps or eid in self.parts:
            half = spec.get("thickness", 0.0) / 2.0 + 10.0
            wanted = {f"opening:{i}": {"cls": "IfcOpeningElement", "name": f"{spec['name']}-opening{i + 1}", "rel": "void",
                                       "solid": (lambda lp=lp: self._vprofile_solid(lp, half, 2.0 * half))} for i, lp in enumerate(ops)}
            for i, at in enumerate(spec.get("openings_at", ())):   # 곡선 벽(W2 세 번째 PR): 개구부 가운데의 접선 틀에서 휜 두께를 다 뚫는다
                wanted[f"opening:{i}"]["solid"] = (lambda lp=ops[i], at=at: self._vprofile_solid_at(lp, at))
            for fid, lp in xops:
                wanted[f"xopening:{fid}"] = {"cls": "IfcOpeningElement", "name": f"{spec['name']}-xopening:{fid}", "rel": "void",
                                             "solid": (lambda lp=lp: self._vprofile_solid(lp, half, 2.0 * half))}
            for oid, oname, lp, at in spec.get("voids", ()):   # 독립 벽 개구(W2 세 번째 PR, ARC-34): 이름표 void:<개구 id>, 곡선 벽은 접선 틀
                wanted[f"void:{oid}"] = {"cls": "IfcOpeningElement", "name": f"{oname}-void:{oid}", "rel": "void",
                                         "solid": (lambda lp=lp, at=at: self._vprofile_solid(lp, half, 2.0 * half) if at is None else self._vprofile_solid_at(lp, at))}
            for oid, ps in spec.get("void_psets", ()):   # 독립 개구의 속성(W2 아홉 번째 PR)
                wanted[f"void:{oid}"]["psets"] = ps
            for key, cls, sname, pre, _mat, bodies in sweeps:   # 이름표 sweep:<...>·reveal:<...>, 몸체 = 조각마다 닫힌 다면체(IfcFacetedBrep)
                wanted[key] = {"cls": cls, "name": f"{sname}-{key}", "rel": "cover" if cls == "IfcCovering" else "void", "attrs": {"PredefinedType": pre},
                               "reptype": "Brep", "solid": (lambda bodies=bodies: [self._brep(vs, fs) for vs, fs in bodies])}
            self._sync_parts(eid, wanted)
            self._sync_sweep_mats(eid, {k: m for k, _c, _n, _p, m, _b in sweeps if m is not None})

    def _sync_sweep_mats(self, eid: str, want: dict) -> None:
        """벽 스윕 부속(IfcCovering)의 재료를 want({이름표: 재료 이름})에 맞춘다: 부속마다 IfcRelAssociatesMaterial 하나(GlobalId = part_guid(벽, "material:<이름표>")).
        벽 재료를 따르지 않는다(_mirror_material 이 sweep: 부속을 건너뛴다). 쓰는 이 없어진 재료는 지운다(취소 후 해시 복원). 재료가 없는 스윕이면 아무것도 만들지 않는다."""
        old = self._sweep_mats.get(eid, {})
        if not old and not want:
            return
        f = self.f
        have = self.parts.get(eid) or {}
        old_mats = []
        for lb in sorted(set(old) | set(want)):
            gid = part_guid(eid, f"material:{lb}")
            try:
                rel = f.by_guid(gid)
            except RuntimeError:
                rel = None
            if rel is not None and not rel.is_a("IfcRelAssociatesMaterial"):
                rel = None
            part = have.get(lb)
            name = want.get(lb) if part is not None else None
            if name is None:
                if rel is not None:
                    old_mats.append(rel.RelatingMaterial)
                    f.remove(rel)
                continue
            m = self._named_material(name)
            if rel is None:
                f.createIfcRelAssociatesMaterial(gid, None, None, None, [part], m)
            else:
                if rel.RelatingMaterial != m:
                    old_mats.append(rel.RelatingMaterial)
                    rel.RelatingMaterial = m
                if list(rel.RelatedObjects) != [part]:
                    rel.RelatedObjects = [part]
        if want:
            self._sweep_mats[eid] = {k: v for k, v in want.items() if k in have}
        else:
            self._sweep_mats.pop(eid, None)
        # 스윕 덮개를 지우면(wall.sweep.delete·벽 삭제) 덮개와 함께 재료 지정 관계도 이미 사라져 위 반복이 그 재료를 못 본다: 장부에 있던 재료 이름으로 찾아 치운다
        # (쓰는 곳이 남아 있으면 _gc_material 이 둔다). 안 치우면 라이브에만 아무도 안 쓰는 IfcMaterial 이 남아 의미 해시가 새로 연 엔진과 달라진다
        kept = set(self._sweep_mats.get(eid, {}).values())
        for nm in sorted(set(old.values()) - kept):
            m = self._mats.get(nm)
            if m is not None:
                old_mats.append(m)
        for om in old_mats:
            if om is not None:
                try:
                    self._gc_material(om)
                except RuntimeError:
                    pass   # 이미 지웠다

    # ------------------------------------------------------------ 곡선 벽(W2 ARC-04)
    @staticmethod
    def _arc_pt(arc, u, v):
        """배치 틀 안의 호 지역 (u, v) -> (x, y)(arcgeom.point 와 같은 식)."""
        cx, cy, r, a0, sg, _ = arc
        sn, cs = AG.sincos(a0 + sg * u / r)
        rr = r - sg * v
        return (round(cx + rr * cs, 6) + 0.0, round(cy + rr * sn, 6) + 0.0)

    def _arc_curve(self, arc, u0, u1, v):
        """반지름 r - sg·v 의 원을 u0 -> u1 로 자른 IfcTrimmedCurve(끝은 직교 좌표 점, 진행 방향은 SenseAgreement)."""
        f = self.f
        cx, cy, r, a0, sg, _ = arc
        circ = f.createIfcCircle(f.createIfcAxis2Placement2D(f.createIfcCartesianPoint([float(cx), float(cy)]), None), float(r - sg * v))
        p0, p1 = self._arc_pt(arc, u0, v), self._arc_pt(arc, u1, v)
        return f.createIfcTrimmedCurve(circ, [f.createIfcCartesianPoint(list(p0))], [f.createIfcCartesianPoint(list(p1))], sg > 0, "CARTESIAN")

    def _arc_solid(self, spec):
        """곡선 벽 몸체: 오른쪽 면 호(v = -h, u0 -> u1), 끝 선, 왼쪽 면 호(v = +h, u1 -> u0), 시작 선의 닫힌 IfcCompositeCurve 를 바닥에서 높이만큼 돌출."""
        f = self.f
        arc, h = spec["arc"], spec["thickness"] / 2.0
        u0, u1 = spec["footprint"][0][0], spec["footprint"][1][0]
        right = self._arc_curve(arc, u0, u1, -h)
        left = self._arc_curve(arc, u1, u0, h)
        left.SenseAgreement = not left.SenseAgreement   # 왼쪽 면은 거꾸로(u1 -> u0) 돈다
        def seg(c):
            return f.createIfcCompositeCurveSegment("CONTINUOUS", True, c)
        def line(a, b):
            return f.createIfcPolyline([f.createIfcCartesianPoint(list(a)), f.createIfcCartesianPoint(list(b))])
        cc = f.createIfcCompositeCurve([seg(right), seg(line(self._arc_pt(arc, u1, -h), self._arc_pt(arc, u1, h))),
                                        seg(left), seg(line(self._arc_pt(arc, u0, h), self._arc_pt(arc, u0, -h)))], False)
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, cc)
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, 0.0, float(spec.get("base", 0.0))]), None, None)
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(spec["height"]))

    def _arc_top_breps(self, spec):
        """상단 윤곽 곡선 벽 몸체: 윤곽 점(조각 경계 점을 넣은 것) 사이 구간마다 바닥 ~ 윗변의 닫힌 다면체 하나(바깥을 향하게 면 방향을 맞춘다).
        윗면은 기울어진 두 반지름 선 사이라 평면이 아니어서 삼각형 둘로 나눈다. 단(같은 u 두 점)은 이웃 다면체의 높이 차로 생긴다."""
        f = self.f
        arc, h = spec["arc"], spec["thickness"] / 2.0
        zb = float(spec.get("base", 0.0))
        loop = spec["top"]                      # [(start, zb), (end, zb)] + 윗변(끝 -> 시작)
        top = list(loop[2:])[::-1]
        dense = [top[0]]
        for (u0, z0), (u1, z1) in zip(top, top[1:]):
            if u1 - u0 > 1e-6:
                for u in AG.breaks(arc, u0, u1)[1:-1]:
                    dense.append((u, z0 + (z1 - z0) * (u - u0) / (u1 - u0)))
            dense.append((u1, z1))
        out = []
        for (ua, za), (ub, zc) in zip(dense, dense[1:]):
            if ub - ua <= 1e-6:
                continue
            ra, rb, lb, la = self._arc_pt(arc, ua, -h), self._arc_pt(arc, ub, -h), self._arc_pt(arc, ub, h), self._arc_pt(arc, ua, h)
            vs = [(*ra, zb), (*rb, zb), (*lb, zb), (*la, zb), (*ra, za), (*rb, zc), (*lb, zc), (*la, za)]
            vs = [tuple(round(float(c), 6) + 0.0 for c in v) for v in vs]
            faces = [(0, 3, 2, 1), (4, 5, 6), (4, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
            cx, cy, cz = (sum(v[k] for v in vs) / 8.0 for k in range(3))
            fixed = []
            for fc in faces:   # Newell 법선이 몸체 중심에서 면 중심으로 가는 방향과 같게(바깥을 향하게)
                nx = ny = nz = 0.0
                for i in range(len(fc)):
                    p, q = vs[fc[i]], vs[fc[(i + 1) % len(fc)]]
                    nx += (p[1] - q[1]) * (p[2] + q[2])
                    ny += (p[2] - q[2]) * (p[0] + q[0])
                    nz += (p[0] - q[0]) * (p[1] + q[1])
                fx, fy, fz = (sum(vs[i][k] for i in fc) / len(fc) for k in range(3))
                fixed.append(fc if nx * (fx - cx) + ny * (fy - cy) + nz * (fz - cz) >= 0.0 else tuple(reversed(fc)))
            out.append(self._brep(vs, [[list(fc)] for fc in fixed]))
        return out

    def _axis_ctx(self):
        """'Axis' 하위 문맥(Model/Axis/GRAPH_VIEW). 곡선 벽이 처음 필요할 때 만든다(곡선 벽이 없는 모델의 IFC 는 그대로다)."""
        if self._axis is None:
            for c in self.f.by_type("IfcGeometricRepresentationSubContext"):
                if c.ContextIdentifier == "Axis" and c.ContextType == "Model" and c.TargetView == "GRAPH_VIEW":
                    self._axis = c
                    self._axis_own = False   # 가져온 파일의 문맥: 이 쪽이 만든 것이 아니라 쓰는 표현이 없어져도 지우지 않는다
                    break
            else:
                self._axis = api_context.add_context(self.f, context_type="Model", context_identifier="Axis", target_view="GRAPH_VIEW",
                                                     parent=self.body.ParentContext)
                self._axis_own = True
        return self._axis

    def _gc_axis_ctx(self) -> None:
        """투영이 만든 'Axis' 하위 문맥은 쓰는 표현(곡선 벽의 축)이 모두 없어지면 지운다(plan_context 와 같다): 곡선 벽을 지운 모델은 처음부터 곡선 벽이 없던
        모델과 같은 IFC 여야 한다(새로 연 엔진에는 그 문맥이 없다). 가져온 파일에 이미 있던 문맥은 건드리지 않는다."""
        ctx = self._axis
        if ctx is not None and self._axis_own and not self.f.get_total_inverses(ctx):
            self.f.remove(ctx)
            self._axis, self._axis_own = None, False

    def _set_axis(self, product, curve):
        """벽의 축 표현(Axis, Curve2D)을 바꾼다. 몸체 표현은 늘 첫 번째다(_set_body)."""
        f = self.f
        shape = product.Representation
        reps = list(shape.Representations)
        old = [r for r in reps[1:] if r.RepresentationIdentifier == "Axis"]
        rep = f.createIfcShapeRepresentation(self._axis_ctx(), "Axis", "Curve2D", [curve])
        shape.Representations = [reps[0]] + [r for r in reps[1:] if r not in old] + [rep]
        for r in old:   # 표현을 먼저 지운 뒤 항목을 치운다(항목을 가리키는 표현이 남아 있으면 remove_deep2 는 아무것도 지우지 않아 축 곡선이 고아로 남는다)
            items = list(r.Items)
            f.remove(r)
            for it in items:
                ue.remove_deep2(f, it)

    def _cut_body(self, e, cuts, rng):
        """벽 몸체(이미 투영된 돌출 하나)에서 상자들을 뺀다(23단계). 벽 면과 같은 평면에 놓인 상자 면은 FACE_PAD 만큼 벽 밖으로 내밀어
        같은 평면 빼기의 수치 잡음(얇은 막)을 피한다(결과 형상은 같다). 상자가 모두 범위 밖이면 몸체는 돌출 그대로(SweptSolid)."""
        f = self.f
        rep = e.Representation.Representations[0]
        body = rep.Items[0]
        u0, u1, half, zb, zt = rng
        pad = WC.FACE_PAD
        for b in cuts:
            a0 = b[0] - pad if b[0] <= u0 + WC.CUT_MIN else b[0]
            a1 = b[1] + pad if b[1] >= u1 - WC.CUT_MIN else b[1]
            v0 = b[2] - pad if b[2] <= -half + WC.CUT_MIN else b[2]
            v1 = b[3] + pad if b[3] >= half - WC.CUT_MIN else b[3]
            z0 = b[4] - pad if b[4] <= zb + WC.CUT_MIN else b[4]
            z1 = b[5] + pad if b[5] >= zt - WC.CUT_MIN else b[5]
            box = self._solid(((a0, v0), (a1, v0), (a1, v1), (a0, v1)), z1 - z0, z0)
            body = f.createIfcBooleanResult("DIFFERENCE", body, box)
        if body is not rep.Items[0]:
            for st in list(rep.Items[0].StyledByItem or ()):   # 스타일(색)은 최종 항목으로 옮긴다
                st.Item = body
            rep.Items = [body]
            rep.RepresentationType = "CSG"
        elif rep.RepresentationType != "SweptSolid":
            rep.RepresentationType = "SweptSolid"

    def _vprofile_solid(self, loop, y0, depth):
        """지역 (u, z) 수직 윤곽을 지역 y = y0 에서 -y 방향으로 depth 만큼 돌출한 솔리드(축 (0,-1,0), 기준 방향 (1,0,0): 윤곽의 y 가 위쪽 z 가 된다)."""
        f = self.f
        pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(u), float(z)]) for u, z in list(loop) + [loop[0]]])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, float(y0), 0.0]), f.createIfcDirection([0.0, -1.0, 0.0]), f.createIfcDirection([1.0, 0.0, 0.0]))
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(depth))

    def _vprofile_solid_at(self, loop, at):
        """곡선 벽의 모양 개구부: (u, z) 윤곽을 가운데 u 기준으로 옮겨, 축 위 점 (x, y)·접선 (tx, ty) 틀에서 왼쪽 면 밖(반 깊이 hd)부터
        오른쪽으로 2·hd 돌출한다(_vprofile_solid 의 접선 틀 판, at = queries.host_at)."""
        f = self.f
        x, y, tx, ty, hd = at
        uc = (min(u for u, _ in loop) + max(u for u, _ in loop)) / 2.0
        pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(u - uc), float(z)]) for u, z in list(loop) + [loop[0]]])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
        org = [round(float(x - ty * hd), 6) + 0.0, round(float(y + tx * hd), 6) + 0.0, 0.0]
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint(org), f.createIfcDirection([float(ty), float(-tx), 0.0]),
                                          f.createIfcDirection([float(tx), float(ty), 0.0]))
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(2.0 * hd))

    def _brep(self, verts, faces):
        """다면체(solids.solid_mesh 의 값) -> IfcFacetedBrep. 꼭짓점 점 엔티티는 면끼리 공유한다."""
        f = self.f
        pts = [f.createIfcCartesianPoint([float(x), float(y), float(z)]) for x, y, z in verts]
        out = []
        for face in faces:
            bounds = [f.createIfcFaceOuterBound(f.createIfcPolyLoop([pts[i] for i in face[0]]), True)]
            bounds += [f.createIfcFaceBound(f.createIfcPolyLoop([pts[i] for i in lp]), True) for lp in face[1:]]
            out.append(f.createIfcFace(bounds))
        return f.createIfcFacetedBrep(f.createIfcClosedShell(out))

    def _project_solid(self, eid, spec):
        """일반 솔리드(18단계): 레벨 좌표계 원점에 IfcFacetedBrep 하나. 범주가 정한 PredefinedType·ObjectType 을 적는다."""
        e = self.ents[eid]
        e.Name = spec["name"]
        if hasattr(e, "PredefinedType") and e.PredefinedType != spec["predefined"]:
            if e.PredefinedType == "USERDEFINED" and not spec["object_type"]:   # 범주를 바꿔 사용자 정의 종류를 뗐다(25단계): 이름표도 뗀다
                e.ObjectType = None
            e.PredefinedType = spec["predefined"]   # 같은 클래스 안에서 범주를 바꾸면(예: 위생기구 종류) 종류도 따라간다. 처음 만들 때 None 이면 그대로
        if spec["object_type"]:
            e.ObjectType = spec["object_type"]
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if "csg" in spec:   # 불리언(W2 여섯 번째 PR): 피연산자 IfcFacetedBrep 들의 IfcBooleanResult 사슬, 표현 종류 CSG
            self._set_body(e, self._csg_item(spec["csg"]))
            e.Representation.Representations[0].RepresentationType = "CSG"
        else:
            self._set_body(e, self._brep(spec["verts"], spec["faces"]))
            e.Representation.Representations[0].RepresentationType = "Brep"
        if spec.get("voids") or eid in self.parts:   # 천장판 개구(W2 열네 번째 PR): 판을 수직으로 관통하는 IfcOpeningElement(이름표 void:<개구 id>). 없으면 이전과 같다
            zs = [v[2] for v in spec["verts"]]
            z0, depth = min(zs) - VOID_MARGIN, max(zs) - min(zs) + 2.0 * VOID_MARGIN
            vps = dict(spec.get("void_psets", ()))
            wanted = {}
            for oid, oname, lp in spec.get("voids", ()):
                wanted[f"void:{oid}"] = {"cls": "IfcOpeningElement", "name": f"{oname}-void:{oid}", "rel": "void", "solid": (lambda lp=lp: self._solid(lp, depth, z0=z0))}
                if oid in vps:
                    wanted[f"void:{oid}"]["psets"] = vps[oid]
            self._sync_parts(eid, wanted)

    def _project_beam(self, eid, spec):
        """구조 보(W2 열다섯 번째 PR, STR-02): 배치 = 레벨 좌표계 안의 기준선 시작점(x 축 = 보 방향), 몸체 = 단면 프로필
        (사각 IfcRectangleProfileDef·H형 IfcIShapeProfileDef, 이름 = 단면 표기)을 보 방향으로 돌출한 IfcExtrudedAreaSolid(SweptSolid).
        돌출 틀: 축(Z) = 배치 x(보 방향), 참조(X) = 배치 y(보 왼쪽), 그래서 프로필 (a, b) = (왼쪽, 위)다. 프로필 배치가 기준선에서 본 단면 가운데와 회전(roll)을 담는다."""
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        pre = "BRACE" if spec.get("brace") else "BEAM"   # 가새(W2 스물네 번째 PR)는 IfcMember(BRACE). IFC2X3 의 IfcMember 에는 PredefinedType 이 없다
        if hasattr(e, "PredefinedType") and e.PredefinedType != pre:
            e.PredefinedType = pre
        if "part_of" in spec:   # 보 시스템 자식(W2 스물네 번째 PR): 층이 아니라 보 시스템(전체)에 집합된다. 층에는 전체만 담긴다
            self._uncontain(eid)
        else:
            self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, spec["origin"], (spec["xdir"][0], spec["xdir"][1], 0.0))
        sc = dict(spec["section"])
        arc = spec.get("arc")
        if arc:   # 곡선 보(W2 열아홉 번째 PR): 단면 프로필을 원호 기준선을 따라 스윕(IfcSurfaceCurveSweptAreaSolid, 아래)
            ca, cb_ = float(spec["center"][0]), float(spec["center"][1])
            # 스윕 틀: 프로필 (x, y) = (위, 오른쪽)(기준 곡면 법선 = 위, y = 접선 x 위). 코어 단면 (a, b) = (왼쪽, 위) 는 (x, y) = (b, -a)
            ppos = f.createIfcAxis2Placement2D(f.createIfcCartesianPoint([cb_, -ca]), f.createIfcDirection([float(spec["roll"][1]), -float(spec["roll"][0])]))
            prof = self._beam_profile(sc, spec["profile_name"], ppos)
            r, sg, phi, end = arc
            P3 = lambda *v: f.createIfcCartesianPoint([float(x) for x in v])
            # 원 = 중심(배치 안 (0, sg r)) 둘레, 축 = sg(시계 호는 아래 -z 로 뒤집어 매개변수 증가 방향 = 진행 방향), x 방향 = 중심에서 시작점. 끝은 직교 좌표 점 + 매개변수(라디안)
            circ = f.createIfcCircle(f.createIfcAxis2Placement3D(P3(0.0, sg * r, 0.0), f.createIfcDirection([0.0, 0.0, float(sg)]), f.createIfcDirection([0.0, -float(sg), 0.0])), float(r))
            tc = f.createIfcTrimmedCurve(circ, [P3(0.0, 0.0, 0.0), f.createIfcParameterValue(0.0)], [P3(end[0], end[1], 0.0), f.createIfcParameterValue(float(phi))], True, "CARTESIAN")
            plane = f.createIfcPlane(f.createIfcAxis2Placement3D(P3(0.0, 0.0, 0.0), None, None))
            self._set_body(e, f.createIfcSurfaceCurveSweptAreaSolid(prof, f.createIfcAxis2Placement3D(P3(0.0, 0.0, 0.0), None, None), tc, 0.0, float(phi), plane))
            e.Representation.Representations[0].RepresentationType = "AdvancedSweptSolid"
        else:
            ppos = f.createIfcAxis2Placement2D(f.createIfcCartesianPoint([float(spec["center"][0]), float(spec["center"][1])]),
                                               f.createIfcDirection([float(spec["roll"][0]), float(spec["roll"][1])]))
            prof = self._beam_profile(sc, spec["profile_name"], ppos)   # 단면 모양별 매개변수 프로필(ㄷ·ㄱ·강관: W2 열여덟 번째 PR)
            # 경사 보(W2 열여덟 번째 PR): 배치는 수평 그대로 두고 돌출 틀의 축(Z)을 배치 xz 면 안에서 (cos, 0, sin) 으로 기울인다. 참조(X) = 배치 y(왼쪽)라
            # 프로필 y 는 축에 수직인 위쪽이다(단면이 축에 수직). 수평 보는 이전과 같은 (1, 0, 0)
            sl = spec.get("slope")
            ax3 = [float(sl[0]), 0.0, float(sl[1])] if sl else [1.0, 0.0, 0.0]
            clips = spec.get("clips")
            if clips:   # 끝면이 축에 수직이 아니다(연직 끝면·경사 자르기, W2 열아홉 번째 PR): 돌출을 끝마다 더 길게 하고 연직 반공간 둘로 잘라낸다(IfcBooleanClippingResult)
                lo, hi = spec["ext"]
                org = [float(lo) * ax3[0], 0.0, float(lo) * ax3[2]]
                pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint(org), f.createIfcDirection(ax3), f.createIfcDirection([0.0, 1.0, 0.0]))
                item = f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(hi - lo))
                for (pt, nrm) in clips:
                    pl = f.createIfcPlane(f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(v) for v in pt]), f.createIfcDirection([float(nrm[0]), float(nrm[1]), 0.0]),
                                                                      f.createIfcDirection([0.0, 0.0, 1.0])))
                    item = f.createIfcBooleanClippingResult("DIFFERENCE", item, f.createIfcHalfSpaceSolid(pl, True))
                self._set_body(e, item)
                e.Representation.Representations[0].RepresentationType = "Clipping"
            else:
                pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, 0.0, 0.0]), f.createIfcDirection(ax3), f.createIfcDirection([0.0, 1.0, 0.0]))
                self._set_body(e, f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(spec["length"])))
                e.Representation.Representations[0].RepresentationType = "SweptSolid"
        if "material" in spec:   # 구조 재료(W2 열여덟 번째 PR): IfcMaterialProfileSetUsage -> IfcMaterialProfileSet(재료 + 단면 프로필)
            self._assign_profiles(eid, spec["material"], spec["profile_name"], sc, spec["cardinal"])
        else:
            cur = ue.get_material(e, should_inherit=False)
            if our_usage(cur) and cur.is_a("IfcMaterialProfileSetUsage"):   # 구조 재료를 잃었다(유형에서 뗌·유형 재료 지움)
                ps = cur.ForProfileSet
                api_material.unassign_material(f, products=[e])
                self._drop_profile_set(ps)

    def _project_foundation(self, eid, spec):
        """구조 기초(W2 스물아홉 번째 PR, STR-05): IfcFooting(PredefinedType PAD_FOOTING·STRIP_FOOTING). 배치 = 레벨 좌표계 원점·무회전, 몸체 = 평면 다각형 돌출(SweptSolid)이고
        윗면은 호스트(기둥·벽) 밑이다. 근거(스키마로 확인): IfcFootingTypeEnum 에 PAD_FOOTING·STRIP_FOOTING 이 IFC4·IFC2X3 모두 있다. 호스트를 읽을 수 없으면 몸체를 두지 않는다."""
        e = self.ents[eid]
        e.Name = spec["name"]
        if hasattr(e, "PredefinedType") and e.PredefinedType != spec["predefined"]:
            e.PredefinedType = spec["predefined"]
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if spec.get("empty"):   # 호스트를 읽을 수 없다: 낡은 몸체가 남지 않게 표현을 뗀다
            if e.Representation is not None:
                old, e.Representation = e.Representation, None
                ue.remove_deep2(self.f, old)
            return
        self._set_body(e, self._solid(spec["polygon"], spec["thickness"], z0=spec["z0"]))

    def _csg_item(self, node):
        """(꼭짓점, 면, ((연산, 하위), ...)) -> IfcFacetedBrep 또는 IfcBooleanResult(DIFFERENCE·UNION·INTERSECTION) 사슬."""
        verts, faces, subs = node
        item = self._brep(verts, faces)
        for op, sub in subs:
            item = self.f.createIfcBooleanResult(op.upper(), item, self._csg_item(sub))
        return item

    def _project_slab(self, eid, spec):
        """슬래브: 레벨 좌표계 원점에 경계 프로필을 압출한다. 윗면 = 레벨 + top_offset 이므로 솔리드는 (top_offset - 두께)에서 두께만큼 +Z 로 올린다."""
        e = self.ents[eid]
        e.Name = spec["name"]
        e.PredefinedType = {"roof": "ROOF", "foundation": "BASESLAB", "pad": "USERDEFINED"}.get(spec.get("use"), "FLOOR")   # 기초 슬래브(W2 스물아홉 번째 PR)는 BASESLAB(IFC4·IFC2X3 모두 열거값이 있다)
        if spec.get("use") == "pad":   # 건물 패드(W2 서른다섯 번째 PR, ARC-42): IfcSlabTypeEnum 에 패드 값이 없어 USERDEFINED + ObjectType(IFC4·IFC2X3 의 WHERE 규칙이 ObjectType 을 요구한다)
            e.ObjectType = "BUILDING_PAD"
        elif getattr(e, "ObjectType", None) == "BUILDING_PAD":   # 패드였다가 바뀐 슬래브: 낡은 분류를 뗀다
            e.ObjectType = None
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        plane = spec.get("plane")   # 경사 바닥(W2 서른네 번째 PR): 윗면 평면(레벨 기준). 몸체는 윗면 평면을 프로필로 수직 아래로 두께만큼 압출한 비스듬한 압출이다(IfcSlab 그대로, 스키마 변화 없음)
        if plane is not None:
            a, b, c = plane
            self._set_body(e, self._sloped_solid([(float(q[0]), float(q[1]), a * q[0] + b * q[1] + c) for q in spec["boundary"]], spec["thickness"]))
            tops = [a * q[0] + b * q[1] + c for q in spec["boundary"]]
            ztop_lo, ztop_hi = min(tops), max(tops)
        else:
            self._set_body(e, self._solid(spec["boundary"], spec["thickness"], z0=spec["top_offset"] - spec["thickness"]))
        layers = spec.get("layers")   # 슬래브 층 구성은 윗면에서 아래로 준다. IFC 는 기준(레벨 원점)에서 +Z 방향 순서라 뒤집고, 첫 층은 솔리드 밑면에서 시작한다
        if layers:
            self._assign_layers(e, tuple(reversed(layers)), "AXIS3", "POSITIVE", spec["top_offset"] - spec["thickness"], pairs_label(layers))
        else:
            self._clear_layers(e)
        # 구멍(계단실·샤프트): 슬래브를 뚫는 IfcOpeningElement. 솔리드는 슬래브 두께보다 위아래로 10mm 더 길게 한다(경계면과 겹치지 않게)
        z0 = spec["top_offset"] - spec["thickness"] - 10.0
        depth = spec["thickness"] + 20.0
        if plane is not None:   # 경사 바닥: 수직 기둥이 윗면 최고·아랫면 최저를 모두 덮는다
            z0 = ztop_lo - spec["thickness"] - 10.0
            depth = (ztop_hi - ztop_lo) + spec["thickness"] + 20.0
        wanted = {f"opening:{i}": {"cls": "IfcOpeningElement", "name": f"{spec['name']}-opening{i + 1}", "rel": "void",
                                   "solid": (lambda o=o: self._solid(o, depth, z0=z0))} for i, o in enumerate(spec.get("openings", ()))}
        for oid, oname, o in spec.get("voids", ()):   # 독립 수직·샤프트 개구(W2 세 번째 PR, ARC-34): 이름표 void:<개구 id>
            wanted[f"void:{oid}"] = {"cls": "IfcOpeningElement", "name": f"{oname}-void:{oid}", "rel": "void",
                                     "solid": (lambda o=o: self._solid(o, depth, z0=z0))}
        for oid, ps in spec.get("void_psets", ()):   # 독립 개구의 속성(W2 아홉 번째 PR)
            wanted[f"void:{oid}"]["psets"] = ps
        if "parapet" in spec:   # 지붕 슬래브 둘레의 파라펫: 슬래브에 집합한 IfcWall(PARAPET). 바깥 경계와 안쪽 고리 사이를 윗면 위로 높이만큼 압출한다
            ph, pt = spec["parapet"]
            ring = parapet_ring([list(q) for q in spec["boundary"]], pt)
            wanted["parapet"] = {"cls": "IfcWall", "name": f"{spec['name']}-parapet", "rel": "aggregate", "attrs": {"PredefinedType": "PARAPET"},
                                 "solid": (lambda: self._ring_solid(spec["boundary"], ring, ph, spec["top_offset"]))}
        if wanted or eid in self.parts:
            self._sync_parts(eid, wanted)

    # ------------------------------------------------------------ 투영 소유 부속 (꺾인 계단의 단 묶음·층참, 슬래브 구멍)
    @staticmethod
    def _part_labels(kind: str) -> list[str]:
        if kind == "slab":
            return [f"opening:{i}" for i in range(SLAB_OPENINGS_MAX)] + ["parapet"]
        if kind == "wall":   # 모양 개구부(18단계)
            return [f"opening:{i}" for i in range(OPENINGS_MAX)]
        if kind == "solid":   # 천장판 개구(W2 열네 번째 PR)만 있다(이름으로 찾는다)
            return []
        if kind == "railing":   # 유형 난간의 부재(W2 열세 번째 PR)
            return list(RAIL_PART_LABELS)
        if kind == "roof":
            return [f"face:{i}" for i in range(ROOF_FACES_MAX)]
        # spiral·sketch: 방사·스케치 계단(W2 열일곱 번째 PR). 스케치 계단 층참(W2 스물세 번째 PR)은 단 묶음 sketch:1.. 과 층참 slanding:0.. 으로 나뉜다
        return ["flight:0", "flight:1", "landing", "winder", "spiral", "sketch"] + [f"sketch:{i}" for i in range(1, STAIR_LANDINGS_MAX + 1)] + [f"slanding:{i}" for i in range(STAIR_LANDINGS_MAX)]

    def _adopt_parts(self, eid: str, kind: str, e) -> None:
        """가져온 파일에서 요소에 이미 달린 부속(GlobalId 가 part_guid 와 같고 요소와 관계가 이어진 것)을 이어받는다."""
        have = self.parts.setdefault(eid, {})
        for label in self._part_labels(kind):
            p = self._by_gid.get(part_guid(eid, label))
            if p is None:
                continue
            linked = (any(r.RelatingBuildingElement == e for r in (getattr(p, "VoidsElements", None) or ())) if label.startswith("opening:")
                      else any(r.RelatingObject == e for r in (getattr(p, "Decomposes", None) or ())))
            if linked:
                have[label] = p
        if kind == "wall":   # 다른 벽의 창이 함께 자르는 개구부(25단계): 이름표의 인스턴스 id 를 이름에서 읽고 GlobalId(part_guid)로 확인한다
            for r in getattr(e, "HasOpenings", None) or ():
                p = r.RelatedOpeningElement
                name = p.Name if isinstance(getattr(p, "Name", None), str) else ""
                cut = name.rfind("-xopening:")
                if cut < 0:
                    continue
                label = "xopening:" + name[cut + len("-xopening:"):]
                if label not in have and p.GlobalId == part_guid(eid, label):
                    have[label] = p
        if kind == "wall":   # 벽 스윕·리빌(W2 서른한 번째 PR): 이름 끝의 sweep:<...>(IfcRelCoversBldgElements)·reveal:<...>(IfcRelVoidsElement)를 읽고 GlobalId(part_guid)로 확인한다
            for r in getattr(e, "HasCoverings", None) or ():
                for p in r.RelatedCoverings:
                    name = p.Name if isinstance(p.Name, str) else ""
                    cut = name.rfind("-sweep:")
                    if cut < 0:
                        continue
                    label = name[cut + 1:]
                    if label not in have and p.GlobalId == part_guid(eid, label):
                        have[label] = p
            for r in getattr(e, "HasOpenings", None) or ():
                p = r.RelatedOpeningElement
                name = p.Name if isinstance(getattr(p, "Name", None), str) else ""
                cut = name.rfind("-reveal:")
                if cut < 0:
                    continue
                label = name[cut + 1:]
                if label not in have and p.GlobalId == part_guid(eid, label):
                    have[label] = p
        if kind == "roof":   # 처마 부속(W2 여덟 번째 PR): 이름 끝의 eave:<...> 를 읽고 GlobalId(part_guid)로 확인한다
            for r in getattr(e, "IsDecomposedBy", None) or ():
                for p in r.RelatedObjects:
                    name = p.Name if isinstance(p.Name, str) else ""
                    cut = name.rfind("-eave:")
                    if cut < 0:
                        continue
                    label = name[cut + 1:]
                    if label not in have and p.GlobalId == part_guid(eid, label):
                        have[label] = p
        if kind == "roof":   # 평지붕 파라펫·배수구(W2 스물두 번째 PR): 이름 끝의 parapet:<...>·drain:<...> 를 읽고 GlobalId(part_guid)로 확인한다
            for r in getattr(e, "IsDecomposedBy", None) or ():
                for p in r.RelatedObjects:
                    name = p.Name if isinstance(p.Name, str) else ""
                    cut = max(name.rfind("-parapet:"), name.rfind("-drain:"))
                    if cut < 0:
                        continue
                    label = name[cut + 1:]
                    if label not in have and p.GlobalId == part_guid(eid, label):
                        have[label] = p
        if kind == "roof":   # 지붕 개구(W2 열네 번째 PR): 면 IfcSlab 을 뚫는 개구의 이름 끝 void:<개구 id>:<면 번호> 를 읽고 GlobalId 로 확인한다
            for flb in sorted(lb for lb in have if lb.startswith("face:")):
                for r in getattr(have[flb], "HasOpenings", None) or ():
                    p = r.RelatedOpeningElement
                    name = p.Name if isinstance(getattr(p, "Name", None), str) else ""
                    cut = name.rfind("-void:")
                    if cut < 0:
                        continue
                    label = "void:" + name[cut + len("-void:"):]
                    if label not in have and p.GlobalId == part_guid(eid, label):
                        have[label] = p
        if kind in ("wall", "slab", "solid"):   # 독립 개구 객체(W2 세 번째 PR, ARC-34; 천장판 W2 열네 번째 PR): 이름 끝의 void:<개구 id> 를 읽고 GlobalId(part_guid)로 확인한다
            for r in getattr(e, "HasOpenings", None) or ():
                p = r.RelatedOpeningElement
                name = p.Name if isinstance(getattr(p, "Name", None), str) else ""
                cut = name.rfind("-void:")
                if cut < 0:
                    continue
                label = "void:" + name[cut + len("-void:"):]
                if label not in have and p.GlobalId == part_guid(eid, label):
                    have[label] = p
        if not have:
            self.parts.pop(eid, None)

    def _drop_part(self, eid: str, label: str) -> None:
        part = self.parts[eid].pop(label)
        if part.is_a("IfcOpeningElement"):
            api_feature.remove_feature(self.f, feature=part)
        else:
            if part.is_a("IfcCovering"):   # 벽 스윕(W2 서른한 번째 PR): 호스트에 잇는 관계에서 먼저 뺀다(빈 관계가 남지 않게). 다른 도구가 같은 관계에 더한 마감재가 있으면 관계는 그것만 이어 둔다
                # 같은 관계가 역참조에 두 번 나올 수 있다(결함 파일의 중복 참조): 번호로 한 번만 본다
                for r in list({r.id(): r for r in (getattr(part, "CoversElements", None) or ())}.values()):
                    rest = [c for c in (r.RelatedCoverings or ()) if c != part]
                    if rest:
                        r.RelatedCoverings = rest
                    else:
                        self.f.remove(r)
            self._remove_product(part)

    def _sync_parts(self, eid: str, wanted: dict) -> None:
        """요소의 부속을 wanted({이름표: {"cls","name","rel"("void"|"aggregate"),"attrs","solid"}})에 맞춘다. 이름표 순서로 만들어 결정적이다.
        없는 것은 만들고(GlobalId = part_guid), 있는 것은 제자리에서 고치고, 더는 없는 것은 지운다."""
        f = self.f
        host = self.ents[eid]
        have = self.parts.setdefault(eid, {})
        on_part = any("on" in w for w in wanted.values()) or any(lb.count(":") > 1 and lb.startswith("void:") for lb in have)
        # 다른 부속을 뚫는 개구(지붕 면 개구, W2 열네 번째 PR)는 그 부속보다 먼저 지운다. 그런 개구가 없으면 순서는 이전과 같다(이름표 순)
        for label in sorted(set(have) - set(wanted), key=(lambda lb: (not lb.startswith("void:"), lb)) if on_part else None):
            self._drop_part(eid, label)
        for label in sorted(wanted):
            w = wanted[label]
            part = have.get(label)
            if part is not None and not part.is_a(w["cls"]):
                self._drop_part(eid, label)
                part = None
            if part is not None and "on" in w and not any(r.RelatingBuildingElement == have.get(w["on"]) for r in (part.VoidsElements or ())):
                self._drop_part(eid, label)   # 뚫는 부속이 바뀌었다(지붕 면 부속을 다시 만든 경우): 개구를 새로 단다
                part = None
            if part is None:
                part = api_root.create_entity(f, ifc_class=w["cls"])
                part.GlobalId = part_guid(eid, label)
                have[label] = part
                if w["rel"] == "void":
                    api_feature.add_feature(f, feature=part, element=have[w["on"]] if "on" in w else host)
                elif w["rel"] == "cover":   # 벽 스윕(W2 서른한 번째 PR): 마감재(IfcCovering)를 호스트 벽에 IfcRelCoversBldgElements 로 잇는다(GlobalId = part_guid(벽, 이름표 + ":rel"))
                    rid = part_guid(eid, label + ":rel")
                    try:   # 같은 GlobalId 의 관계가 이미 있으면(다른 도구가 같은 관계에 마감재를 더해 두었다가 되살아난 것) 거기에 잇는다: GlobalId 가 겹치지 않게
                        rel = f.by_guid(rid)
                    except RuntimeError:
                        rel = None
                    if rel is not None and rel.is_a("IfcRelCoversBldgElements") and rel.RelatingBuildingElement == host:
                        rel.RelatedCoverings = list(rel.RelatedCoverings or ()) + [part]
                    else:
                        f.create_entity("IfcRelCoversBldgElements", GlobalId=rid, RelatingBuildingElement=host, RelatedCoverings=[part])
                else:
                    api_aggregate.assign_object(f, products=[part], relating_object=host)
            part.Name = w["name"]
            for k, v in w.get("attrs", {}).items():
                setattr(part, k, v)
            self._place(part, (have[w["on"]] if "on" in w else host).ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
            self._set_body(part, w["solid"]())
            if "reptype" in w and part.Representation.Representations[0].RepresentationType != w["reptype"]:   # 처마 부속(W2 여덟 번째 PR)은 Brep
                part.Representation.Representations[0].RepresentationType = w["reptype"]
            if "psets" in w or label.startswith("void:"):   # 독립 개구의 속성(W2 아홉 번째 PR): 개구 부속 IfcOpeningElement 의 속성셋
                self._part_psets(part, w.get("psets", ()))
        self._mirror_material(eid)
        if not have:
            self.parts.pop(eid, None)

    def _part_psets(self, part, want) -> None:
        """투영 소유 부속의 속성셋을 want(((속성셋, ((속성, 값), ...)), ...))에 맞춘다. 같으면 건드리지 않고, 다르면 지우고 정렬된 순서로 다시 만든다
        (부속 속성은 의도 행이 정본이고 이것은 투영이다)."""
        f = self.f
        have = {n: {k: plain(v) for k, v in props.items() if k != "id"} for n, props in ue.get_psets(part, psets_only=True, should_inherit=False).items()}
        want_d = {n: dict(props) for n, props in want}
        if have == want_d:
            return
        for n, props in ue.get_psets(part, psets_only=True, should_inherit=False).items():
            api_pset.remove_pset(f, product=part, pset=f.by_id(props["id"]))
        for n, props in want:
            ps = self._add_pset(part, n)
            api_pset.edit_pset(f, pset=ps, properties=dict(props))

    def _mirror_material(self, eid: str) -> None:
        """집합 부속(꺾인 계단의 단 묶음·참·돌음, 지붕 경사면, 슬래브 파라펫)이 요소의 단순 재료(IfcMaterial)를 따르게 한다(W2 실사용 결함 6).
        부속의 재료 지정은 무리마다 관계 하나(GlobalId = part_guid(요소, "material"), 부속 전부)로만 둔다: 어떤 순서로 만들고 고쳐도 IFC 가
        같은 모양이라 증분 == 전체 재생성·실행 취소 후 해시가 지켜진다. 요소에 재료가 없거나 층 구성이면 부속의 재료 지정을 뗀다.
        개구부(빼기 부속)는 재료를 갖지 않는다.
        지붕(W2 아홉 번째 PR, 실사용 결함 2): 층 구성 지붕은 부속이 그 층 집합(IfcMaterialLayerSet)을 따른다. 경사면 IfcSlab 은 면마다 기울어진
        일반 IfcSlab(표준 판이 아니다)이라 층 사용(Usage)이 아니라 층 집합 자체를 지정한다(IFC4·IFC2X3 IfcMaterialSelect 가 받는 형식).
        처마 부속 종류에 재료를 주면(roof.eaves.set material) 그 종류는 관계 하나(part_guid(요소, "material:eave:<종류>"))로 그 재료를 갖는다."""
        if self.kinds.get(eid) == "curtwall":   # 커튼월 부속(W2 ARC-22)은 종류마다 제 재료를 갖는다(_cw_rels)
            return
        f = self.f
        labeled = [(lb, p) for lb, p in sorted((self.parts.get(eid) or {}).items())
                   if not p.is_a("IfcFeatureElementSubtraction") and not (self.kinds.get(eid) == "roof" and lb.startswith(("parapet:", "drain:")))   # 평지붕 파라펫·배수구(W2 스물두 번째 PR)는 지붕 층 구성을 따르지 않는다
                   and not lb.startswith("sweep:")]   # 벽 스윕(W2 서른한 번째 PR)은 제 재료를 갖는다(_sync_sweep_mats)
        host = self.ents.get(eid)
        m = ue.get_material(host, should_inherit=False) if host is not None else None
        want = m if (m is not None and m.is_a("IfcMaterial")) else None
        if want is None and self.kinds.get(eid) == "roof" and our_usage(m):
            want = m.ForLayerSet
        gid = part_guid(eid, "material")
        em = self._eave_mats.get(eid) if self.kinds.get(eid) == "roof" else {}
        if em is None:   # 이 세션에서 아직 투영하지 않은 지붕(가져온 파일): 파일에 있는 종류별 관계에서 읽는다
            em = {}
            for k in EAVE_IFC:
                try:
                    r = f.by_guid(part_guid(eid, f"material:eave:{k}"))
                except RuntimeError:
                    continue
                if r.is_a("IfcRelAssociatesMaterial") and r.RelatingMaterial is not None and r.RelatingMaterial.is_a("IfcMaterial"):
                    em[k] = r.RelatingMaterial.Name
        groups = {gid: [[], want]}   # 관계 GlobalId -> [부속들, 재료]
        gof = {}
        for lb, p in labeled:
            g = gid
            if lb.startswith("eave:") and lb.split(":")[1] in em:
                k = lb.split(":")[1]
                g = part_guid(eid, f"material:eave:{k}")
                if g not in groups:
                    groups[g] = [[], self._named_material(em[k])]
            groups[g][0].append(p)
            gof[p.id()] = g
        if self.kinds.get(eid) == "roof":   # 부속이 없어진(또는 재료를 뗀) 처마 종류의 관계도 찾아 지운다
            for k in EAVE_IFC:
                groups.setdefault(part_guid(eid, f"material:eave:{k}"), [[], None])
        canon, old_mats = {}, []
        for g in groups:
            try:
                r = f.by_guid(g)
            except RuntimeError:
                r = None
            if r is not None and r.is_a("IfcRelAssociatesMaterial"):
                canon[g] = r
        mine = {r.id() for r in canon.values()}
        for _lb, p in labeled:
            for r in list(p.HasAssociations or ()):
                if not r.is_a("IfcRelAssociatesMaterial") or r == canon.get(gof[p.id()]):
                    continue
                if r.id() not in mine:
                    old_mats.append(r.RelatingMaterial)   # 부속에 따로 붙은 재료 지정(외부 도구 등)은 뗀다
                rest = tuple(x for x in r.RelatedObjects if x != p)
                if rest:
                    r.RelatedObjects = rest
                elif r.id() in mine:
                    r.RelatedObjects = ()   # 다른 무리의 관계: 아래에서 그 무리를 맞출 때 다시 채우거나 지운다
                else:
                    f.remove(r)
        for g, (ps, w) in groups.items():
            c = canon.get(g)
            if w is None or not ps:
                if c is not None:
                    old_mats.append(c.RelatingMaterial)
                    f.remove(c)
            elif c is None:
                f.createIfcRelAssociatesMaterial(g, None, None, None, ps, w)
            else:
                if c.RelatingMaterial != w:
                    old_mats.append(c.RelatingMaterial)
                    c.RelatingMaterial = w
                if list(c.RelatedObjects) != ps:
                    c.RelatedObjects = ps
        for om in old_mats:   # 이제 아무도 쓰지 않는 재료는 지운다(재료 목록이 상태의 함수여야 취소 후 해시가 복원된다)
            if om is not None and all(om != w for _, w in groups.values()):
                try:
                    self._gc_material(om)
                except RuntimeError:
                    pass   # 이미 지웠다

    def _stair_solid(self, run, width, n, rise, zbase, zbot):
        """단 묶음 하나의 톱니 옆모습을 폭 방향으로 압출한 솔리드. 챌판 n 개가 zbase 에서 올라가고 밑은 zbot 까지 채운다."""
        f = self.f
        x1, y1, x2, y2 = run
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        td = length / (n - 1)
        pts = [(0.0, zbot)]
        for k in range(n):
            pts.append((k * td, zbase + (k + 1) * rise))
            if k < n - 1:
                pts.append(((k + 1) * td, zbase + (k + 1) * rise))
        pts.append((length, zbot))
        pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(a), float(b)]) for a, b in pts + [pts[0]]])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
        # 솔리드 좌표계: 원점 = 걸음선 시작점에서 왼쪽으로 폭의 절반, 축(압출) = 오른쪽 법선, 기준 방향 = 걸음선 방향
        ox, oy = x1 - uy * width / 2.0, y1 + ux * width / 2.0
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(ox), float(oy), 0.0]),
                                          f.createIfcDirection([float(uy), float(-ux), 0.0]), f.createIfcDirection([float(ux), float(uy), 0.0]))
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(width))

    def _project_stair(self, eid, spec):
        """직선 계단: 톱니 옆모습(걸음선 길이 x 높이 평면)을 폭 방향으로 압출한 솔리드 하나. 압출 방향은 걸음선의 오른쪽 법선이다(그러면 옆모습의 y 가 위쪽이 된다).
        꺾인 계단(turn)은 계단 자신에 형상이 없고 단 묶음마다 IfcStairFlight, 층참은 IfcSlab(LANDING)으로 계단에 집합한다."""
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        if "spiral" in spec:   # 방사 계단(W2 열일곱 번째 PR)
            self._project_spiral_stair(eid, spec)
            return
        if "sketch" in spec:   # 스케치 계단(W2 열일곱 번째 PR)
            self._project_sketch_stair(eid, spec)
            return
        turn = dict(spec["turn"]) if "turn" in spec else None
        if turn is not None and turn.get("winders") is not None:   # 돌음 계단(23.3): 층참 대신 쐐기 디딤판
            e.PredefinedType = "QUARTER_WINDING_STAIR" if turn["type"] == "L" else "HALF_WINDING_STAIR"
        else:
            e.PredefinedType = "STRAIGHT_RUN_STAIR" if turn is None else ("QUARTER_TURN_STAIR" if turn["type"] == "L" else "HALF_TURN_STAIR")
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        n, z0 = spec["risers"], spec["base_offset"]
        if turn is None:
            if eid in self.parts:
                self._sync_parts(eid, {})
            rise = spec["height"] / n
            self._set_body(e, self._stair_solid(spec["run"], spec["width"], n, rise, z0, z0))
            return
        lay = stair_layout({"run": spec["run"], "width": spec["width"], "height": spec["height"], "risers": n, "turn": turn})
        rise = lay["rise"]
        if e.Representation is not None:   # 직선이던 계단이 꺾였다: 계단 자신의 몸체를 없앤다
            shape = e.Representation
            e.Representation = None
            ue.remove_deep2(f, shape)
        wanted = {}
        for i, fl in enumerate(lay["flights"]):
            wanted[f"flight:{i}"] = {
                "cls": "IfcStairFlight", "name": f"{spec['name']}-flight{i + 1}", "rel": "aggregate",
                "attrs": {"NumberOfRisers": fl["n"], "NumberOfTreads": fl["n"] - 1, "RiserHeight": float(rise), "TreadLength": float(fl["td"]), "PredefinedType": "STRAIGHT"},
                "solid": (lambda fl=fl: self._stair_solid(fl["run"], spec["width"], fl["n"], rise, z0 + fl["z0"], z0 + fl["z0"] - fl["skirt"]))}
        ld = lay["landing"]
        if ld is not None:
            wanted["landing"] = {"cls": "IfcSlab", "name": f"{spec['name']}-landing", "rel": "aggregate", "attrs": {"PredefinedType": "LANDING"},
                                 "solid": (lambda: self._solid(ld["poly"], ld["t"], z0=z0 + ld["z"] - ld["t"]))}
        else:   # 돌음: 회전부 쐐기들을 IfcStairFlight(WINDER) 하나에 담는다(쐐기마다 수직 압출 솔리드). 챌판은 쐐기 사이 m - 1 개
            wd = lay["winders"]
            m = len(wd["wedges"])
            wanted["winder"] = {
                "cls": "IfcStairFlight", "name": f"{spec['name']}-winder", "rel": "aggregate",
                "attrs": {"NumberOfRisers": m - 1, "NumberOfTreads": m, "RiserHeight": float(rise), "TreadLength": float(wd["tread"]), "PredefinedType": "WINDER"},
                "solid": (lambda: [self._solid(w["poly"], w["z"] - w["zb"], z0=z0 + w["zb"]) for w in wd["wedges"]])}
        self._sync_parts(eid, wanted)

    def _project_spiral_stair(self, eid, spec):
        """방사 계단(W2 열일곱 번째 PR, ARC-29): IfcStair 자신에는 형상이 없고 IfcStairFlight 하나(부속 이름표 spiral, PredefinedType SPIRAL = 보행선이 원호인 단 묶음)가
        디딤판마다 수직 압출 솔리드(볼록 다각형)를 담는다. 계단 형식은 안쪽 반지름이 폭 이하면 SPIRAL_STAIR(중심 기둥 둘레로 도는 계단), 그보다 크면 CURVED_RUN_STAIR
        (굽은 단 묶음 하나). 근거: IFC4 IfcStairTypeEnum·IfcStairFlightTypeEnum 정의. IFC2X3 은 ShapeType 에 남고 단 묶음 PredefinedType 은 없다(기존 변환 규칙)."""
        from dobim_core.kinds import stair_spiral_layout
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        sp = dict(spec["spiral"])
        e.PredefinedType = "SPIRAL_STAIR" if sp["r_in"] <= spec["width"] else "CURVED_RUN_STAIR"
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if e.Representation is not None:   # 직선이던 계단이 방사 계단이 되었다: 계단 자신의 몸체를 없앤다
            shape = e.Representation
            e.Representation = None
            ue.remove_deep2(f, shape)
        lay = stair_spiral_layout({"width": spec["width"], "height": spec["height"], "risers": spec["risers"],
                                   "spiral": {"center": list(sp["center"]), "r_in": sp["r_in"], "start": sp["start"], "sweep": sp["sweep"]}})
        z0 = spec["base_offset"]
        n = spec["risers"]
        wanted = {"spiral": {"cls": "IfcStairFlight", "name": f"{spec['name']}-flight1", "rel": "aggregate",
                             "attrs": {"NumberOfRisers": n, "NumberOfTreads": n - 1, "RiserHeight": float(lay["rise"]), "TreadLength": float(lay["tread"]), "PredefinedType": "SPIRAL"},
                             "solid": (lambda: [self._solid(t["poly"], t["z"] - t["zb"], z0=z0 + t["zb"]) for t in lay["treads"]])}}
        self._sync_parts(eid, wanted)

    def _project_sketch_stair(self, eid, spec):
        """스케치 계단(W2 열일곱 번째 PR, ARC-29): 방사 계단과 같이 IfcStair 자신은 형상이 없고 IfcStairFlight 하나(이름표 sketch)가 디딤판 조각마다
        수직 압출 솔리드를 담는다. 보행선에 원호가 있으면 CURVED_RUN_STAIR + 단 묶음 CURVED(보행선이 굽은 단 묶음), 직선뿐이면 STRAIGHT_RUN_STAIR + STRAIGHT."""
        from dobim_core.kinds import stair_sketch_layout
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        sk = dict(spec["sketch"])
        curved = any(sk["bulges"])
        cors = sk.get("corners", ())
        e.PredefinedType = "CURVED_RUN_STAIR" if curved else "STRAIGHT_RUN_STAIR"
        if cors:   # 꺾인 모서리(W2 스무 번째 PR): 호가 없으면 총 꺾임각으로 사분(90)·반(180)·3/4(270) 돌음·꺾임 계단, 그 밖의 각은 NOTDEFINED
            skl = stair_sketch_layout({"width": spec["width"], "height": spec["height"], "risers": spec["risers"],
                                       "sketch": {"path": [list(q) for q in sk["path"]], "corners": list(cors), **({"bulges": list(sk["bulges"])} if sk["bulges"] else {})}})
            tot = sum(abs(c["sw"]) for c in skl["corners"])
            quarters = next((q for q in (1, 2, 3) if abs(tot - 90.0 * q) <= 10.0), None)
            winding = any(c["m"] >= 2 for c in skl["corners"])
            if not curved:
                e.PredefinedType = ("NOTDEFINED" if quarters is None else
                                    {1: "QUARTER_WINDING_STAIR", 2: "HALF_WINDING_STAIR", 3: "THREE_QUARTER_WINDING_STAIR"}[quarters] if winding else
                                    {1: "QUARTER_TURN_STAIR", 2: "HALF_TURN_STAIR", 3: "THREE_QUARTER_TURN_STAIR"}[quarters])
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if e.Representation is not None:   # 직선이던 계단이 스케치 계단이 되었다: 계단 자신의 몸체를 없앤다
            shape = e.Representation
            e.Representation = None
            ue.remove_deep2(f, shape)
        skp = {"path": [list(q) for q in sk["path"]]}
        if sk["bulges"]:
            skp["bulges"] = list(sk["bulges"])
        if cors:
            skp["corners"] = list(cors)
        if sk.get("landings"):
            skp["landings"] = list(sk["landings"])
        if sk.get("balanced"):
            skp["balanced"] = list(sk["balanced"])
        lay = stair_sketch_layout({"width": spec["width"], "height": spec["height"], "risers": spec["risers"], "sketch": skp})
        z0 = spec["base_offset"]
        n = spec["risers"]
        if lay["landings"] and not cors and not curved:   # 층참 변(W2 스물세 번째 PR): 직선뿐이면 단 묶음 수로 STRAIGHT_RUN_STAIR(1)·TWO_STRAIGHT_RUN_STAIR(2)·NOTDEFINED(3 이상)
            nfl = sum(1 for a_, b_ in zip([None] + lay["treads"], lay["treads"]) if "landing" not in b_ and (a_ is None or "landing" in a_))
            e.PredefinedType = {1: "STRAIGHT_RUN_STAIR", 2: "TWO_STRAIGHT_RUN_STAIR"}.get(nfl, "NOTDEFINED")
        if not lay["landings"]:   # 층참이 없으면 단 묶음 하나(이전과 같다)
            wanted = {"sketch": {"cls": "IfcStairFlight", "name": f"{spec['name']}-flight1", "rel": "aggregate",
                                 "attrs": {"NumberOfRisers": n, "NumberOfTreads": n - 1, "RiserHeight": float(lay["rise"]), "TreadLength": float(lay["td"]),
                                           "PredefinedType": "WINDER" if any(c["m"] >= 2 for c in lay["corners"]) else "CURVED" if curved else "STRAIGHT"},
                                 "solid": (lambda: [self._solid(q, t["z"] - t["zb"], z0=z0 + t["zb"]) for t in lay["treads"] for q in t["pieces"]])}}
            self._sync_parts(eid, wanted)
            return
        # 층참 변(W2 스물세 번째 PR): 층참마다 IfcSlab(LANDING)을 계단에 집합하고, 층참 사이 디딤판 묶음마다 IfcStairFlight 를 둔다(꺾인 계단 turn 과 같은 규약:
        # 단 묶음 하나의 챌판 수 = 디딤판 수 + 1 이고 층참으로 오르는 챌판은 앞 단 묶음에 센다). 층참이 맨 앞이면 앞 단 묶음은 없다.
        flights, cur = [], []
        for t in lay["treads"]:
            if "landing" in t:
                if cur:
                    flights.append(cur)
                cur = []
            else:
                cur.append(t)
        if cur:
            flights.append(cur)
        wanted = {}
        for fi, fl in enumerate(flights):
            wound = any("winder" in t and t["winder"]["m"] >= 2 for t in fl)
            wanted["sketch" if fi == 0 else f"sketch:{fi}"] = {
                "cls": "IfcStairFlight", "name": f"{spec['name']}-flight{fi + 1}", "rel": "aggregate",
                "attrs": {"NumberOfRisers": len(fl) + 1, "NumberOfTreads": len(fl), "RiserHeight": float(lay["rise"]),
                          "TreadLength": float(min(t["s1"] - t["s0"] for t in fl)), "PredefinedType": "WINDER" if wound else "CURVED" if curved else "STRAIGHT"},
                "solid": (lambda fl=fl: [self._solid(q, t["z"] - t["zb"], z0=z0 + t["zb"]) for t in fl for q in t["pieces"]])}
        for li, t in enumerate(t for t in lay["treads"] if "landing" in t):
            wanted[f"slanding:{li}"] = {"cls": "IfcSlab", "name": f"{spec['name']}-landing{li + 1}", "rel": "aggregate", "attrs": {"PredefinedType": "LANDING"},
                                        "solid": (lambda t=t: [self._solid(q, t["z"] - t["zb"], z0=z0 + t["zb"]) for q in t["pieces"]])}
        self._sync_parts(eid, wanted)

    def _project_railing(self, eid, spec):
        """난간: 손잡이(IfcSweptDiskSolid, 손잡이 윗선을 따라 3D 폴리라인)와 난간 기둥(수직 IfcSweptDiskSolid)을 한 몸체에 담는다. 배치는 레벨 좌표계 원점이다."""
        from dobim_core.kinds import RAILING_HANDRAIL_R, RAILING_POST_R, railing_geom
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        e.PredefinedType = "GUARDRAIL"
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        gp = {"path": spec["path"], "height": spec["height"], "base_offset": spec["base_offset"], "rise": spec["rise"]}
        if "parts" in spec:   # 난간 유형(W2 열세 번째 PR)
            gp["parts"] = spec["parts"]
        g = railing_geom(gp)

        def disk(pts, r):
            pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(a), float(b), float(c)]) for a, b, c in pts])
            return f.createIfcSweptDiskSolid(pl, float(r), None, None, None)
        if "parts" in spec:
            items, wanted = self._railing_members(eid, spec, g, disk)
        else:
            items, wanted = [disk(g["top"], RAILING_HANDRAIL_R)] + [disk([a, b], RAILING_POST_R) for a, b in g["posts"]], None
        self._set_body(e, items)
        if wanted is not None or eid in self.parts:   # 유형을 뗐으면 부재를 지운다. 유형 없는 난간은 이전과 같다(부속 동기화를 부르지 않는다)
            self._sync_parts(eid, wanted or {})
        # IFC4 IfcShapeRepresentationTypes: 'SweptSolid' 는 IfcExtrudedAreaSolid·IfcRevolvedAreaSolid 만 담는다. IfcSweptDiskSolid 는
        # 'AdvancedSweptSolid' 여야 검증 오류가 없다(W2 실사용 결함 1)
        e.Representation.Representations[0].RepresentationType = "AdvancedSweptSolid"

    def _railing_members(self, eid, spec, g, disk):
        """유형 난간(W2 열세 번째 PR, ARC-31): 몸체 = 상부 난간대, 부재는 종류마다 IfcMember 하나로 IfcRelAggregates(부속 GlobalId = part_guid(난간, 이름표)).
        매핑 근거: IFC4 IfcRailing 은 난간 전체(손잡이 포함)이고 그 구성 부재는 IfcMember 로 분해한다. 동자 = IfcMember POST, 중간 난간대·발루스터는
        IfcMemberTypeEnum 에 해당 값이 없어 USERDEFINED + ObjectType(RAIL·BALUSTER). 단면은 단면 폭을 지름으로 하는 원(IfcSweptDiskSolid) 근사다."""
        mem = g["members"]
        top = next(m for m in mem if m[0] == "top")
        wanted = {}
        groups = (("rails", "rail", {"PredefinedType": "USERDEFINED", "ObjectType": "RAIL"}),
                  ("posts", "post", {"PredefinedType": "POST", "ObjectType": None}),
                  ("balusters", "baluster", {"PredefinedType": "USERDEFINED", "ObjectType": "BALUSTER"}))
        for label, kind, attrs in groups:
            ms = [m for m in mem if m[0] == kind]
            if not ms:
                continue
            wanted[label] = {"cls": "IfcMember", "name": f"{spec['name']}-{label}", "rel": "aggregate", "attrs": attrs, "reptype": "AdvancedSweptSolid",
                             "solid": (lambda ms=ms: [disk(list(m[1]), m[2] / 2.0) for m in ms])}
        return [disk(top[1], top[2] / 2.0)], wanted

    def _ring_solid(self, outer, inner, depth, z0):
        """바깥 둘레와 안쪽 고리 사이(구멍 있는 프로필)를 +Z 로 depth 만큼 압출한 솔리드(파라펫)."""
        return self._voided_solid(outer, [inner], depth, z0)

    def _voided_solid(self, outer, inners, depth, z0):
        """바깥 둘레에서 구멍들(inners)을 뺀 프로필을 +Z 로 depth 만큼 압출한 솔리드(파라펫·섬 구멍이 있는 공간)."""
        f = self.f

        def loop(pts):
            return f.createIfcPolyline([f.createIfcCartesianPoint([float(x), float(y)]) for x, y in list(pts) + [pts[0]]])
        prof = f.createIfcArbitraryProfileDefWithVoids("AREA", None, loop(outer), [loop(i) for i in inners])
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, 0.0, float(z0)]), None, None)
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(depth))

    def _drain_solid(self, x, y, ztop, thickness, d):
        """평지붕 배수구의 몸체(W2 스물두 번째 PR): 지름 d 의 수직 원기둥. 지붕 판 아랫면(윗면 - 두께)에서 윗면 위 DRAIN_RIM 까지."""
        f = self.f
        prof = f.createIfcCircleProfileDef("AREA", None, None, float(d) / 2.0)
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(x), float(y), float(ztop - thickness)]), None, None)
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(thickness + DRAIN_RIM))

    def _sloped_solid(self, face, thickness):
        """경사 지붕 면 하나(볼록 다각형, 3D 점)의 솔리드: 면의 평면을 프로필로 두고 수직 아래로 thickness 만큼 압출한다(압출 방향이 평면에 비스듬하다)."""
        f = self.f
        plane = plane_of(face)
        a, b, _c = plane
        nrm = (-a, -b, 1.0)
        nl = math.sqrt(nrm[0] ** 2 + nrm[1] ** 2 + nrm[2] ** 2)
        nz = (nrm[0] / nl, nrm[1] / nl, nrm[2] / nl)
        xv = (1.0, 0.0, a)
        xl = math.sqrt(1.0 + a * a)
        xv = (xv[0] / xl, xv[1] / xl, xv[2] / xl)
        yv = (nz[1] * xv[2] - nz[2] * xv[1], nz[2] * xv[0] - nz[0] * xv[2], nz[0] * xv[1] - nz[1] * xv[0])
        o = face[0]
        pts = [((q[0] - o[0]) * xv[0] + (q[1] - o[1]) * xv[1] + (q[2] - o[2]) * xv[2],
                (q[0] - o[0]) * yv[0] + (q[1] - o[1]) * yv[1] + (q[2] - o[2]) * yv[2]) for q in face]
        pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(u), float(v)]) for u, v in pts + [pts[0]]])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(o[0]), float(o[1]), float(o[2])]), f.createIfcDirection([float(v) for v in nz]),
                                          f.createIfcDirection([float(v) for v in xv]))
        down = (-xv[2], -yv[2], -nz[2])   # 전역 (0,0,-1) 의 로컬 성분
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([float(v) for v in down]), float(thickness))

    def _face_void_solid(self, loop, plane, t):
        """지붕 면 개구(W2 열네 번째 PR): 윗면 위 경계 고리(평면 투영 loop)를 면 평면에 올린 프로필을 면 법선 반대쪽(아래)으로 판 두께(면에 수직)만큼 돌출한다.
        경계면과 겹치지 않게 법선 방향으로 VOID_MARGIN 위에서 시작해 두께 + 2 x VOID_MARGIN 만큼 내린다. 지붕 두께는 수직으로 재므로 면에 수직인 두께는 t / sqrt(1 + a² + b²)."""
        f = self.f
        a, b, c = plane
        nl = math.sqrt(a * a + b * b + 1.0)
        nz = (-a / nl, -b / nl, 1.0 / nl)
        xl = math.sqrt(1.0 + a * a)
        xv = (1.0 / xl, 0.0, a / xl)
        yv = (nz[1] * xv[2] - nz[2] * xv[1], nz[2] * xv[0] - nz[0] * xv[2], nz[0] * xv[1] - nz[1] * xv[0])
        o = (loop[0][0], loop[0][1], a * loop[0][0] + b * loop[0][1] + c)
        o = (o[0] + nz[0] * VOID_MARGIN, o[1] + nz[1] * VOID_MARGIN, o[2] + nz[2] * VOID_MARGIN)
        pts = []
        for x, y in loop:
            q = (x - o[0], y - o[1], a * x + b * y + c - o[2])
            pts.append((q[0] * xv[0] + q[1] * xv[1] + q[2] * xv[2], q[0] * yv[0] + q[1] * yv[1] + q[2] * yv[2]))
        pl = f.createIfcPolyline([f.createIfcCartesianPoint([float(u), float(v)]) for u, v in pts + [pts[0]]])
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
        pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(v) for v in o]), f.createIfcDirection([float(v) for v in nz]),
                                          f.createIfcDirection([float(v) for v in xv]))
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, -1.0]), float(t / nl + 2.0 * VOID_MARGIN))

    def _project_roof(self, eid, spec):
        """경사 지붕: IfcRoof 자신은 형상이 없고 경사면마다 하위 IfcSlab(PredefinedType ROOF)이 집합한다. 면의 몸체는 면 평면을 프로필로 한 비스듬한 압출이다.
        배치는 레벨 좌표계 원점이고 처마 높이는 레벨 + base_offset 이므로 레벨 높이는 읽지 않는다."""
        e = self.ents[eid]
        e.Name = spec["name"]
        if spec["form"] == "extrusion":   # 압출 지붕(W2 여덟 번째 PR): 선분 하나 = 외쪽, 둘 = 박공, 그 밖 = 볼트(곡면 근사)
            npf = len(spec["profile"]) - 1
            e.PredefinedType = "SHED_ROOF" if npf == 1 else ("GABLE_ROOF" if npf == 2 else "BARREL_ROOF")
        else:
            e.PredefinedType = ({"gable": "GABLE_ROOF", "hip": "HIP_ROOF", "shed": "SHED_ROOF", "flat": "FLAT_ROOF"}.get(spec["form"])   # 평지붕(W2 열여섯 번째 PR): FLAT_ROOF
                                or _poly_roof_type(spec.get("slopes", ())))   # poly·footprint
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if e.Representation is not None:
            shape = e.Representation
            e.Representation = None
            ue.remove_deep2(self.f, shape)
        p = {"boundary": [list(q) for q in spec["boundary"]], "form": spec["form"], "pitch": spec["pitch"], "overhang": spec["overhang"], "base_offset": spec["base_offset"]}
        for k in ("ridge", "dir"):
            if k in spec:
                p[k] = spec[k]
        if "slopes" in spec:
            p["slopes"] = list(spec["slopes"])
        if "overhangs" in spec:   # 외곽선 지붕(W2 여덟 번째 PR)·평지붕(W2 열여섯 번째 PR)
            p["overhangs"] = list(spec["overhangs"])
        if "bulges" in spec:   # 평지붕 원호 변(W2 열여섯 번째 PR)
            p["bulges"] = list(spec["bulges"])
        if "fall" in spec:   # 평지붕 배수 물매(W2 스물두 번째 PR): 면이 기울어진다
            p["fall"] = {"dir": spec["fall"][0], "pct": spec["fall"][1]}
        if "axis" in spec:   # 압출 지붕(W2 여덟 번째 PR)
            p["axis"] = list(spec["axis"])
            p["profile"] = [list(q) for q in spec["profile"]]
        gm = roof_geom(p)
        wanted = {f"face:{i}": {"cls": "IfcSlab", "name": f"{spec['name']}-face{i + 1}", "rel": "aggregate", "attrs": {"PredefinedType": "ROOF"},
                                "solid": (lambda fc=fc: self._sloped_solid(fc, spec["thickness"]))} for i, fc in enumerate(gm["faces"])}
        for pc in spec.get("eaves", ()):   # 처마 부속(W2 여덟 번째 PR): 이름표 eave:<종류:변:처마변:조각>, 닫힌 육면체 IfcFacetedBrep
            cls, attrs = EAVE_IFC[pc[1]]
            wanted[f"eave:{pc[0]}"] = {"cls": cls, "name": f"{spec['name']}-eave:{pc[0]}", "rel": "aggregate", "attrs": attrs, "reptype": "Brep",
                                       "solid": (lambda pc=pc: self._brep(*RE.piece_mesh(pc)))}
        for pc in spec.get("parapet", ()):   # 평지붕 파라펫(W2 스물두 번째 PR): 조각마다 IfcWall(PARAPET), 닫힌 육면체 IfcFacetedBrep. 이름표 parapet:<외곽 변>:<윤곽 변>
            wanted[pc[0]] = {"cls": "IfcWall", "name": f"{spec['name']}-{pc[0]}", "rel": "aggregate", "attrs": {"PredefinedType": "PARAPET"}, "reptype": "Brep",
                             "solid": (lambda pc=pc: self._brep(*RE.piece_mesh(pc)))}
        for i, (dx, dy, dz) in enumerate(spec.get("drains", ())):   # 평지붕 배수구(W2 스물두 번째 PR): IfcWasteTerminal(ROOFDRAIN) 원기둥(지붕 판 아랫면 ~ 윗면 위 DRAIN_RIM)
            wanted[f"drain:{i}"] = {"cls": "IfcWasteTerminal", "name": f"{spec['name']}-drain:{i}", "rel": "aggregate", "attrs": {"PredefinedType": "ROOFDRAIN"},
                                    "solid": (lambda dx=dx, dy=dy, dz=dz: self._drain_solid(dx, dy, dz, spec["thickness"], spec["drain_d"]))}
        if spec.get("voids"):   # 지붕 개구(W2 열네 번째 PR): 뚫는 면 IfcSlab 마다 IfcOpeningElement(이름표 void:<개구 id>:<면 번호>)
            t = spec["thickness"]
            vz0 = gm["zlow"] - t - VOID_MARGIN
            vdepth = gm["ztop"] - gm["zlow"] + t + 2.0 * VOID_MARGIN
            vps = dict(spec.get("void_psets", ()))
            for oid, oname, mode, lp, faces in spec["voids"]:
                for i in faces:
                    lb = f"void:{oid}:{i}"
                    if mode == "face":
                        sol = (lambda lp=lp, pl=gm["planes"][i]: self._face_void_solid(lp, pl, t))
                    else:
                        sol = (lambda lp=lp: self._solid(lp, vdepth, z0=vz0))
                    wanted[lb] = {"cls": "IfcOpeningElement", "name": f"{oname}-void:{oid}:{i}", "rel": "void", "on": f"face:{i}", "solid": sol}
                    if oid in vps:
                        wanted[lb]["psets"] = vps[oid]
        old_em = self._eave_mats.get(eid) or {}
        self._eave_mats[eid] = dict(spec.get("eave_materials", ()))   # 처마 부속 종류별 재료(W2 아홉 번째 PR)
        self._sync_parts(eid, wanted)
        layers = spec.get("layers")   # 지붕 층 구성(W2 여덟 번째 PR): 윗면부터 준다. IfcRoof 에 IfcMaterialLayerSetUsage(AXIS3, 윗면에서 아래로)
        if layers:
            self._assign_layers(e, tuple(layers), "AXIS3", "NEGATIVE", float(spec["base_offset"]), pairs_label(layers))
        else:
            self._clear_layers(e)
        if eid in self.parts:   # 층 구성이 바뀌었으면 부속(경사면·처마 부속)의 층 집합 지정도 따라간다(W2 아홉 번째 PR, 실사용 결함 2)
            self._mirror_material(eid)
        self._gc_names({k: v for k, v in old_em.items() if v not in self._eave_mats[eid].values()})

    # ------------------------------------------------------------ 커튼월(W2 네 번째 PR, ARC-22)
    # IfcCurtainWall 자신은 형상이 없고(레벨 좌표계 배치), 부속(멀리언 IfcMember MULLION·패널 IfcPlate CURTAIN_PANEL·문 패널 IfcDoor)이
    # 커튼월마다 IfcRelAggregates 하나(GlobalId = part_guid(커튼월, "agg"), 대상은 이름표 순서)에 매달린다. 부속의 재료는 종류마다 IfcRelAssociatesMaterial
    # 하나(GlobalId = part_guid(커튼월, "material:<종류>")). 부속 GlobalId = part_guid(커튼월, 이름표)라 어떤 순서로 만들어도 IFC 가 같은 모양이다
    # (증분 == 전체 재생성·실행 취소 후 해시). 수천 개 부속을 빠르게: 명세가 같은 부속은 다시 쓰지 않고, 없어진 부속 엔티티는 새 이름표에 다시 쓴다.
    CW_MATERIALS = {"mullion": "알루미늄", "glass": "유리", "opaque": "불투명 패널", "door": "문"}

    @staticmethod
    def _cw_cat(w) -> str:
        return "mullion" if w[0] == "IfcMember" else w[1]

    def _cw_adopt(self, eid: str, e) -> None:
        """가져온 파일의 커튼월 부속(이름 끝 "-m:키"·"-p:키", GlobalId = part_guid)을 이어받는다."""
        have = {}
        for r in getattr(e, "IsDecomposedBy", None) or ():
            for k in r.RelatedObjects:
                name = k.Name if isinstance(k.Name, str) else ""
                cut = max(name.rfind("-m:"), name.rfind("-p:"))
                if cut < 0:
                    continue
                label = name[cut + 1:]
                if k.GlobalId == part_guid(eid, label):
                    have[label] = k
        if have:
            self.parts[eid] = have
            pls = [k.ObjectPlacement for k in have.values()]
            if all(p is not None and p.is_a("IfcLocalPlacement") and p.RelativePlacement is not None for p in pls):
                axes = {p.RelativePlacement.id() for p in pls}
                if len(axes) == 1:   # 투영이 만든 모양: 부속이 배치 축 하나를 함께 쓴다. 새 부속도 그 축을 써야 부속이 더 늘어도 라이브(축 하나)와 새로 연 엔진이 같다
                    self._cw_axis[eid] = pls[0].RelativePlacement

    def _cw_rels(self, eid: str, parts: dict, cat: dict) -> None:
        """집합 관계와 종류별 재료 지정을 parts({이름표: 엔티티})·cat({이름표: 종류})에 맞춘다(대상은 이름표 순서)."""
        f = self.f
        e = self.ents[eid]
        gid = part_guid(eid, "agg")
        rel = next((r for r in (getattr(e, "IsDecomposedBy", None) or ()) if r.GlobalId == gid), None)
        want = [parts[k] for k in sorted(parts)]
        if not want:
            if rel is not None:
                f.remove(rel)
        elif rel is None:
            f.createIfcRelAggregates(gid, None, None, None, e, want)
        elif list(rel.RelatedObjects) != want:
            rel.RelatedObjects = want
        mine = self._cw_mats.get(eid) or {}
        for c, mname in sorted(self.CW_MATERIALS.items()):
            mname = mine.get(c, mname)   # 커튼월별 재료(W2 열 번째 PR)
            mg = part_guid(eid, f"material:{c}")
            try:
                mr = f.by_guid(mg)
            except RuntimeError:
                mr = None
            objs = [parts[k] for k in sorted(parts) if cat[k] == c]
            if not objs:
                if mr is not None:
                    mat = mr.RelatingMaterial
                    f.remove(mr)
                    self._gc_material(mat)
            elif mr is None:
                f.createIfcRelAssociatesMaterial(mg, None, None, None, objs, self._named_material(mname))
            else:
                if list(mr.RelatedObjects) != objs:
                    mr.RelatedObjects = objs
                old = mr.RelatingMaterial
                if not (old.is_a("IfcMaterial") and old.Name == mname):   # 재료를 바꿨다: 새 재료로 잇고 안 쓰이게 된 옛 재료는 치운다
                    mr.RelatingMaterial = self._named_material(mname)
                    self._gc_material(old)

    def _shape_solids(self, shape) -> list:
        """모양 부속(W2 열 번째 PR) -> 다각형마다 IfcExtrudedAreaSolid: 틀 (e1, e2) 평면의 다각형 프로필을 원점 + h0·n 에서 n 방향으로 (h1 - h0) 돌출(SweptSolid).
        배치 축 = n, 참조 방향 = e1 이라 프로필의 y 축이 e2 다(n = e1 x e2)."""
        f = self.f
        polys, o, e1, _e2, n, h0, h1 = shape
        out = []
        for pl in polys:
            line = f.createIfcPolyline([f.createIfcCartesianPoint([float(a), float(b)]) for a, b in list(pl) + [pl[0]]])
            prof = f.createIfcArbitraryClosedProfileDef("AREA", None, line)
            pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([float(o[0] + n[0] * h0), float(o[1] + n[1] * h0), float(o[2] + n[2] * h0)]),
                                              f.createIfcDirection([float(x) for x in n]), f.createIfcDirection([float(x) for x in e1]))
            out.append(f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection([0.0, 0.0, 1.0]), float(h1 - h0)))
        return out

    def _cw_sync(self, eid: str, spec: dict | None) -> None:
        """커튼월 부속을 명세(spec["parts"], None 이면 모두 지운다)에 맞춘다."""
        f = self.f
        e = self.ents[eid]
        if spec is not None:   # 커튼월별 부속 재료(W2 열 번째 PR): 없으면 기본 재료(CW_MATERIALS)
            self._cw_mats[eid] = dict(spec.get("materials", ()))
        have = self.parts.get(eid, {})
        sig = self._cw_sig.setdefault(eid, {})
        wanted = {} if spec is None else {w[0]: w[1:] for w in spec["parts"]}
        name = "" if spec is None else spec["name"]
        gone = sorted(set(have) - set(wanted))
        pool: dict[str, list] = {}
        keep = {k: v for k, v in have.items() if k in wanted}
        for k in gone:   # 집합·재료 관계에서 먼저 뺀 뒤 새 이름표에 다시 쓰거나 지운다
            pool.setdefault(have[k].is_a(), []).append(have[k])
            sig.pop(k, None)
        if gone:
            self._cw_rels(eid, keep, {k: self._cw_cat(wanted[k]) for k in keep})
        ax = self._cw_axis.get(eid)
        if ax is not None:   # 마지막 부속과 함께 지워졌을 수 있다
            try:
                if f.by_id(ax.id()) != ax:
                    ax = None
            except RuntimeError:
                ax = None
        for label in sorted(wanted):
            w = wanted[label]
            part = keep.get(label)
            if part is not None and not part.is_a(w[0]):
                pool.setdefault(part.is_a(), []).append(part)
                keep.pop(label)
                part = None
            pname = f"{name}-{label}"
            if part is not None and sig.get(label) == w and part.Name == pname:
                continue
            if part is None:
                reuse = pool.get(w[0])
                if reuse:
                    part = reuse.pop()
                else:
                    part = f.create_entity(w[0])
                    if ax is None:
                        ax = self._cw_axis[eid] = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint([0.0, 0.0, 0.0]), None, None)
                    part.ObjectPlacement = f.createIfcLocalPlacement(e.ObjectPlacement, ax)
                part.GlobalId = part_guid(eid, label)
                keep[label] = part
            part.Name = pname
            cls, sub, quad, z0, h = w[:5]
            shape = w[5] if len(w) > 5 else None   # 모양 부속(W2 열 번째 PR): 틀 다각형을 기울어진(또는 잘린) 면에서 돌출한다
            if cls == "IfcMember":
                part.PredefinedType, part.ObjectType = "MULLION", sub
            elif cls == "IfcPlate":
                part.PredefinedType, part.ObjectType = "CURTAIN_PANEL", sub
            else:
                part.PredefinedType = "DOOR"
                part.OverallHeight = float(h)
                part.OverallWidth = float(math.sqrt((quad[1][0] - quad[0][0]) ** 2 + (quad[1][1] - quad[0][1]) ** 2))
            if sig.get(label, (None, None, None, None, None))[2:] != w[2:] or part.Representation is None:
                self._set_body(part, self._shape_solids(shape) if shape is not None else self._solid(quad, h, z0))
            sig[label] = w
        for parts in pool.values():   # 남은 엔티티는 지운다(관계에서는 이미 빠졌다)
            for p in parts:
                self._remove_product(p)
        if keep:
            self.parts[eid] = keep
        else:
            self.parts.pop(eid, None)
            self._cw_sig.pop(eid, None)
        self._cw_rels(eid, keep, {k: self._cw_cat(wanted[k]) for k in keep})
        if not keep and ax is not None:   # 부속이 모두 갔으면 함께 쓰던 배치 축도(부속 삭제가 이미 지웠을 수 있다)
            try:
                if not f.get_inverse(ax):
                    f.remove(ax)
            except RuntimeError:
                pass
            self._cw_axis.pop(eid, None)

    def _project_curtwall(self, eid, spec):
        e = self.ents[eid]
        e.Name = spec["name"]
        self._contain(eid, spec["level"])
        if e.ObjectPlacement is None:   # 배치는 레벨 좌표계 원점 그대로라 처음 한 번만 만든다(부속 배치가 이것을 가리킨다)
            self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        elif e.ObjectPlacement.PlacementRelTo != self.ents[spec["level"]].ObjectPlacement:
            e.ObjectPlacement.PlacementRelTo = self.ents[spec["level"]].ObjectPlacement
        if self.base_mode and eid in self.parts and eid not in self._cw_sig:   # 가져온 부속: 명세를 모르므로 한 번은 모두 다시 쓴다
            self._cw_sig[eid] = {}
        self._cw_sync(eid, spec)

    def _project_elevator(self, eid, spec):
        """승강기: 카(IfcTransportElement ELEVATOR)의 상자 몸체 하나. 카 바닥은 레벨 + base_offset, 배치는 레벨 좌표계 원점이다. 샤프트는 슬래브 구멍·벽이 표현한다."""
        from dobim_core.kinds import elevator_geom, elevator_ring
        e = self.ents[eid]
        e.Name = spec["name"]
        e.PredefinedType = "ELEVATOR"
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        gp = {"shaft": spec["shaft"], "cab": spec["cab"], "base_offset": spec["base_offset"], "rise": spec["rise"]}
        if "rotation" in spec:   # 승강기 회전(W2 열일곱 번째 PR): 카 바닥 사각형을 샤프트 가운데로 돌린 다각형을 압출한다
            gp["rotation"] = spec["rotation"]
        g = elevator_geom(gp)
        self._set_body(e, self._solid(elevator_ring(gp, g["cab"]), spec["cab"][2], z0=g["z0"]))

    def _project_space(self, eid, spec):
        """공간: 경계 프로필을 레벨 좌표계 원점에서 높이만큼 압출한다. 층 소속은 포함(IfcRelContainedInSpatialStructure)이 아니라 집합(IfcRelAggregates)이다.
        분류는 ObjectType 에 둔다(비어 있으면 비운다)."""
        f = self.f
        e = self.ents[eid]
        st = self._set
        st(e, "Name", spec["name"])
        st(e, "ObjectType", spec["category"] or None)
        st(e, "PredefinedType", "INTERNAL")
        lv = spec["level"]
        if self.container_of.get(eid) != lv:
            fresh = eid not in self.container_of
            if self._bulk is not None and fresh and self._bulk_add("a", lv, e):   # 묶음 쓰기(W2 백 번째 PR): 새 공간은 층의 집합 목록 갱신을 모은다
                self.container_of[eid] = lv
            else:
                if self._bulk is not None:
                    if fresh:
                        self._bulk_sync("a", lv)
                    else:
                        self._bulk_sync_all()
                self.flush_rels()
                if eid in self.container_of:
                    api_aggregate.unassign_object(f, products=[e])
                rel = api_aggregate.assign_object(f, products=[e], relating_object=self.ents[lv])
                self.container_of[eid] = lv
                if fresh and self._bulk is not None:
                    self._bulk_open("a", lv, rel)
        self._place(e, self.ents[lv].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        if spec.get("holes"):   # 섬 구멍(방 안의 기둥·닫힌 벽 고리): 구멍 있는 프로필을 압출한다
            self._set_body(e, self._voided_solid(spec["boundary"], spec["holes"], spec["height"], 0.0))
        else:
            self._set_body(e, self._solid(spec["boundary"], spec["height"]))

    def _project_spacesep(self, eid, spec):
        """실 분리선(W2 여든한 번째 PR, baseline.md 140절): IfcVirtualElement(IFC 가 "이웃한 두 공간을 가르는 가상 경계"로 정의한 클래스)를 층에 담고(IfcRelContainedInSpatialStructure)
        레벨 좌표계 원점에 놓는다. 몸체 표현은 점들의 폴리라인 하나인 GeometricCurveSet(대지 경계와 같은 방식)이고, 분리선임은 ObjectType SPACE_SEPARATION 으로 알린다.
        IFC4·IFC2X3 모두 같은 속성(Name·ObjectType·ObjectPlacement·Representation)이다."""
        f = self.f
        e = self.ents[eid]
        e.Name = spec["name"]
        e.ObjectType = SS.OBJECT_TYPE
        self._contain(eid, spec["level"])
        self._place(e, self.ents[spec["level"]].ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        curve = f.createIfcPolyline([f.createIfcCartesianPoint([float(x), float(y)]) for x, y in spec["pts"]])
        item = f.createIfcGeometricCurveSet([curve])
        shape = e.Representation
        if shape is None:
            rep = f.createIfcShapeRepresentation(self.body, "Body", "GeometricCurveSet", [item])
            e.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
        else:
            rep = shape.Representations[0]
            old = list(rep.Items)
            rep.Items = [item]
            for o in old:
                ue.remove_deep2(f, o)

    def _project_site(self, eid, spec):
        """대지: 뼈대 대지 아래 하위 IfcSite 로 집합하고(IfcRelAggregates), 경계는 몸체 표현(GeometricCurveSet 의 닫힌 폴리라인)으로 둔다.
        표고는 RefElevation 이다. 방위·도로는 IFC 표준 속성이 아니라 의도(DoBIM_Intent)로 실려 왕복한다."""
        f = self.f
        e = self.ents[eid]
        root = self.site_root
        if root is None:
            raise DobimError("UNSUPPORTED", "뼈대 대지가 없는 파일에는 대지를 추가할 수 없다")
        e.Name = spec["name"]
        e.CompositionType = "ELEMENT"
        e.RefElevation = None if spec["elevation"] is None else float(spec["elevation"])
        if self.container_of.get(eid) != root.GlobalId:
            self.flush_rels()
            if eid in self.container_of:
                api_aggregate.unassign_object(f, products=[e])
            api_aggregate.assign_object(f, products=[e], relating_object=root)
            self.container_of[eid] = root.GlobalId
        self._place(e, root.ObjectPlacement, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        pts = list(spec["boundary"])
        curve = f.createIfcPolyline([f.createIfcCartesianPoint([float(x), float(y)]) for x, y in pts + [pts[0]]])
        item = f.createIfcGeometricCurveSet([curve])
        shape = e.Representation
        if shape is None:
            rep = f.createIfcShapeRepresentation(self.body, "Body", "GeometricCurveSet", [item])
            e.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
        else:
            rep = shape.Representations[0]
            old = list(rep.Items)
            rep.Items = [item]
            for o in old:
                ue.remove_deep2(f, o)

    def derived_guid_for(self, label: str) -> str:
        return derived_guid(self.project_guid, label)

    def unproject_opening(self, eid):
        self._unproject_door(eid)

    def _unproject_door(self, eid):
        op = self.openings.get(eid)
        if op is not None:
            api_feature.remove_feature(self.f, feature=op)   # 개구부 엔티티와 관계를 함께 지운다
            del self.openings[eid]

    def _project_door(self, eid, spec):
        f = self.f
        e = self.ents[eid]
        wall = self.ents[spec["host"]]
        st = self._set
        st(e, "Name", spec["name"])
        st(e, "OverallWidth", float(spec["width"]))
        st(e, "OverallHeight", float(spec["height"]))
        origin = (float(spec["offset"]), 0.0, float(spec["sill"]))
        xdir = (1.0, 0.0, 0.0)
        at = spec.get("at")
        if at is not None:   # 곡선 벽 호스트(W2 ARC-04): 벽 배치 틀 안의 축 위 점·접선
            origin, xdir = (float(at[0]), float(at[1]), float(spec["sill"])), (float(at[2]), float(at[3]), 0.0)
        self._contain(eid, spec["level"])
        # 문은 호스트 벽의 국소 좌표에 놓으므로 벽을 옮겨도 이 투영은 다시 하지 않는다.
        self._place(e, wall.ObjectPlacement, origin, xdir)
        w2, t2 = spec["width"] / 2.0, spec["wall_thickness"] / 2.0
        rect = [(-w2, -t2), (w2, -t2), (w2, t2), (-w2, t2)]
        self._set_body(e, self._solid(rect, spec["height"]))
        if at is not None:   # 개구부 상자는 휜 벽 두께를 다 뚫도록 깊게
            rect = [(-w2, -at[4]), (w2, -at[4]), (w2, at[4]), (-w2, at[4])]
        # 개구부는 투영이 소유한다. 이미 있고 이 문·벽과 이어져 있으면 제자리에서 고쳐 GlobalId·붙은 속성을 유지한다(외부 도구가 GlobalId 를
        # 바꿨어도 그대로 둔다). 없으면 새로 만든다: GlobalId 는 되돌린 지우기가 남긴 값, 없으면 문 id 에서 결정적으로 얻는다.
        op = self.openings.get(eid)
        if op is not None and op.Representation is not None and any(
                r.is_a("IfcRelVoidsElement") and r.RelatingBuildingElement == wall for r in f.get_inverse(op)) and any(
                r.is_a("IfcRelFillsElement") and r.RelatedBuildingElement == e for r in f.get_inverse(op)):
            op.Name = spec["name"] + "-opening"
            self._place(op, wall.ObjectPlacement, origin, xdir)
            self._set_body(op, self._solid(rect, spec["height"]))
            return
        self._unproject_door(eid)
        if self._bulk is not None:   # 소유자 기록이 없는 IFC4(begin_bulk 가 확인했다): api_root.create_entity 가 하는 일은 GlobalId 를 채우는 것뿐이다(개구부는 기본값을 더 채우는 클래스가 아니다)
            op = self._mk("IfcOpeningElement", self._opening_gid.get(eid) or opening_guid(eid))
        else:
            op = api_root.create_entity(f, ifc_class="IfcOpeningElement")
            op.GlobalId = self._opening_gid.get(eid) or opening_guid(eid)
        st(op, "Name", spec["name"] + "-opening")
        self._place(op, wall.ObjectPlacement, origin, xdir)
        mk = self._mk
        st(op, "Representation", mk("IfcProductDefinitionShape", None, None, [
            mk("IfcShapeRepresentation", self.body, "Body", "SweptSolid", [self._solid(rect, spec["height"])])]))
        self.attach_opening(op, wall, e, origin, xdir)
        self.openings[eid] = op
        self._opening_gid[eid] = op.GlobalId

    # ------------------------------------------------------------ 의미 해시·검증·내보내기
    def semantic_dump(self) -> list:
        """STEP 번호와 무작위 GlobalId 를 뺀 정규화 덤프. OS·실행 순서와 무관해야 한다 (S0 발견 7)."""
        val, ent = make_norm(self.f)
        info_of = _info_fn(self.f)
        dumps = _ENCODE_COMPACT   # json.dumps(x, sort_keys=True, separators=(",", ":")) 와 같다(인코더를 호출마다 새로 만들지 않는다)

        f = self.f
        prods = []
        for e in list(f.by_type("IfcProduct")) + list(f.by_type("IfcTypeObject")):
            info = info_of(e)
            d = {"t": info.pop("type")}
            for name, v in info.items():
                if name == "OwnerHistory":
                    continue
                d[name] = val(v)
            prods.append(d)
        prods.sort(key=lambda d: d["GlobalId"])
        rels = [dumps(ent(r)) for r in f.by_type("IfcRelationship")]
        rels.sort()
        others = [dumps(ent(e)) for t in ("IfcProject", "IfcMaterial") for e in f.by_type(t)]
        # S2: 몸체에 입힌 스타일(요소별), 어느 요소에도 속하지 않은 스타일, 타입 객체, 수량 세트. 비어 있으면 아무것도 더하지 않는다
        # (코어가 직접 만든 모델의 해시는 그대로다)
        reached: set[int] = set()
        styled = f.by_type("IfcStyledItem")
        if styled:   # 스타일 항목이 하나도 없으면 어느 표현 항목의 StyledByItem 도 비어 있다: 제품마다 표현 트리를 훑을 필요가 없다
            for e in f.by_type("IfcProduct"):
                if e.Representation is None:
                    continue
                for shape in e.Representation.Representations or ():
                    for it in shape.Items or ():
                        for st in it.StyledByItem or ():
                            reached.add(st.id())
                            others.append(dumps({"styled": e.GlobalId, "name": st.Name, "styles": val(st.Styles)}))
            for st in styled:
                if st.id() not in reached:
                    others.append(dumps({"styled_other": {"name": st.Name, "styles": val(st.Styles)}}))
        for t in ("IfcTypeObject", "IfcElementQuantity", "IfcMapConversion", "IfcProjectedCRS"):   # 공유 좌표(W2 마흔다섯 번째 PR): 없으면 아무것도 더하지 않는다(해시 그대로)
            others.extend(dumps(ent(e)) for e in f.by_type(t))
        others.sort()
        ent.forget()
        return [prods, rels, others]

    def semantic_hash(self) -> str:
        """덤프를 JSON 으로 적은 글의 sha256. 덤프는 파이썬 사전·목록 수백만 개를 한꺼번에 만들었다 버리는 일이라(5만 요소: 제품·관계 덤프)
        그동안 순환 쓰레기 수집기가 새 객체를 계속 훑는다. 이 계산 동안만 멈추고, 덤프가 모두 풀린 뒤에 원래 상태로 되돌린다.
        덤프의 사전들은 순환에 남지 않아(semantic_dump 끝의 `ent.forget`) 참조 계수로 풀리고, 켠 뒤의 작업에 밀린 수집이 몰려오지 않는다.
        값·순서는 그대로다."""
        gc_on = gc.isenabled()
        gc.disable()
        try:
            blob = _ENCODE_COMPACT(self.semantic_dump())
            return hashlib.sha256(blob.encode("utf-8")).hexdigest()
        finally:
            if gc_on:
                gc.enable()

    # ------------------------------------------------------------ 뷰·주석 정의 (ADR-0015)
    def _defs_pset(self, create: bool):
        """프로젝트의 DoBIM_Defs 속성셋(없고 create 가 아니면 None). 프로젝트가 정확히 하나가 아니면 None(정의를 실을 곳이 모호하다)."""
        f = self.f
        projs = f.by_type("IfcProject")
        if len(projs) != 1:
            return None
        proj = projs[0]
        for r in proj.IsDefinedBy or ():
            d = r.RelatingPropertyDefinition if r.is_a("IfcRelDefinesByProperties") else None
            if isinstance(d, ifcopenshell.entity_instance) and d.is_a("IfcPropertySet") and d.Name == DEFS_PSET:
                return d
        if not create:
            return None
        ps = self._add_pset(proj, DEFS_PSET)
        ps.GlobalId = derived_guid(self.project_guid, "defs:pset")   # 무작위 GlobalId 면 같은 프로젝트를 세션마다 내보낼 때 ifcdiff 가 바뀐 것으로 센다
        for r in f.get_inverse(ps):
            if r.is_a("IfcRelDefinesByProperties"):
                r.GlobalId = derived_guid(self.project_guid, "defs:rel")
        return ps

    @staticmethod
    def _text_of(p):
        """속성(IfcPropertySingleValue)의 문자열 값(아니면 None)."""
        if not p.is_a("IfcPropertySingleValue") or p.NominalValue is None:
            return None
        v = getattr(p.NominalValue, "wrappedValue", None)
        return v if isinstance(v, str) else None

    def adopt_defs(self, ids) -> None:
        """가져온 파일에서 되살린 정의 id(ids)의 속성을 이 모델이 소유한 것으로 이어받는다(현재 텍스트를 기억한다: 같으면 다시 쓰지 않는다)."""
        ps = self._defs_pset(False)
        if ps is None:
            return
        have = {p.Name: self._text_of(p) for p in ps.HasProperties or ()}
        for i in ids:
            if have.get(i) is not None:
                self._defs_text[i] = have[i]
        names = [getattr(p, "Name", None) for p in ps.HasProperties or ()]
        for p in ps.HasProperties or ():
            n = getattr(p, "Name", None)
            if not isinstance(n, str) or n in self._defs_text or names.count(n) != 1:   # 이름이 겹치는 속성은 어느 쪽이 원본인지 몰라 되돌리지 않는다
                continue
            if p.is_a("IfcPropertySingleValue"):
                nv = p.NominalValue
                self._ext_defs[n] = (nv.is_a(), nv.wrappedValue) if nv is not None else (None, None)
            else:
                self._ext_defs[n] = None

    def has_ext_def(self, eid: str) -> bool:
        """가져온 파일에 이 id 의 정의 속성이 외부 것으로 있는가(새 정의를 만들면 덮어쓰게 된다)."""
        return eid in self._ext_defs and eid not in self._defs_text

    def sync_defs(self, desired: dict[str, str]) -> bool:
        """IFC 의 정의 속성을 desired({요소 id: 텍스트})와 같게 한다. 소유한 속성만 더하고·고치고·지운다. 바꾼 게 없으면 False.
        마지막 소유 속성이 지워져 속성셋이 비면 속성셋도 지운다(정의가 없던 때와 같은 IFC)."""
        removed = [i for i in self._defs_text if i not in desired]
        changed = {i: t for i, t in desired.items() if self._defs_text.get(i) != t}
        if not removed and not changed:
            return False
        ps = self._defs_pset(create=bool(changed))
        if ps is None:   # 지울 것만 있는데 속성셋이 없다(이미 없다) 또는 프로젝트가 모호해 실을 곳이 없다
            for i in removed:
                self._defs_text.pop(i, None)
            return False
        f = self.f
        try:
            restore = [i for i in removed if self._ext_defs.get(i) is not None]   # 덮어썼던 외부 정의: 지우지 않고 원본으로 되돌린다
            props = {i: None for i in removed if i not in restore}
            props.update({i: f.createIfcText(t) for i, t in sorted(changed.items())})
            api_pset.edit_pset(f, pset=ps, properties=props)
            for p in ps.HasProperties or ():
                if getattr(p, "Name", None) in restore and p.is_a("IfcPropertySingleValue"):
                    tname, val = self._ext_defs[p.Name]
                    p.NominalValue = None if tname is None else f.create_entity(tname, val)
            if not [p for p in ps.HasProperties or () if p.is_a("IfcProperty")]:
                api_pset.remove_pset(f, product=f.by_type("IfcProject")[0], pset=ps)
        except BaseException as ex:   # 어디까지 적용됐는지 모른다: 오염으로 표시한다(엔진이 로그에서 다시 만든다)
            self.tainted = f"정의 속성 갱신 실패: {type(ex).__name__}: {ex}"
            raise
        for i in removed:
            self._defs_text.pop(i, None)
        self._defs_text.update(changed)
        return True

    def sync_georef(self, want) -> bool:
        """IFC4 의 공유 좌표(IfcMapConversion·IfcProjectedCRS·TrueNorth·뼈대 RefElevation)를 want(None = 행 없음)와 같게 한다. 행이 없으면 아무것도 하지 않는다(ifc_georef.py)."""
        from dobim_core import ifc_georef as GEO
        return GEO.sync(self, want)

    def georef_foreign(self) -> bool:
        """가져온 파일에 외래 IfcMapConversion(DoBIM 이 쓰지 않은 공유 좌표)이 있는가: 있으면 DoBIM 은 그것을 건드리지 않는다."""
        from dobim_core import ifc_georef as GEO
        return GEO.foreign(self)

    def georef_info(self, extra=None, pick: int | None = None) -> dict:
        """가져온 파일의 지리 참조를 mm·도로 환산해 보고한다(읽기만, ifc_georef.describe). extra = 스키마가 모르는 IfcMapConversionScaled 줄(원본 바이트 문자열 수준),
        pick = 채택할 IfcMapConversion 번호(없으면 번호가 가장 작은 것)."""
        from dobim_core import ifc_georef as GEO
        return GEO.describe(self, extra, pick)

    def defs_texts(self) -> dict[str, str]:
        """IFC 에 실려 있는 정의 텍스트(소유한 것만, 일관성 시험용)."""
        ps = self._defs_pset(False)
        if ps is None:
            return {}
        out = {}
        for p in ps.HasProperties or ():
            v = self._text_of(p)
            if p.Name in self._defs_text and v is not None:
                out[p.Name] = v
        return out

    def intent_texts(self) -> dict[str, str]:
        """IFC 에 복제된 의도 (일관성 시험용)."""
        out = {}
        for eid, e in self.ents.items():
            p = ue.get_pset(e, INTENT_PSET, should_inherit=False)
            if p is not None:
                out[eid] = p.get("Intent")
        return out

    def validate(self, express: bool = True) -> dict:
        """내보낼 파일과 같은 내용을 검사한다: 첫 글자가 무효한 GlobalId(사용자 id)는 ifc.export 처럼 바꾼 사본으로 본다(globalid.py)."""
        from dobim_core import validate_fast as VF
        try:
            lg = VF.run(self.f, express, getattr(self, "index_ok", None))   # 문제없음이 확실한 엔티티는 건너뛰고 나머지만 공식 검증기가 본다(결과는 같다)
        except Exception as ex:  # 검증기 자체의 실패도 오류로 센다
            return {"errors": 1, "warnings": 0, "samples": [f"검증기 예외: {ex!r}"]}
        errs = [s for s in lg.statements if s["level"] in ("error", "critical")]
        warns = [s for s in lg.statements if s["level"] == "warning"]
        samples = [_steady(s["message"])[:200] for s in errs[:8]]   # 메모리 주소는 실행마다 달라 같은 파일의 응답이 달라진다
        return {"errors": len(errs), "warnings": len(warns), "samples": samples}

    def write(self, path: str) -> None:
        self.f.write(path)
