# SPDX-License-Identifier: MPL-2.0
"""외래 IFC 의 위상 속성 채택: 순수 규칙 (W2 일흔일곱 번째 PR, baseline.md 136절).

다른 도구(Revit 등)가 내보낸 IFC 는 요소마다 생성·철거 위상 이름을 속성으로 싣는다(Revit 은 매개변수 그룹 `Phasing` 의 `Phase Created`·`Phase Demolished`).
IFC 에는 위상의 **순서**가 없다(이름만 있다). 이 모듈은 요소별 (생성, 철거) 이름 표에서 DoBIM 위상 목록의 순서와 요소별 표시를 정한다. ifcopenshell 을 import 하지 않는다.
읽기(속성 관계 훑기)는 IfcModel.phase_marks, 적용은 commands.ifc_import(adopt_phases)의 phase.rename·phase.add·phase.set 이 맡는다.

규약표(순서·이름 충돌)
  이름        앞뒤 공백을 뗀다. 빈 글·64자 초과·NUL 이 든 값은 그 요소의 그 필드만 없는 것으로 본다(집계해 경고). 대소문자·가운데 공백은 다른 이름이다(같게 보는 것은 위험하다)
  속성 이름   속성셋 이름(기본 Phasing)과 속성 이름은 글자·숫자만 남기고 소문자로 맞춰 견준다(`Phase Created` = `PhaseCreated` = `phase_created`). 같은 요소에 DoBIM 이름(`PhaseCreated`)과
              다른 표기가 함께 있으면 DoBIM 이름이 이긴다
  순서        ① 호출이 준 순서(order)에 있고 파일에도 있는 이름이 그 순서로 앞에 온다 ② 나머지는 "생성 위상 -> 철거 위상" 제약(요소가 생성과 철거 이름을 둘 다 가질 때)을 위상 정렬로 만족한다
              ③ 제약이 정하지 못하는 동순위는 자연 정렬(숫자 덩어리는 수로: Phase 2 < Phase 10)·이름 순 ④ 제약이 순환이면 남은 이름 중 ③의 키가 가장 앞선 것부터(그 순환의 제약은 버린다)
  개수 상한   서로 다른 이름이 위상 상한(NAMES_MAX)을 넘으면 정해진 순서의 앞 상한 개까지만 쓰고 나머지 이름을 가진 필드는 없는 것으로 본다(집계해 경고)
  모순        정해진 순서에서 철거 위상이 생성 위상(없으면 첫 위상)보다 앞서는 요소는 철거 값을 버린다(집계해 경고). 같은 위상이면 임시(같은 위상에서 짓고 헐림)로 둔다
  표시        생성 위상이 첫 위상이면 표시하지 않는다(표시 없음 = 첫 위상: 119.2). 철거 위상은 있으면 표시한다
"""
from __future__ import annotations

import re

from dobim_core import phases as PH

PSET = PH.PSET   # 기본 속성셋 이름: Revit 이 매개변수 그룹 이름으로 쓰는 Phasing 이 DoBIM 의 속성셋 이름과 같다
KEY_C, KEY_D = "phasecreated", "phasedemolished"


def norm(s) -> str:
    """이름 견줌 키: 글자·숫자만 남기고 소문자로(공백·밑줄·하이픈·대소문자 무시)."""
    return "".join(c for c in str(s).casefold() if c.isalnum())


def clean(v):
    """속성 값 -> 위상 이름 또는 None(없음). (이름, 잘못된 값인가)"""
    if not isinstance(v, str):
        return None, False
    t = v.strip()
    if not t:
        return None, False
    if len(t) > PH.NAME_MAX or "\x00" in t:
        return None, True
    return t, False


def natural_key(name: str) -> tuple:
    """자연 정렬 키: 숫자 덩어리는 수로, 나머지는 소문자 글로. 같으면 이름 자체로 가른다."""
    parts = re.split(r"(\d+)", name)
    return (tuple((0, int(p), "") if p.isdigit() else (1, 0, p.casefold()) for p in parts if p != ""), name)


def order_names(names: set, edges: set, explicit=()) -> list:
    """이름 집합의 순서. explicit(파일에도 있는 것만)가 앞, 나머지는 edges((앞, 뒤) 쌍)를 위상 정렬로 만족하고 동순위·순환은 자연 정렬 키로 정한다."""
    out: list = []
    for n in explicit:
        if n in names and n not in out:
            out.append(n)
    rest = names - set(out)
    ed = {(a, b) for a, b in edges if a in rest and b in rest and a != b}
    indeg = {n: 0 for n in rest}
    for _a, b in ed:
        indeg[b] += 1
    while rest:
        ready = [n for n in rest if indeg[n] == 0] or sorted(rest, key=natural_key)[:1]   # 순환이면 키가 가장 앞선 하나
        n = min(ready, key=natural_key)
        out.append(n)
        rest.discard(n)
        for a, b in list(ed):
            if a == n:
                ed.discard((a, b))
                indeg[b] -= 1
            elif b == n:
                ed.discard((a, b))
    return out


def plan(marks: dict, explicit=()) -> dict:
    """요소 id -> (생성 이름 원문, 철거 이름 원문) 표에서 채택 계획을 만든다.
    반환: {"names": 위상 목록(순서대로), "stamps": {id: (생성 또는 None, 철거 또는 None)}(표시할 것만),
           "report": {"invalid": 잘못된 값 수, "over_limit": 상한 때문에 버린 값 수, "contradiction": 철거를 버린 요소 수, "unknown_order": 파일에 없는 order 이름, "elements": 위상 정보가 있는 요소 수}}."""
    cleaned: dict = {}
    invalid = 0
    for eid in sorted(marks):
        c, bad_c = clean(marks[eid][0])
        d, bad_d = clean(marks[eid][1])
        invalid += int(bad_c) + int(bad_d)
        if c is not None or d is not None:
            cleaned[eid] = (c, d)
    names = {n for pair in cleaned.values() for n in pair if n is not None}
    edges = {(c, d) for c, d in cleaned.values() if c is not None and d is not None and c != d}
    explicit = tuple(dict.fromkeys(explicit))
    order = order_names(names, edges, explicit)
    over = 0
    if len(order) > PH.NAMES_MAX:
        keep = set(order[:PH.NAMES_MAX])
        over = sum((c is not None and c not in keep) + (d is not None and d not in keep) for c, d in cleaned.values())
        order = order[:PH.NAMES_MAX]
    idx = {n: i for i, n in enumerate(order)}
    stamps: dict = {}
    contradiction = 0
    for eid, (c, d) in cleaned.items():
        if c is not None and c not in idx:
            c = None
        if d is not None and d not in idx:
            d = None
        if d is not None and idx[d] < idx[c if c is not None else order[0]]:
            d = None
            contradiction += 1
        if c is not None and c == order[0]:
            c = None   # 표시 없음 = 첫 위상
        if c is not None or d is not None:
            stamps[eid] = (c, d)
    return {"names": order, "stamps": stamps,
            "report": {"invalid": invalid, "over_limit": over, "contradiction": contradiction, "unknown_order": [n for n in explicit if n not in names][:20], "elements": len(cleaned)}}
