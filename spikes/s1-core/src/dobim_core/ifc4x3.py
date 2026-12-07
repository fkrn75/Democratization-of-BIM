# SPDX-License-Identifier: MPL-2.0
"""외래 IFC4X3 파일 가져오기(W2 쉰아홉 번째 PR, baseline.md 118절).

가져오기(foreign)는 IFC4 파일만 읽는다. IFC2x3 가 그렇듯(ifc2x3.to_ifc4) IFC4X3 파일도 먼저 IFC4 로 낮춰 같은 길로 가져온다:
외래 기반으로 보존하는 것도 낮춘 IFC4 다. ifcopenshell 의 스키마 이전기(ifcopenshell.util.schema.Migrator)가 IFC4X3 -> IFC4 를 한다.

이전기는 IFC4 에 없는 클래스를 만나면 오류를 낸다(정렬·도로·교량·철도·`IfcFacilityPart` 계열·`IfcLinearPlacement`·곡선 세그먼트 등).
그 개체와, 그 개체를 필수로 참조하는 개체(예: 선형 배치를 쓰는 요소)는 조용히 버리지 않고 **개수를 세어 경고로 알린다**.
  * 관계(IfcRelationship): 버리는 개체를 가리키는 쪽은 줄이고(관계 대상 목록에서 뺀다), 관계의 필수 쪽이 버려지면 관계를 버린다.
    그때 남는 대상(예: 도로 부분에 담겨 있던 요소)은 소속을 잃으므로 그 수를 따로 알린다.
  * 지리 참조: `IfcMapConversion` 은 IFC4 와 속성이 같아 그대로 올라간다. `IfcMapConversionScaled`(IFC4 에 없는 하위 타입)는 IFC4 스키마가 모르는
    줄이라 ifcopenshell 이 열 때 버린다: 낮춘 원본 바이트에 줄 그대로 더해 둔다(ifc_georef.scan_scaled 가 문자열 수준으로 읽는다, 113절).
받는 FILE_SCHEMA 이름은 설치된 ifcopenshell 이 여는 것만이다(ACCEPTED)."""
from __future__ import annotations

import contextlib
import io
import re

import ifcopenshell
import ifcopenshell.util.schema as US

