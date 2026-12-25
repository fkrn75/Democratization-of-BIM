# SPDX-License-Identifier: MPL-2.0
"""깨진 IFC 가리기(W2 백아홉 번째 PR, baseline.md 168절): 가져오기 전에 파일의 참조를 한 번 훑는다.

세 가지를 낸다.
- **분해 고리**(loop): 요소끼리의 집합·중첩이 고리를 이루는 파일. 형상 커널이 끝나지 않는 것이 있다(끝까지 가는 고리도 있어 확인으로 가린다).
- **참조 순환**(cycle): 속성이 가리키는 참조가 고리를 이루는 파일(자기를 가리키는 배치·곡선·값 등).
- **결함**(defects): 스키마가 정한 종류가 아닌 것을 가리키는 참조, 값이 있어야 할 자리의 빈 값, 최소 개수보다 적은 목록, 집합에 두 번 든 객체, 글이 아닌 GlobalId.

순환·결함이 있어도 코어가 읽지 않는 자리면 문제없이 받아들여진다. 반대로 읽는 자리면 RecursionError 나 ifcopenshell 의 접근 위반·스택 넘침·
0 나누기(프로세스가 죽어 잡을 수 없다)로 끝난다. 속성 이름만으로는 둘을 가를 수 없으므로, 순환·결함이 있는 파일은 **따로 띄운 프로세스에서**
가져오기·검증·해시·내보내기를 먼저 해 보고(proof) 끝까지 가는 파일만 받는다. 받은 파일의 결과는 훑기가 없을 때와 같다.
순환도 결함도 없는 파일은 이 훑기 말고는 더 드는 것이 없다.

참조 그래프에서 제품·타입 객체를 가리키는 올바른 참조는 의미 해시(ifc_model.make_norm)가 GlobalId 로 접으므로 담지 않고, 스키마상 서로 되돌아올
수 없는 클래스 사이의 참조(돌출 -> 프로파일 등)도 담지 않는다(큰 파일의 메모리). 종류가 어긋난 참조가 하나라도 있으면 그 가정이 깨지므로
모든 참조를 담아 다시 본다.
"""
from __future__ import annotations

import contextlib
import gc
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import ifcopenshell
import ifcopenshell.ifcopenshell_wrapper as W

from dobim_core.errors import DobimError

SHOWN = 6   # 결함·순환 설명에 싣는 항목 수
PROOF_ENV = "DOBIM_IMPORT_PROOF"   # 확인용 자식 프로세스 표시: 자식은 다시 자식을 띄우지 않는다
PROOF_MIN_S = 180                  # 자식이 이 시간(초)과 파일 크기 비례분 중 큰 쪽을 넘기면 끝나지 않는 파일로 본다
PROOF_BYTES_PER_S = 20_000
CHILD_ARG = "--import-proof"       # 동결본 진입점(s7-packaging/freeze)이 확인 자식을 가르는 첫 인자. PROOF_ENV 가 있을 때만 듣는 내부 신호다
STARTED = "started"                # 자식이 확인을 시작했다는 표시 파일: 없으면 파일 탓이 아니다

# 정상 내보내기가 비워 두는 필수 속성 (클래스, 속성). 그 클래스와 하위 클래스의 **빈 값**만 결함으로 세지 않는다(다른 종류를 가리키면 센다).
# 근거(Revit 의 IFC 내보내기가 이렇게 쓰고, 읽는 쪽이 빈 값을 견딘다. baseline.md 168.3):
EMPTY_OK = (
    ("IfcCurveBoundedPlane", "InnerBoundaries"),           # ifcopenshell 의 작성기(api.geometry.add_representation)도 바깥 경계만 쓴다. 코어는 읽지 않는다
    ("IfcRelSpaceBoundary", "RelatedBuildingElement"),     # 코어는 공간 경계를 읽지 않는다. remove_boundary 는 ConnectionGeometry·OwnerHistory 만 읽는다
    ("IfcSpace", "CompositionType"),                       # IFC2x3 필수·IFC4 선택. 코어는 읽지 않고 2x3 -> 4 이전기는 빈 값에 기본값을 넣는다
    ("IfcSpace", "InteriorOrExteriorSpace"),               # 위와 같다
)


