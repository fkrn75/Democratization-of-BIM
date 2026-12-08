# SPDX-License-Identifier: MPL-2.0
"""디자인 옵션이 있는 프로젝트의 IFC 내보내기 거르기 (W2 예순두 번째 PR, VIEW-23, baseline.md 121.8).

ifc.export 는 기본으로 주 모델과 세트마다의 주 옵션 요소만 싣는다(주 옵션이 아닌 옵션의 요소는 속성 표시 없이 뺀다). 모든 옵션을 싣고 싶으면 design_options=all 이다.
정본 투영은 건드리지 않고 사본에서만 뺀다(다른 내보내기·열기·해시는 그대로). 거를 요소가 없으면(옵션을 쓰지 않았거나 모든 옵션 요소가 주 옵션이다) 사본도 만들지 않아
출력 바이트가 이전과 같다.
"""
from __future__ import annotations

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.element as ue

from dobim_core import dopts as DO


def dropped_ids(sets, omap) -> list:
    """주 옵션이 아닌 옵션에 속한 요소 id(알 수 없는 세트·옵션은 주 모델로 보고 빼지 않는다). 정렬해 결정적이다."""
    main = {n: m for n, _o, m in sets}
    opts = {n: o for n, o, _m in sets}
    return sorted(e for e, (s, o) in omap.items() if s in main and o in opts[s] and o != main[s])


def filtered_copy(f, ids):
    """IFC 파일 f 의 사본에서 ids 의 제품(과 그 아래 분해 부속: 커튼월의 멀리언·패널, 스택 벽의 부분 벽 등)을 지운다. 개구부·채움 관계·배치·형상은 제품과 함께 지워진다.
    반환 = (사본, 지운 제품 수). 정본 f 는 그대로다."""
    c = ifcopenshell.file.from_string(f.to_string())
    before = len(c.by_type("IfcProduct"))
    for gid in ids:
        try:
            ent = c.by_guid(gid)
        except RuntimeError:   # 앞서 지운 제품의 분해 부속이라 이미 없다
            continue
        for child in reversed(list(ue.get_decomposition(ent))):   # 아래에서 위로: 부속을 먼저 지운다
            try:
                ifcopenshell.api.run("root.remove_product", c, product=child)
            except (RuntimeError, ValueError, KeyError):
                continue
        ifcopenshell.api.run("root.remove_product", c, product=ent)
    return c, before - len(c.by_type("IfcProduct"))


def omap_of(ifc_model) -> dict:
    """정본 투영의 옵션 속성 표 {요소: (세트, 옵션)}(한쪽이 비면 건너뛴다)."""
    return {e: m for e, m in ifc_model.prop_map(DO.PSET, (DO.P_SET, DO.P_OPTION)).items() if m[0] is not None and m[1] is not None}