ACCEPTED = ("IFC4X3_ADD2",)   # 설치된 ifcopenshell(0.9.0)이 여는 FILE_SCHEMA 이름(대소문자 무관). IFC4X3·IFC4X3_ADD1·IFC4X3_TC1·IFC4X3_RC* 는 SchemaError
MAX_WARN_CLASSES = 10          # 클래스별 경고 줄 수 상한(넘으면 나머지를 한 줄로 합친다)
_HDR_RE = re.compile(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", re.I)
SCALED = "IfcMapConversionScaled"
LOST_RELS = ("IfcRelContainedInSpatialStructure", "IfcRelAggregates")   # 대상이 소속을 잃는 관계


def header_schema(data: bytes) -> str | None:
    """STEP 머리글의 FILE_SCHEMA 첫 이름(대문자). 머리글은 맨 앞에 있어 앞 4096바이트만 본다. 없으면 None."""
    m = _HDR_RE.search(data[:4096])
    return m.group(1).decode("latin-1").upper() if m else None


def is_x3_family(name: str | None) -> bool:
    """IFC4X1·IFC4X2·IFC4X3(과 그 부록 이름) 모두: IFC4 가 아닌 IFC4X 계열 이름."""
    return bool(name) and name.startswith("IFC4X")


def supported(name: str | None) -> bool:
    return name in ACCEPTED


def _refs(e) -> list:
    """개체 e 가 직접 가리키는 개체들(목록·집합 안의 것 포함, 값 형식 래퍼는 뺀다)."""
    out = []
    stack = list(e.get_info(include_identifier=False, recursive=False).values())
    while stack:
        v = stack.pop()
        if isinstance(v, ifcopenshell.entity_instance):
            if v.id():
                out.append(v)
        elif isinstance(v, (tuple, list)):
            stack.extend(v)
    return out


def _step_real(v) -> str:
    if v is None:
        return "$"
    s = repr(float(v))
    if "e" in s or "E" in s:
        mant, _, exp = s.upper().partition("E")
        s = (mant if "." in mant else mant + ".") + "E" + exp
    return s if ("." in s or "E" in s) else s + "."


def _bad_ids(src, known4: set, scaled_ids: set) -> tuple[set, set]:
    """(IFC4 로 올릴 수 없는 개체 번호, 그 가운데 IFC4 에 클래스가 없는 것의 번호).
    관계가 아닌 개체는 버려지는 개체를 하나라도 가리키면 버려진다(재귀 없는 깊이 우선 탐색, 되돌아오는 참조는 무시). 관계는 여기서 정하지 않는다."""
    direct = {e.id() for e in src if e.is_a() not in known4 and e.id() not in scaled_ids}
    bad: dict = {}
    for root in src:
        if root.id() in bad:
            continue
        frames = [[root, None, 0]]   # [개체, 자식 목록, 다음 자식 위치]
        onpath = {root.id()}
        while frames:
            fr = frames[-1]
            e = fr[0]
            eid = e.id()
            if fr[1] is None:
                if eid in direct:
                    bad[eid] = True
                elif eid in scaled_ids or e.is_a("IfcRelationship"):
                    bad[eid] = False
                else:
                    fr[1] = [k for k in _refs(e) if k.id() not in scaled_ids]
                if eid in bad:
                    frames.pop()
                    onpath.discard(eid)
                    continue
            kids = fr[1]
            descended = False
            while fr[2] < len(kids):
                k = kids[fr[2]]
                fr[2] += 1
                if k.id() in bad or k.id() in onpath:
                    continue
                frames.append([k, None, 0])
                onpath.add(k.id())
                descended = True
                break
            if descended:
                continue
            bad[eid] = any(bad.get(k.id(), False) for k in kids)
            frames.pop()
            onpath.discard(eid)
    return {k for k, v in bad.items() if v}, direct


def to_ifc4(src: ifcopenshell.file) -> tuple[bytes, list]:
    """IFC4X3 파일 -> (IFC4 STEP 바이트, 경고 목록). src 는 바꾸지 않는다(문자열로 복사해 작업한다).
    `IfcMapConversionScaled` 줄은 낮춘 바이트에 문자열 그대로 더한다(그래서 개체 파일이 아니라 바이트를 돌려준다)."""
    work = ifcopenshell.file.from_string(src.to_string())
    known4 = {d.name() for d in ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC4").declarations() if hasattr(d, "all_attributes")}
    scaled = list(work.by_type(SCALED))
    scaled_ids = {e.id() for e in scaled}
    scaled_rows = [[e[i] for i in range(len(e))] for e in scaled]   # 개체 파일이 바뀌기 전에 속성을 읽어 둔다
    bad, direct = _bad_ids(work, known4, scaled_ids)

    # 관계 정리: 버려지는 개체를 가리키는 대상은 목록에서 빼고, 필수 쪽(단일 참조)이 버려지거나 대상 목록이 비면 관계를 버린다
    lost: dict = {}   # 관계 클래스 -> 소속을 잃은 개체 수
    dropped_rels: set = set()
    gone = bad | scaled_ids
    for rel in work.by_type("IfcRelationship"):
        if rel.id() in direct:
            continue
        gone_single = emptied = False
        survivors = 0
        for i in range(len(rel)):
            v = rel[i]
            if isinstance(v, ifcopenshell.entity_instance):
                if v.id() in gone:
                    gone_single = True
            elif isinstance(v, tuple) and v and all(isinstance(x, ifcopenshell.entity_instance) for x in v):
                keep = tuple(x for x in v if x.id() not in gone)
                if len(keep) != len(v):
                    if keep:
                        rel[i] = keep
                    else:
                        emptied = True
                survivors += len(keep)
        if gone_single or emptied:
            dropped_rels.add(rel.id())
            if gone_single and survivors and any(rel.is_a(c) for c in LOST_RELS):
                lost[rel.is_a()] = lost.get(rel.is_a(), 0) + survivors
    skip = bad | dropped_rels | scaled_ids
    # 고아 정리: 버려지는 개체만 쓰던 하위 개체(그 제품의 표현·배치 등)는 함께 버린다(제품 없는 표현은 IFC4 규칙 위반이다). 버려지는 쪽에서 아래로 내려가며 본다
    todo = [work.by_id(i) for i in sorted(skip - scaled_ids)]   # IfcMapConversionScaled 의 좌표계는 줄을 다시 쓰려고 남긴다
    while todo:
        e = todo.pop()
        if e.is_a("IfcRelationship"):
            continue   # 관계가 가리키는 대상은 관계가 없어져도 제품 자신이다(소속만 잃는다)
        for c in _refs(e):
            if c.id() in skip:
                continue
            inv = work.get_inverse(c)
            if inv and all(x.id() in skip for x in inv):
                skip.add(c.id())
                todo.append(c)

    out = ifcopenshell.file(schema="IFC4")
    m = US.Migrator()
    m.preprocess(work, out)
    failed: dict = {}
    for e in work:
        if e.id() in skip:
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):   # 이전기의 진단 출력은 손실이 아니다
                m.migrate(e, out)
        except Exception:   # 클래스는 IFC4 에 있지만 값·열거가 맞지 않는 개체: 건너뛰고 경고한다
            failed[e.is_a()] = failed.get(e.is_a(), 0) + 1
    recorded = set(m.migrated_ids.values())
    for x in [x for x in out if x.id() not in recorded]:   # 올리다 만 개체(속성을 채우다 실패한 것)를 치운다: 완성된 개체는 이를 가리키지 않는다
        out.remove(x)
    warns = _warnings(work, bad, direct, lost, failed)
    lines, skipped_scaled = _scaled_lines(out, m, scaled_rows)
    if skipped_scaled:
        warns.append(f"IfcMapConversionScaled {skipped_scaled}개는 좌표계를 IFC4 로 올리지 못해 건너뛰었다")
    text = out.to_string()
    if lines:
        head, sep, tail = text.rpartition("ENDSEC;")   # 자료 구역 끝에 줄을 더한다
        text = head + "\n".join(lines) + "\n" + sep + tail
    return text.encode("utf-8"), warns


def _scaled_lines(out, m, rows) -> tuple[list, int]:
    """IfcMapConversionScaled -> 낮춘 파일 번호로 다시 쓴 STEP 줄(IFC4 스키마는 이 개체를 모른다: 열 때 버려지고 scan_scaled 가 읽는다)."""
    nid = max((x.id() for x in out), default=0)
    lines, skipped = [], 0
    for vals in rows:
        src, tgt = vals[0], vals[1]
        ns = m.migrated_ids.get(src.id()) if isinstance(src, ifcopenshell.entity_instance) else None
        nt = m.migrated_ids.get(tgt.id()) if isinstance(tgt, ifcopenshell.entity_instance) else None
        if nt is None:
            skipped += 1
            continue
        nid += 1
        toks = [f"#{ns}" if ns is not None else "$", f"#{nt}", *(_step_real(v) for v in vals[2:])]
        lines.append(f"#{nid}=IFCMAPCONVERSIONSCALED({','.join(toks)});")
    return lines, skipped


def _warnings(work, bad: set, direct: set, lost: dict, failed: dict) -> list[str]:
    n_direct: dict = {}
    n_dep: dict = {}
    n_other: dict = {}
    for i in sorted(bad):
        e = work.by_id(i)
        c = e.is_a()
        if i in direct:
            n_direct[c] = n_direct.get(c, 0) + 1
        elif e.is_a("IfcRoot"):
            n_dep[c] = n_dep.get(c, 0) + 1
        else:
            n_other[c] = n_other.get(c, 0) + 1
    warns: list[str] = []

    def lines(counts: dict, fmt: str, rest_fmt: str) -> None:
        items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        for c, n in items[:MAX_WARN_CLASSES]:
            warns.append(fmt.format(c=c, n=n))
        if len(items) > MAX_WARN_CLASSES:
            tail = items[MAX_WARN_CLASSES:]
            warns.append(rest_fmt.format(k=len(tail), n=sum(n for _, n in tail)))

    lines(n_direct, "IFC4 에 없는 IFC4X3 전용 {c} {n}개를 건너뛰었다", "IFC4 에 없는 IFC4X3 전용 클래스 {k}종 {n}개를 더 건너뛰었다")
    lines(n_dep, "IFC4X3 전용 개체(정렬·선형 배치·곡선 형상 등)를 참조해 {c} {n}개를 건너뛰었다", "같은 이유로 클래스 {k}종 {n}개를 더 건너뛰었다")
    if n_other:   # 형상·배치·좌표 변환 같은 하위 개체: 개수가 많은 클래스 5종까지 이름을 적는다
        top = ", ".join(f"{c} {n}" for c, n in sorted(n_other.items(), key=lambda kv: (-kv[1], kv[0]))[:5])
        warns.append(f"IFC4X3 전용 개체를 참조하는 하위 개체 {sum(n_other.values())}개도 함께 건너뛰었다({top})")
    for c, n in sorted(lost.items()):
        warns.append(f"소속 공간 구조(도로·교량·시설 부분 등)가 IFC4 에 없어 {c} 의 대상 {n}개가 소속을 잃었다(요소는 그대로 가져온다)")
    for c, n in sorted(failed.items()):
        warns.append(f"{c} {n}개를 IFC4 로 올리지 못해 건너뛰었다(값이나 열거가 IFC4 에 없다)")
    return warns