@dataclass
class Scan:
    loop: str | None = None                         # 요소 분해 고리 설명(없으면 None)
    cycle: str | None = None                        # 참조 순환 경로 설명(없으면 None)
    defects: list[str] = field(default_factory=list)   # 결함 설명(앞 SHOWN 개)
    count: int = 0                                   # 결함 개수

    @property
    def suspect(self) -> bool:
        return bool(self.loop or self.cycle or self.count)

    def why(self) -> str:
        parts = []
        if self.loop:
            parts.append(f"요소 분해가 고리다({self.loop})")
        if self.cycle:
            parts.append(f"참조가 순환한다({self.cycle})")
        if self.count:
            parts.append(f"참조 결함 {self.count}개({'; '.join(self.defects[:3])})")
        return ", ".join(parts)

    def bad(self, text: str) -> None:
        self.count += 1
        if len(self.defects) < SHOWN:
            self.defects.append(text)


def _entity_names(ty, out: set) -> None:
    """속성 형(묶음·선택·형 선언 포함)이 받을 수 있는 엔티티 선언 이름을 out 에 모은다."""
    while isinstance(ty, W.aggregation_type):
        ty = ty.type_of_element()
    if isinstance(ty, W.named_type):
        ty = ty.declared_type()
    if not isinstance(ty, W.declaration):
        return
    if ty.as_entity():
        out.add(ty.name())
    elif ty.as_select_type():
        for x in ty.as_select_type().select_list():
            _entity_names(x, out)
    elif ty.as_type_declaration():
        _entity_names(ty.as_type_declaration().declared_type(), out)


class _Class:
    """한 엔티티 클래스의 훑을 속성과 상위 클래스 이름."""

    def __init__(self, schema, name: str):
        e = schema.declaration_by_name(name).as_entity()
        self.name = e.name()
        chain, x = [], e
        while x is not None:
            chain.append(x.name())
            x = x.supertype()
        self.chain = frozenset(chain)
        self.rooted = "IfcRoot" in self.chain
        self.folded = "IfcProduct" in self.chain or "IfcTypeObject" in self.chain
        derived = e.derived()
        self.attrs: list[tuple] = []   # (자리, 이름, 선택 속성인가, 받는 엔티티 이름들(값 속성이면 빈 집합), 목록의 최소 개수, 겹치면 안 되는 객체 목록인가)
        for i, a in enumerate(e.all_attributes()):
            if derived[i] or a.name() in ("OwnerHistory", "GlobalId"):
                continue
            names: set = set()
            ty = a.type_of_attribute()
            _entity_names(ty, names)
            low = ty.bound1() if isinstance(ty, W.aggregation_type) else 0
            unique = bool(names) and isinstance(ty, W.aggregation_type) and ty.type_of_aggregation_string() == "set"
            optional = a.optional() or any(c in self.chain and a.name() == n for c, n in EMPTY_OK)
            self.attrs.append((i, a.name(), optional, frozenset(names), low, unique))


def _cyclic_pairs(classes: dict) -> set:
    """(가리키는 클래스, 가리켜지는 클래스) 중 스키마상 고리가 될 수 있는 쌍: 파일에 있는 클래스들의 속성 형 그래프에서 같은 강연결 성분."""
    edges = {c: set() for c in classes}
    for c, info in classes.items():
        for _i, _n, _o, names, _low, _u in info.attrs:
            edges[c].update(d for d, di in classes.items() if not di.folded and names & di.chain)
    reach = {}
    for c in classes:
        seen: set = set()
        stack = list(edges[c])
        while stack:
            d = stack.pop()
            if d not in seen:
                seen.add(d)
                stack.extend(edges[d])
        reach[c] = seen
    return {(c, d) for c in classes for d in edges[c] if c in reach[d]}


def _walk(f, classes: dict, keep: set | None, out: Scan) -> tuple[dict, bool]:
    """참조를 훑어 결함을 out 에 적고 (번호 -> 가리키는 번호 목록, 종류가 어긋난 참조가 있었는가)를 낸다. keep=None 이면 모든 참조를 담는다."""
    graph: dict[int, list] = {}
    wrong = False
    entity = ifcopenshell.entity_instance
    by_name = {info.name: (c, info) for c, info in classes.items()}   # x.is_a() 가 내는 이름 그대로 찾는다
    for c, info in classes.items():
        attrs, rooted = info.attrs, info.rooted
        if not attrs and not rooted:
            continue
        for inst in f.by_type(c, include_subtypes=False):
            me = inst.id()
            get = inst.get_argument
            if rooted and not isinstance(get(0), str):
                out.bad(f"#{me} {info.name}.GlobalId 가 글이 아니다")
            for i, name, optional, names, low, unique in attrs:
                v = get(i)
                if v is None:
                    if not optional:
                        out.bad(f"#{me} {info.name}.{name} 이 비어 있다")
                    continue
                if type(v) is tuple:
                    if len(v) < low:
                        out.bad(f"#{me} {info.name}.{name} 목록이 {low}개보다 적다")
                    if unique and len(v) > 1 and len({x.id() if type(x) is entity and x.id() else k for k, x in enumerate(v, 1 << 62)}) < len(v):
                        out.bad(f"#{me} {info.name}.{name} 에 같은 객체가 두 번 있다")
                    if not names and v and type(v[0]) is not tuple and entity not in map(type, v):   # 좌표처럼 값만 든 목록
                        continue
                    items = v
                    if v and type(v[0]) is tuple:   # 목록의 목록(곡면 조절점 등)
                        items = [z for y in v for z in (y if type(y) is tuple else (y,))]
                elif not names and type(v) is not entity:
                    continue
                else:
                    items = (v,)
                for x in items:
                    if not isinstance(x, entity):
                        if names:
                            out.bad(f"#{me} {info.name}.{name} 이 객체 참조가 아니다")
                            wrong = True
                        continue
                    n = x.id()
                    if not n:   # 번호 없는 값 래퍼(IfcLabel 등)
                        continue
                    t = x.is_a()
                    tc, ti = by_name.get(t, (None, None))
                    if ti is None or names.isdisjoint(ti.chain):
                        out.bad(f"#{me} {info.name}.{name} 이 {t} (#{n})를 가리킨다")
                        wrong = True
                        graph.setdefault(me, []).append(n)   # 잘못 든 참조는 무엇이 따라갈지 알 수 없어 제품·타입이어도 담는다
                    elif not ti.folded and (keep is None or (c, tc) in keep):
                        graph.setdefault(me, []).append(n)
    return graph, wrong


def _find_cycle(graph: dict) -> list | None:
    """반복(재귀 아닌) 깊이 우선 탐색. 고리가 있으면 그 번호들을 낸다."""
    done: set = set()
    on: dict = {}
    for root in graph:
        if root in done:
            continue
        stack = [iter(graph[root])]
        path = [root]
        on[root] = 0
        while stack:
            for m in stack[-1]:
                if m in on:
                    return path[on[m]:]
                if m not in done and m in graph:
                    on[m] = len(path)
                    path.append(m)
                    stack.append(iter(graph[m]))
                    break
            else:
                stack.pop()
                n = path.pop()
                del on[n]
                done.add(n)
    return None


def _refuse(why: str, ex: BaseException | None = None):
    raise DobimError("IMPORT_INVALID", f"IFC 를 읽을 수 없다: {why}", path="/source", hint="파일이 깨졌다: 만든 도구에서 다시 내보내세요") from ex


def gate(f, source: bytes) -> Scan:
    """연 파일 f 를 훑는다. 분해 고리·순환·결함이 있는 파일은 원본 바이트(source)로 하는 자식 프로세스 확인에 실패하면 거절한다."""
    s = scan(f)
    if s.suspect and not os.environ.get(PROOF_ENV):
        proof(source, s)
    return s


def _child_command(folder: str) -> list[str]:
    if getattr(sys, "frozen", False):   # 동결본의 sys.executable 은 dobim.exe·dobim-mcp.exe 라 -m 이 없다: 두 진입점이 CHILD_ARG 를 듣는다
        return [sys.executable, CHILD_ARG, folder]
    return [sys.executable, "-m", "dobim_core.ifc_integrity", folder]


def _cannot_start(how: str, s: Scan, ex: BaseException | None = None):
    """확인 자식이 시작도 못 했다(실행 파일이 없음, 진입점이 인자를 거절함 등). 파일이 깨졌다고 말하지 않고, 확인 없이 받지도 않는다
    (결함이 죽이는 것이면 이 프로세스가 함께 죽는다)."""
    raise DobimError("IO_ERROR", f"IFC 를 확인할 프로세스를 띄우지 못해 가져오지 않았다({how}). 이 파일은 확인이 필요하다: {s.why()}",
                     path="/source", hint="DoBIM 설치가 온전한지, 보안 프로그램이 새 프로세스를 막지 않는지 확인하세요") from ex


def proof(source: bytes, s: Scan) -> None:
    """원본을 임시 폴더에 쓰고 새 프로세스에서 가져오기·검증·해시·내보내기를 해 본다. 죽거나(0 이 아닌 종료)·시간을 넘기면 결함을 이유로 거절한다."""
    env = dict(os.environ, **{PROOF_ENV: "1", "PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PYTHONIOENCODING": "utf-8"})
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # 같은 실행 파일을 따로 도는 프로세스로 띄운다
    with tempfile.TemporaryDirectory(prefix="dobim-proof-", ignore_cleanup_errors=True) as d:
        (Path(d) / "s.ifc").write_bytes(source)
        started = Path(d) / STARTED
        try:
            r = subprocess.run(_child_command(d), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=max(PROOF_MIN_S, len(source) / PROOF_BYTES_PER_S))
        except subprocess.TimeoutExpired as ex:
            if not started.exists():
                _cannot_start("시간 안에 시작하지 않음", s, ex)
            _refuse(f"처리가 끝나지 않는다. {s.why()}", ex)
        except OSError as ex:
            _cannot_start(type(ex).__name__, s, ex)
        code = f"종료 {r.returncode & 0xffffffff:#x}"
        if not started.exists():
            _cannot_start(code, s)
    if r.returncode:
        _refuse(f"처리할 수 없다({code}). {s.why()}")


# 깨진 값을 만났을 때 코어·ifcopenshell 이 내는 예외. 이 밖의 것(메모리 부족·입출력 등)은 파일 탓으로 돌리지 않는다
_BROKEN = (AttributeError, TypeError, ValueError, KeyError, IndexError, ArithmeticError, RecursionError, RuntimeError, SystemError)


@contextlib.contextmanager
def refusing(scanned):
    """gate 앞의 단계(스키마 올리기·내리기, GlobalId 되돌리기)용: 블록이 _BROKEN 예외로 끝났는데 파일에 **확인된 결함**이 있으면
    IMPORT_INVALID 로 바꾼다. 결함이 없는 파일의 예외는 코어의 버그이므로 그대로 낸다(덮지 않는다). scanned = 훑기 결과(Scan)를 내는 함수."""
    try:
        yield
    except DobimError:
        raise
    except _BROKEN as ex:
        s = scanned()
        if not s.suspect:
            raise
        _refuse(f"{s.why()} ({type(ex).__name__})", ex)

def _decomposition(f) -> dict:
    """요소 전체 -> 요소 부분(집합·중첩). 고리가 있으면 상위를 따라 올라가는 코드가 끝나지 않는다. 공간 구조(대지·건물·층)의 고리는
    코어가 따라가지 않아 담지 않는다."""
    graph: dict[int, list] = {}
    element = lambda x: isinstance(x, ifcopenshell.entity_instance) and bool(x.id()) and x.is_a("IfcElement")
    for cls in ("IfcRelAggregates", "IfcRelNests"):
        for r in f.by_type(cls):
            a, b = r.RelatingObject, r.RelatedObjects
            if element(a) and type(b) is tuple:
                graph.setdefault(a.id(), []).extend(x.id() for x in b if element(x))
    return graph


def scan(f) -> Scan:
    """파일 f 의 참조를 훑는다. 읽기만 하고 새 엔티티를 만들지 않는다(엔티티 생성 순번이 해시에 새는 것을 막는다)."""
    schema = W.schema_by_name(f.schema_identifier)
    classes = {t.upper(): _Class(schema, t) for t in f.types()}
    out = Scan()
    collecting = gc.isenabled()
    gc.disable()   # 잠깐 만드는 튜플·래퍼가 많아 순환 수집기가 돌면 시간만 든다
    try:
        graph, wrong = _walk(f, classes, _cyclic_pairs(classes), out)
        if wrong:
            out = Scan()
            graph, _ = _walk(f, classes, None, out)
    finally:
        if collecting:
            gc.enable()
    out.cycle = _describe(f, _find_cycle(graph))
    out.loop = _describe(f, _find_cycle(_decomposition(f)))
    return out


def _describe(f, cyc: list | None) -> str | None:
    if not cyc:
        return None
    shown = " -> ".join(f"#{n} {f.by_id(n).is_a()}" for n in cyc[:SHOWN])
    return shown + (f" -> ... ({len(cyc)}개)" if len(cyc) > SHOWN else f" -> #{cyc[0]}")


def _proof_main(folder: str) -> int:
    """자식 프로세스: folder/s.ifc 를 가져와 검증·해시·내보내기까지 한다. 내부 오류가 있으면 1, 정상 거절(구조화 오류)은 0(부모가 같은 거절을 낸다)."""
    from dobim_core import dispatch
    (Path(folder) / STARTED).touch()
    env = dispatch.Env(Path(folder), "proof")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "s.ifc", "path": "p.dobim"})
        if not r["ok"]:
            return int(r["error"]["code"] == "INTERNAL")
        env.close()
        env = dispatch.Env(Path(folder), "proof")   # 새로 연 상태에서 본다
        for name, args in (("model.validate", {}), ("model.hash", {}), ("ifc.export", {"path": "out.ifc"})):
            r = dispatch.run(env, name, args, project="p.dobim")
            if not r["ok"] and r["error"]["code"] == "INTERNAL":
                return 1
        return 0
    finally:
        env.close()


if __name__ == "__main__":
    sys.exit(_proof_main(sys.argv[1]))
