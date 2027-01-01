# SPDX-License-Identifier: MPL-2.0
"""프로젝트 엔진: 의도 저장소(SQLite WAL) + IFC 쪽 상태 + 증분 그래프 + 커맨드 로그.

상태 변경의 관문은 `_apply_effect` 하나다. 커맨드는 효과(effect)를 내보내기만 하고,
효과는 [종류, 대상, 이전 값, 새 값] 이므로 실행 취소는 로그에 적힌 효과를 뒤집어 적용하는 것이다.

효과 형식 (JSON):
    ["el",   id, old_row|null, new_row|null]
    ["rel",  kind, src, dst, old(0|1), new(0|1)]
    ["pset", id, pset, prop, old|null, new|null]
    ["mat",  id, old_name|null, new_name|null]
    ["att",  id, old_blob|null, new_blob|null]    외래 부속 스냅숏(S2): 지우기 직전에 old 를 적고, 실행 취소가 new 로 되살린다
"""
from __future__ import annotations

import bisect
import decimal
import gc
import hashlib
import json
import secrets
import sqlite3
import time
import uuid
import zlib
from pathlib import Path
from typing import Any

import ifcopenshell.guid

from dobim_core import annot as AN
from dobim_core import beams as BM
from dobim_core import coords as PCO
from dobim_core import drawing as D
from dobim_core import foreign_geom as FG
from dobim_core import dopts as DO
from dobim_core import phases as PH
from dobim_core import queries as Q
from dobim_core import viewdefs as VD
from dobim_core.errors import DobimError, internal_error
from dobim_core.graph import Graph, RefGraph
from dobim_core.ifc_model import CLOSURE_FORMAT, IfcModel
from dobim_core.names import name_key
from dobim_core import kinds as K
from dobim_core.kinds import EFFECTS, ELEMENT_KINDS, PROJECTED_KINDS, REL_KINDS, layers_label
from dobim_core.registry import Command

SCHEMA_VERSION = "2"   # 2: 외래 형상 저장 캐시 테이블 foreign_mesh(ADR-0017). 1 은 그 테이블이 없을 뿐 그대로 열린다
READABLE_VERSIONS = ("1", "2")
GENESIS_OP = "ifc.import"   # 가져온 시작 상태를 담는 로그 항목(seq 0). 되돌리기 대상이 아니고 리비전(rev)에 세지 않는다
DDL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE element (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, ifc_class TEXT NOT NULL, origin TEXT NOT NULL,
  family_id TEXT, params TEXT NOT NULL, projection_hash TEXT,
  workset_id TEXT, phase_created TEXT, phase_demolished TEXT, design_option_id TEXT);
CREATE TABLE relation (kind TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL, data TEXT,
  PRIMARY KEY (kind, src, dst));
CREATE TABLE op_log (
  seq INTEGER PRIMARY KEY, txn_id TEXT NOT NULL, actor TEXT NOT NULL, base_rev INTEGER NOT NULL,
  ts TEXT NOT NULL, op TEXT NOT NULL, args TEXT NOT NULL, inverse TEXT NOT NULL);
CREATE INDEX op_log_txn ON op_log (txn_id);
CREATE TABLE foreign_base (id INTEGER PRIMARY KEY CHECK (id = 1), schema TEXT NOT NULL, size INTEGER NOT NULL,
  sha256 TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE import_spec (id TEXT PRIMARY KEY, spec_hash TEXT NOT NULL);
"""
# 외래 형상 저장 캐시(ADR-0017): 가져올 때 계산한 외래 요소의 정리 메시(foreign_geom.pack). 파생물이라 로그·리비전과 무관하고,
# cache_key(원본 sha256·ifcopenshell 판·설정·정리 규칙 판)가 지금과 다르거나 다이제스트가 맞지 않으면 쓰지 않고 다시 계산한다.
FMESH_DDL = """CREATE TABLE IF NOT EXISTS foreign_mesh (id INTEGER PRIMARY KEY CHECK (id = 1), cache_key TEXT NOT NULL,
  ids BLOB NOT NULL, counts BLOB NOT NULL, verts BLOB NOT NULL, tris BLOB NOT NULL, digest TEXT NOT NULL)"""
DDL += FMESH_DDL + ";\n"


# ---------------------------------------------------------------- 되돌린 뒤의 읽기 확인
class NeedSettle(BaseException):
    """되돌린 뒤 달라졌을 수 있는 것을 읽으려 했다(W2 백열다섯 번째 PR, baseline.md 174절). 커맨드를 버리고, 투영을 마친 뒤 처음부터 다시 실행한다.
    BaseException 이라 커맨드 안의 `except Exception` 이 삼키지 않는다. 밖으로는 나가지 않는다(Engine.read·mutate 가 받는다)."""


class _Doubted:
    """달라졌을 수 있는 요소가 있는 동안 커맨드가 보는 IfcModel. 요소 하나를 읽는 메서드는 그 요소가 해당될 때만 NeedSettle 을 올리고,
    여기에 적지 않은 이름(모델 전체를 읽는 것)은 늘 올린다: 빠뜨린 읽기는 느려질 뿐 틀리지 않는다."""

    _FREE = frozenset(("ents", "kinds", "base_mode", "base_ents", "index_ok", "openings", "site_root", "CW_MATERIALS", "tainted",
                       "detached_broken", "defs_detached", "require_authoring", "create_identity", "measure_unit_ok"))
    _ONE = {"get_psets": "_doubt_pset", "get_material": "_doubt_mat", "has_complex_material": "_doubt_mat",
            **dict.fromkeys(("set_prop", "set_material", "remove_identity", "capture_attachments", "held_psets", "check_prop_edit",
                             "check_props_removable", "foreign_voids", "foreign_typed", "has_ext_def"), "_doubt_write")}

    def __init__(self, model, eng):
        self._m, self._eng = model, eng

    def __getattr__(self, name):
        m, eng = self._m, self._eng
        if name in self._FREE:
            return getattr(m, name)
        which = self._ONE.get(name)
        if which is not None:
            doubt, fn = getattr(eng, which), getattr(m, name)

            def one(eid, *a, **kw):
                if eid in doubt:
                    raise NeedSettle
                return fn(eid, *a, **kw)

            return one
        if name in ("psets_bulk", "materials_bulk"):
            doubt, fn = eng._doubt_pset if name == "psets_bulk" else eng._doubt_mat, getattr(m, name)

            def bulk(eids):
                eids = list(eids)
                if not doubt.isdisjoint(eids):
                    raise NeedSettle
                return fn(eids)

            return bulk
        if name == "prop_map" and not eng._doubt_pset:
            return m.prop_map
        raise NeedSettle


# ---------------------------------------------------------------- 효과
def invert_effect(e: list) -> list:
    """효과를 뒤집는다. 어느 태그가 값 교환형인지는 kinds.EFFECTS 가 정한다(병합·키 계산과 같은 표).
    엔진 쪽 이름으로 한 겹 감싼다: 변이 시험(tools/run_mutants.py)이 이 이름을 바꿔치기해 되돌리기 검사의 이빨을 확인한다."""
    return K.invert_effect(e)


def invert(effects: list) -> list:
    return [invert_effect(e) for e in reversed(effects)]


def canon(obj: Any) -> str:
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except TypeError:
        # 결함 파일의 값은 사전 열쇠가 빈 값(이름 없는 속성셋·속성)과 글이 섞일 수 있어 정렬이 실패한다(W2 백열세 번째 PR, baseline.md 172절).
        # 그때만 글이 아닌 열쇠를 글로 바꿔 다시 쓴다. 섞이지 않은 값은 위에서 이전과 같은 글이 된다
        return json.dumps(_str_keys(obj), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _str_keys(obj: Any) -> Any:
    """사전 열쇠를 모두 글로 바꾼 사본. 글이 아닌 열쇠는 앞에 NUL 을 붙여 같은 모양의 글 열쇠(예: 이름이 "None" 인 속성셋)와 겹치지 않게 한다."""
    if isinstance(obj, dict):
        return {k if isinstance(k, str) else "\x00" + repr(k): _str_keys(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_str_keys(v) for v in obj]
    return obj


def log_args(model) -> str:
    """로그에 남길 인자(JSON). 생략된 선택 필드(기본값 None 이고 값도 None)는 null 로 적지 않고 뺀다: 명시적 null 은
    입력에서 거부되므로, 로그의 null 을 그대로 다시 실행하면 재생이 스키마 검사에 걸린다."""
    d = model.model_dump(mode="json")
    for name, f in type(model).model_fields.items():
        if d.get(name) is None and not f.is_required() and f.default is None:
            d.pop(name, None)
    return canon(d)


def genesis_effects(rows: list[dict], rels: list) -> list:
    """가져오기가 만든 시작 상태를 효과로 쓴다(요소 생성 + 관계 맺기). 병합이 로그만 접어서 시작 상태를 알 수 있게 하는 기록이다.
    projection_hash·spec_hash 는 IFC 쪽 판정 부산물이라 담지 않는다(origin 은 담는다: 동결 여부는 의미다)."""
    out = [["el", r["id"], None, {"kind": r["kind"], "ifc_class": r["ifc_class"], "origin": r["origin"],
                                  "family_id": r["family_id"], "params": r["params"]}]
           for r in sorted(rows, key=lambda r: (ELEMENT_KINDS[r["kind"]].order, r["id"]))]
    out += [["rel", k, s, d, 0, 1] for k, s, d in sorted(rels)]
    return out


def digest(obj: Any) -> str:
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 메모리 상태
def _wc_layers(p: dict) -> int:
    """벽의 재료 층 수(IFC 연결 우선순위는 층마다 값 하나, W2 아흔세 번째 PR). 층 구성이 없으면 1."""
    return len(p["layers"]) if p.get("layers") else 1


class State:
    """의도 저장소의 메모리 사본. 행은 불변으로 취급한다(바꿀 때는 새 dict 로 교체)."""

    def __init__(self):
        self.el: dict[str, dict] = {}
        self.out: dict[tuple, list] = {}
        self.inn: dict[tuple, list] = {}
        self.bucket: dict[tuple, list] = {}
        self.count: dict[str, int] = {}
        self.by_kind: dict[str, set] = {}
        self.origins: dict[str, int] = {}   # authored / foreign / detached 별 요소 수
        self.jt: set[tuple] = set()         # 접합 순서(관계 join_through)가 있는 쌍 (모서리를 닫는 큰 id 벽, 작은 id 벽)(W2 아흔세 번째 PR). 비어 있으면 L 조인 모서리는 작은 id 벽이 닫는다(이전과 같다)
        self.cons: set[str] = set()         # 잠금(params.lock)·균등(params.eq) 구속이 있는 치수 id(W2 서른일곱 번째 PR). 비어 있으면 구속 해석을 건너뛴다
        self.gb: set[str] = set()           # 요소 매개변수가 연결된(params.binds) 글로벌 매개변수 id(W2 서른여덟 번째 PR). 비어 있으면 연결 점검을 건너뛴다
        self.ks: set[str] = set()           # 키를 지정한 요소가 있는(params.assign) 키 일람표 id(W2 서른아홉 번째 PR). 비어 있으면 키 점검을 건너뛴다
        self.ph: set[str] = set()           # 위상 목록 행 id(W2 예순 번째 PR, VIEW-22). 비어 있으면(위상을 쓰지 않은 프로젝트) 새 요소의 위상 표시를 건너뛴다
        self.do: set[str] = set()           # 디자인 옵션 세트 목록 행 id(W2 예순두 번째 PR, VIEW-23). 비어 있으면(옵션을 쓰지 않은 프로젝트) 옵션 질의·내보내기 거르기를 건너뛴다
        self._ftv: dict[tuple, set] | None = None   # 값으로 유형 찾기 색인(W2 쉰두 번째 PR): (레시피 해시, 유형 값 표준형) -> 저작 유형 id 집합. 처음 찾을 때 만들고 그 뒤로는 apply_el 이 따라간다

    # ---- 값으로 유형 찾기(W2 쉰두 번째 PR): 유형 id 는 만든 때의 내용 주소라 값을 편집하면 id 와 값이 어긋난다. 색인은 저장된 지금 값을 본다
    @staticmethod
    def _ftv_key(row: dict | None):
        if row is None or row["kind"] != "ftype" or row.get("origin") != "authored":
            return None
        p = row["params"]
        rh = p.get("recipe_hash")
        if rh is None:
            return None
        from dobim_core.family.evaluate import canon as fam_canon   # 지연 import: 이 색인을 쓰기 전에는 family 패키지를 읽지 않는다
        return (rh, fam_canon(p["type_values"]))

    def ftypes_by_value(self, rhash: str, key: str) -> list[str]:
        """같은 레시피(해시)·같은 유형 값(표준형 key)을 지금 가진 저작 유형 id(id 순). 가져온(외래·분리) 유형은 뺀다."""
        if self._ftv is None:
            idx: dict[tuple, set] = {}
            for t in self.by_kind.get("ftype", ()):
                k = self._ftv_key(self.el[t])
                if k is not None:
                    idx.setdefault(k, set()).add(t)
            self._ftv = idx
        return sorted(self._ftv.get((rhash, key), ()))

    def apply_el(self, eid, old, new):
        kind0 = (new if new is not None else old)["kind"]
        if kind0 == "ftype" and self._ftv is not None:   # 색인을 이미 만들었으면 행이 바뀔 때마다(되돌리기·다시 열기·병합 경로도 여기를 지난다) 따라간다
            ko, kn = self._ftv_key(old), self._ftv_key(new)
            if ko != kn:   # 값·레시피·저작 여부가 그대로면 색인은 그대로다(이름만 바꾸는 편집은 비용 없음)
                if ko is not None:
                    s = self._ftv.get(ko)
                    if s is not None:
                        s.discard(eid)
                        if not s:
                            del self._ftv[ko]
                if kn is not None:
                    self._ftv.setdefault(kn, set()).add(eid)
        if kind0 == "dim":   # 치수 구속 색인(효과를 되돌리는 경로도 모두 여기를 지난다)
            if new is not None and ("lock" in new["params"] or "eq" in new["params"]):
                self.cons.add(eid)
            else:
                self.cons.discard(eid)
        elif kind0 == "gparam":   # 글로벌 매개변수 연결 색인(같은 이유로 되돌리기·다시 열기 경로도 여기를 지난다)
            if new is not None and "binds" in new["params"]:
                self.gb.add(eid)
            else:
                self.gb.discard(eid)
        elif kind0 == "keysched":   # 키 일람표 지정 색인(같은 이유로 되돌리기·다시 열기 경로도 여기를 지난다)
            if new is not None and "assign" in new["params"]:
                self.ks.add(eid)
            else:
                self.ks.discard(eid)
        elif kind0 == "phases":   # 위상 목록 색인(같은 이유로 되돌리기·다시 열기·병합 경로도 여기를 지난다)
            if new is not None:
                self.ph.add(eid)
            else:
                self.ph.discard(eid)
        elif kind0 == "doptions":   # 디자인 옵션 세트 목록 색인(같은 이유로 되돌리기·다시 열기·병합 경로도 여기를 지난다)
            if new is not None:
                self.do.add(eid)
            else:
                self.do.discard(eid)
        if old is not None:
            self.origins[old["origin"]] -= 1
        if new is not None:
            self.origins[new["origin"]] = self.origins.get(new["origin"], 0) + 1
        if old is None:
            kind = new["kind"]
            bisect.insort(self.bucket.setdefault((kind, Q.bucket_of(eid)), []), eid)
            self.count[kind] = self.count.get(kind, 0) + 1
            self.by_kind.setdefault(kind, set()).add(eid)
            self.el[eid] = new
        elif new is None:
            kind = old["kind"]
            lst = self.bucket[(kind, Q.bucket_of(eid))]
            del lst[bisect.bisect_left(lst, eid)]
            self.count[kind] -= 1
            self.by_kind[kind].discard(eid)
            del self.el[eid]
        else:
            self.el[eid] = new

    def apply_rel(self, kind, src, dst, present):
        if kind == "join_through":   # 접합 순서 색인(되돌리기·다시 열기·병합 경로도 여기를 지난다)
            if present:
                self.jt.add((src, dst))
            else:
                self.jt.discard((src, dst))
        for table, key, other in ((self.out, (kind, src), dst), (self.inn, (kind, dst), src)):
            lst = table.setdefault(key, [])
            i = bisect.bisect_left(lst, other)
            if present:
                if i == len(lst) or lst[i] != other:
                    lst.insert(i, other)
            elif i < len(lst) and lst[i] == other:
                del lst[i]

    def relations(self):
        return sorted((k, s, d) for (k, s), dsts in self.out.items() for d in dsts)


class _Inputs:
    """그래프 입력의 로더. 키별로 불변 값(튜플·행)을 돌려준다."""

    ROW_WARM_MIN = 64   # 일람표 행 입력을 일괄로 읽을 최소 요소 수. 이보다 적으면 요소마다 읽는 쪽이 빠르다

    def __init__(self, eng: "Engine", graph=None):
        self.eng = eng
        self.graph = graph   # 증분 그래프(엔진의 것)일 때만 일괄로 읽은 입력을 노드로 심는다. 캐시 없는 기준 그래프(RefGraph)용 로더는 None 이다

    def warm_rows(self, kind: str) -> None:
        """일람표 행(문·벽)이 읽는 요소별 입력 ("pset", id)·("mat", id) 을 한 번에 읽어 그래프 노드로 심는다(첫 변경 명령의 T0 비용: 요소마다
        속성셋·재료를 읽던 것을 속성·재료 관계를 한 번 훑는 것으로). 심는 값은 load 가 그 순간 줬을 값과 같고(IfcModel.psets_bulk·materials_bulk),
        노드가 이미 있는 요소는 건드리지 않는다. 심은 뒤의 갱신은 요소별로 만든 노드와 똑같이 효과(kinds.EFFECTS)가 ("pset", id) 를 touch 해서 맡는다."""
        g = self.graph
        if g is None:
            return
        st = self.eng.st
        nodes = g.nodes
        ps_miss, mat_miss = [], []
        for b in range(Q.NB):
            for e in st.bucket.get((kind, b), ()):
                if ("pset", e) not in nodes:
                    ps_miss.append(e)
                if ("mat", e) not in nodes:
                    mat_miss.append(e)
        ifc = self.eng.ifc
        if len(ps_miss) >= self.ROW_WARM_MIN:
            g.seed_many((("pset", e), v) for e, v in ifc.psets_bulk(ps_miss).items())
        if len(mat_miss) >= self.ROW_WARM_MIN:
            g.seed_many((("mat", e), v) for e, v in ifc.materials_bulk(mat_miss).items())

    def load(self, key):
        st = self.eng.st
        t = key[0]
        if t == "rowwarm":   # 일람표 행 입력 일괄 읽기 알림(한 번만 읽힌다). 값은 늘 0 이고 바뀌지 않는다: 읽히는 순간에 요소별 입력을 심는 것이 일이다
            self.warm_rows(key[1])
            return 0
        if t == "el":
            return st.el.get(key[1])
        if t == "bucket":
            return tuple(st.bucket.get((key[1], key[2]), ()))
        if t == "count":
            return st.count.get(key[1], 0)
        if t == "rel_out":
            return tuple(st.out.get((key[1], key[2]), ()))
        if t == "rel_in":
            return tuple(st.inn.get((key[1], key[2]), ()))
        if t == "thru_any":   # 접합 순서(join_through)가 하나라도 있는가: 없으면 L 조인 모서리 규칙은 이전 그대로(작은 id 벽이 닫는다). 이 입력이 바뀌는 경우는 kinds.EFFECTS 가 정한다
            return bool(st.jt)
        if t == "xcut_finsts":   # 함께 자르는 벽이 있는 인스턴스(25단계)
            return tuple(sorted(f for f in st.by_kind.get("finst", ()) if "also_cuts" in st.el[f]["params"]))
        if t == "tied_walls":   # 상단 구속 벽(24단계): 이 입력이 바뀌는 경우는 kinds._keys_el 이 정한다
            return tuple(sorted(w for w in st.by_kind.get("wall", ()) if "top_level" in st.el[w]["params"]))
        if t == "arc_walls":   # 곡선(원호) 벽(W2 ARC-04) id 집합: 비어 있으면 조인·도면 계산은 직선 벽 경로 그대로다
            return frozenset(w for w in st.by_kind.get("wall", ()) if "arc" in st.el[w]["params"])
        ifc = self.eng._ifc if t in ("fgeom", "fopen") else self.eng.ifc   # 외래 형상은 되돌리기가 바꾸지 않는다
        if t == "pset":
            return ifc.get_psets(key[1]) if key[1] in ifc.ents else {}
        if t == "phasing":   # 위상 속성이 있는 요소의 표(W2 예순 번째 PR, VIEW-22): 위상 속성을 쓰는 효과(kinds.EFFECTS)가 있을 때만 바뀐다
            return ifc.prop_map(PH.PSET, (PH.P_CREATED, PH.P_DEMOLISHED))
        if t == "dopts":   # 옵션 속성이 있는 요소의 표(W2 예순두 번째 PR, VIEW-23): 옵션 속성을 쓰는 효과(kinds.EFFECTS)가 있을 때만 바뀐다. 옵션 세트가 없으면 읽는 질의가 없다
            return ifc.prop_map(DO.PSET, (DO.P_SET, DO.P_OPTION))
        if t == "mat":
            return ifc.get_material(key[1]) if key[1] in ifc.ents else None
        if t == "fgeom":   # 외래 요소의 IFC 형상(1단계 외래 도면 경로). 외래 형상은 바뀌지 않아 이 입력을 건드리는 효과는 없다(kinds._keys_el)
            if self.eng.has_base and getattr(ifc, FG._STORE, None) is None:
                self.eng.fmesh_prepare()   # 첫 형상 요청: 저장 캐시를 붙이거나, 없으면 전체를 계산해 붙이고 저장해 둔다(ADR-0017)
            return FG.load(ifc, st.el.get(key[1]), key[1], lambda: sorted(st.by_kind.get("foreign", ())))   # 첫 요청 때 외래 전체를 미리 계산(4차)
        if t == "fopen":   # 외래 문·창의 여닫이 방식·배치(외래 도면 3차). fgeom 과 같이 바뀌지 않는 입력이다
            return FG.opening(ifc, st.el.get(key[1]), key[1])
        raise KeyError(key)


class Ctx:
    """커맨드가 보는 실행 문맥. 읽기는 메모리 상태, 쓰기는 효과 내보내기뿐이다."""

    def __init__(self, eng: "Engine", seq: int, actor: str, dry_run: bool):
        self.eng = eng
        self.seq = seq
        self.actor = actor
        self.dry_run = dry_run
        self.effects: list = []
        self.warnings: list[str] = []
        self._n = 0
        self._issued: set[str] = set()   # 이번 실행이 내준 id(아직 효과로 내보내기 전인 것도 겹치지 않게)
        self.stack_ok = False   # 스택 벽 커맨드가 부분 벽을 직접 다룰 때만 True(W2 일곱 번째 PR)

    # ---- 읽기
    def fresh(self) -> RefGraph:
        """캐시 없는 기준 그래프. 지금 메모리 상태를 바로 읽으므로(같은 배치에서 앞 커맨드의 효과도 보인다) 변경 커맨드가
        검증용으로 파생값을 계산할 때 쓴다. 증분 그래프는 배치가 끝나야 갱신되어 낡은 값을 줄 수 있다."""
        return RefGraph(_Inputs(self.eng))

    @property
    def st(self) -> State:
        return self.eng.st

    @property
    def g(self):
        return self.eng.g

    def row(self, eid: str, kind: str | None = None) -> dict:
        r = self.eng.st.el.get(eid)
        if r is None or (kind is not None and r["kind"] != kind):
            raise DobimError("NOT_FOUND", f"{kind or '요소'} 를 찾을 수 없다: {eid}", path="/id")
        return r

    def authored(self, eid: str, kind: str | None = None, *, what: str = "형상") -> dict:
        """저작 요소만 돌려준다. 외래(foreign)·분리됨(detached) 요소의 형상·배치·재료·삭제는 거절한다(ADR-0005): IFC 가 형상의 정본이고
        코어는 그 형상을 다시 쓰지 않는다. 속성(pset.set/delete)만 편집할 수 있다."""
        r = self.eng.st.el.get(eid)
        if r is not None:
            self._frozen_check(eid, r, what)
            if (r["kind"] == "wall" and "stack" in r["params"] and not self.stack_ok
                    and not (what in STACK_PART_OK or what.startswith(("태그 대상", "치수 대상")))):
                raise DobimError("CONSTRAINT", f"스택 벽의 부분 벽이라 {what}을 바꿀 수 없다: {eid}", path="/id",
                                 hint="부분 벽은 스택 벽 커맨드(stackwall.set, 스택 벽 element.delete)로 고친다. 조인·문·창·벽 개구는 놓을 수 있다")
            if r["kind"] == "beam" and "bsys" in r["params"] and not self.stack_ok and not what.startswith(("태그 대상", "치수 대상")):   # 보 시스템의 자식 보(W2 스물네 번째 PR)
                raise DobimError("CONSTRAINT", f"보 시스템의 자식 보라 {what}을 바꿀 수 없다: {eid}", path="/id",
                                 hint="자식 보는 보 시스템 커맨드(beamsys.set·move, 시스템 element.delete)로 고친다. 따로 고치려면 beamsys.ungroup 으로 시스템을 풀어 보통 보로 만든다")
            if r["kind"] == "beam" and "truss" in r["params"] and not self.stack_ok and not what.startswith(("태그 대상", "치수 대상")):   # 트러스의 자식 부재(W2 스물다섯 번째 PR)
                raise DobimError("CONSTRAINT", f"트러스의 자식 부재라 {what}을 바꿀 수 없다: {eid}", path="/id",
                                 hint="자식 부재는 트러스 커맨드(truss.set·move, 트러스 element.delete)로 고친다")
        return self.row(eid, kind)

    @staticmethod
    def _frozen_check(eid: str, row: dict, what: str = "형상") -> None:
        """저작 확인의 단일 관문. 커맨드가 부르는 authored() 와, 효과를 내보내는 쓰기(put_el·rel·set_material)가 같은 검사를 거친다:
        커맨드 하나가 확인을 빠뜨려도(S4 의 family.place, S8 의 merge.apply 가 그랬다) 동결된 요소는 바뀌지 않는다."""
        if row["origin"] != "authored":
            why = "분리됨(외부 도구가 형상을 바꿔 동결됐다)" if row["origin"] == "detached" else "외래 요소(IFC 가 정본이다)"
            raise DobimError("ELEMENT_FROZEN", f"{why}라 {what}을 바꿀 수 없다: {eid}", path="/id",
                             hint="속성은 pset.set / pset.delete 로 편집할 수 있다. 형상은 원본 도구에서 고쳐 다시 가져오세요")

    def rels_out(self, kind, src) -> list:
        return list(self.eng.st.out.get((kind, src), ()))

    def rels_in(self, kind, dst) -> list:
        return list(self.eng.st.inn.get((kind, dst), ()))

    def _in_ifc(self, eid) -> bool:
        """IFC 신원이 있어야 하는 요소인가(뷰 같은 비 IFC 요소가 아닌가). ents 에 있는지가 아니라 종류로 판단한다:
        있어야 할 신원이 없는 것은 숨기지 말고 오류로 드러나야 한다."""
        row = self.eng.st.el.get(eid)
        return row is None or row["kind"] not in Q.NON_IFC_KINDS

    def psets(self, eid) -> dict:
        row = self.eng.st.el.get(eid)
        if row is not None and row["kind"] == "opening":   # 독립 개구(W2 아홉 번째 PR): 속성은 의도(params.psets)에 두고 IFC 는 IfcOpeningElement 부속에 투영한다
            return {ps: dict(props) for ps, props in (row["params"].get("psets") or {}).items()}
        return self.eng.ifc.get_psets(eid) if self._in_ifc(eid) else {}

    def material(self, eid):
        row = self.eng.st.el.get(eid)
        if row is not None and row["kind"] in ("wall", "slab", "roof") and "layers" in row["params"]:
            return layers_label(row["params"]["layers"])   # 층 구성이 재료를 정한다(투영 여부와 무관). 지붕 층 구성은 W2 여덟 번째 PR
        if row is not None and row["kind"] == "beam" and "material" in row["params"]:
            return row["params"]["material"]   # 보 유형의 구조 재료(W2 열여덟 번째 PR)가 재료를 정한다(IFC4 는 IfcMaterialProfileSetUsage)
        return self.eng.ifc.get_material(eid) if self._in_ifc(eid) else None

    def layered(self, eid) -> bool:
        """층 구성(재료·두께 목록)을 가진 벽·슬래브·지붕, 또는 구조 재료가 있는 보(W2 열여덟 번째 PR)인가. 이런 요소의 재료는
        wall.layers·slab.layers·roof.layers·beamtype.set material 이 정한다."""
        row = self.eng.st.el.get(eid)
        return row is not None and (row["kind"] in ("wall", "slab", "roof") and "layers" in row["params"]
                                    or row["kind"] == "beam" and "material" in row["params"])

    def det_id(self, label: str) -> str:
        """라벨에서 결정적으로 얻는 GlobalId(같은 프로젝트·같은 라벨이면 같은 값). 내용 주소 id 에 쓴다."""
        return ifcopenshell.guid.compress(uuid.uuid5(uuid.UUID(self.eng.project_guid_uuid), label).hex)

    def complex_material(self, eid) -> bool:
        return self.eng.has_base and self._in_ifc(eid) and self.eng.ifc.has_complex_material(eid)

    def foreign_voids(self, eid) -> list:
        return self.eng.ifc.foreign_voids(eid) if self.eng.has_base else []

    def foreign_typed(self, eid) -> list:
        return self.eng.ifc.foreign_typed(eid) if self.eng.has_base else []

    def new_id(self, kind: str) -> str:
        """결정적 GlobalId. 같은 프로젝트에서 같은 순번이면 같은 값이 나온다.
        이미 있는 요소의 id 나 이번 실행이 이미 내준 id 와 겹치면 순번(n)을 올려 다음 후보를 쓴다(결정적 탐색).
        충돌이 없는 평소에는 첫 후보를 그대로 쓰므로 기존 id(골든 해시)는 바뀌지 않는다. 병합이 상대의 자동 id 요소를 들여온 뒤에도
        우리 다음 자동 id 가 그와 겹쳐 계속 CONSTRAINT 가 나는 일을 막는다. 탐색 결과는 현재 상태에만 의존하므로 재생에 영향이 없다
        (재생은 로그에 적힌 id 를 쓰고 new_id 를 부르지 않는다)."""
        base = uuid.UUID(self.eng.project_guid_uuid)
        while True:
            self._n += 1
            gid = ifcopenshell.guid.compress(uuid.uuid5(base, f"{kind}:{self.seq}:{self._n}").hex)
            if gid not in self.eng.st.el and gid not in self._issued:
                self._issued.add(gid)
                return gid

    # ---- 쓰기 (효과)
    def emit(self, eff: list) -> None:
        self.eng._apply_effect(eff, persist=not self.dry_run)
        self.effects.append(eff)

    def put_el(self, eid: str, new: dict | None) -> None:
        old = self.eng.st.el.get(eid)
        if old == new:
            return
        # 동결된 요소는 바꾸거나 지울 수 없고, 저작이 아닌 요소는 커맨드로 만들 수 없다(외래·분리 요소는 가져오기만 만든다)
        for r in (old, new):
            if r is not None:
                self._frozen_check(eid, r, "형상·삭제" if r is old else "생성")
        self.emit(["el", eid, old, new])

    def rel(self, kind: str, src: str, dst: str, present: bool) -> bool:
        cur = dst in self.eng.st.out.get((kind, src), ())
        if cur == present:
            return False
        if present:   # 관계를 새로 맺을 때 동결된 요소가 끼면 거절한다(끊는 것은 허용: 저작 문을 지우면 분리된 호스트와의 관계도 끊긴다)
            rk = REL_KINDS.get(kind)
            for end, eid in (("src", src), ("dst", dst)):
                row = self.eng.st.el.get(eid)
                if rk is not None and end in rk.guard and row is not None:
                    self._frozen_check(eid, row, f"관계 {kind} 의 연결")
        self.emit(["rel", kind, src, dst, int(cur), int(present)])
        return True

    def set_prop(self, eid: str, pset: str, prop: str, value) -> bool:
        row = self.eng.st.el.get(eid)
        if row is not None and row["kind"] == "opening":   # 독립 개구(W2 아홉 번째 PR, 실사용 결함 6): 의도 행(params.psets)을 고친다(실행 취소·왕복은 행이 맡는다)
            from dobim_core.ifc_model import check_value
            if value is not None:
                check_value(value)
            ps = {k: dict(v) for k, v in (row["params"].get("psets") or {}).items()}
            cur = ps.get(pset, {}).get(prop)
            if cur == value and type(cur) is type(value):
                return False
            if value is None:
                ps.get(pset, {}).pop(prop, None)
                if pset in ps and not ps[pset]:
                    ps.pop(pset)
            else:
                ps.setdefault(pset, {})[prop] = value
            p = dict(row["params"])
            if ps:
                p["psets"] = {k: dict(sorted(v.items())) for k, v in sorted(ps.items())}
            else:
                p.pop("psets", None)
            self.put_el(eid, dict(row, params=p))
            return True
        if not self._in_ifc(eid):
            raise DobimError("CONSTRAINT", f"속성을 가질 수 없는 요소다: {eid}", path="/id")
        old = self.eng.ifc.get_psets(eid).get(pset, {}).get(prop)
        if old == value and type(old) is type(value):
            return False
        if value is not None:
            from dobim_core.ifc_model import check_value
            check_value(value)
        self.eng.ifc.check_prop_edit(eid, pset, prop, value)   # 라이브러리가 처리하지 못하는 조합은 IFC 를 건드리기 전에 거절한다
        self.emit(["pset", eid, pset, prop, old, value])
        return True

    def family_prop(self, eid: str, pset: str, prop: str, value) -> bool:
        """패밀리 레시피가 평가한 속성 값을 쓴다(W2 쉰아홉 번째 PR). 레시피가 면적(mm2)·체적(mm3) 매개변수를 그대로 가리키는 속성이면 내부 값(mm²·mm³)을
        프로젝트 단위(m²·m³)로 환산해 싣는다: IFC 에는 IfcAreaMeasure·IfcVolumeMeasure 로 실린다(형식은 효과를 적용할 때 정한다: Engine.prop_measure).
        그 밖의 속성·단위가 맞지 않는 프로젝트는 set_prop 과 같다."""
        k = self.eng.prop_kind(eid, pset, prop)
        if k is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(decimal.Decimal(repr(value)).scaleb(-6 if k == "area" else -9))   # 십진 이동이라 부동소수 잡음이 없다(1800000.0 -> 1.8)
        return self.set_prop(eid, pset, prop, value)

    def set_material(self, eid: str, name) -> bool:
        if not self._in_ifc(eid):
            if name is None:
                return False
            raise DobimError("CONSTRAINT", f"재료를 가질 수 없는 요소다: {eid}", path="/id")
        if self.layered(eid):   # 재료는 층 구성이 정한다: 같은 이름표를 다시 주는 것(분할로 복사)·떼는 것(삭제 정리)은 할 일이 없고, 다른 재료는 거절한다
            if name is not None and name != self.material(eid):
                if self.row(eid)["kind"] == "beam":
                    raise DobimError("CONSTRAINT", f"구조 재료가 있는 보의 재료는 보 유형이 정한다: {eid}", path="/id",
                                     hint="beamtype.set 의 material 로 바꾸거나 beam.type.set 으로 유형을 바꾸세요")
                raise DobimError("CONSTRAINT", f"층 구성이 있는 요소의 재료는 층 구성이 정한다: {eid}", path="/id", hint="wall.layers·slab.layers 로 층을 바꾸세요")
            return False
        old = self.eng.ifc.get_material(eid)
        if old == name:
            return False
        self._frozen_check(eid, self.row(eid), "재료")   # 재료는 형상과 같이 동결된다(속성셋만 편집할 수 있다)
        self.emit(["mat", eid, old, name])
        return True

    def held_psets(self, eid: str) -> list:
        """지울 때 속성을 비우지 않고 두는 속성셋 이름(IfcModel.held_psets). 가져온 것이 없는 프로젝트는 단일 값을 홀로 쓰는 속성셋만 있어 없다.
        타입 객체는 속성셋을 지정 관계 없이 직접 가져 이 길로 되살릴 수 없다: 값이 여럿인 속성이 있으면 아무것도 바꾸기 전에 거절한다."""
        row = self.eng.st.el.get(eid)
        if not self.eng.has_base or not self._in_ifc(eid) or (row is not None and row["kind"] == "opening"):
            return []
        if self.eng.ifc.ents[eid].is_a("IfcTypeObject"):
            self.eng.ifc.check_props_removable(eid)
        return self.eng.ifc.held_psets(eid)

    def attach(self, eid: str, held: list = ()) -> None:
        """지울 요소의 외래 부속을 스냅숏 효과로 남긴다(외래 기반 프로젝트만). 없으면 아무것도 하지 않는다.
        held 가 있으면 되돌릴 때 투영을 다시 만들라는 표시를 함께 남긴다(IfcModel.restore_attachments)."""
        if not self.eng.has_base or not self._in_ifc(eid):   # 뷰·치수·태그 같은 비 IFC 요소는 IFC 신원이 없어 부속도 없다(종류 레지스트리로 판단)
            return
        blob = self.eng.ifc.capture_attachments(eid)
        if held:
            blob = dict(blob or {}, held=True)
        if blob:
            self.emit(["att", eid, blob, None])

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def external_def(self, eid: str) -> bool:
        """가져온 파일에 이 id 의 뷰·주석 정의가 외부 것(되살리지 않은 것)으로 실려 있는가. 새로 만들면 그 속성을 덮어쓴다(ADR-0015)."""
        return self.eng.has_base and self.eng.ifc.has_ext_def(eid)

    # ---- 이력
    def peek_undo(self) -> str:
        if not self.eng.undo_stack:
            raise DobimError("NOTHING_TO_UNDO", "되돌릴 항목이 없다")
        return self.eng.undo_stack[-1]

    def peek_redo(self) -> str:
        if not self.eng.redo_stack:
            raise DobimError("NOTHING_TO_REDO", "다시 실행할 항목이 없다")
        return self.eng.redo_stack[-1]

    def txn_entries(self, txn: str) -> list[tuple]:
        return self.eng.txn_entries(txn)


# 스택 벽 부분 벽(W2 일곱 번째 PR)에 허용하는 저작 확인 이유: 조인·호스팅(문·창·패밀리·벽 개구·함께 자르기). 형상·삭제·복사는 스택 벽 커맨드로만
STACK_PART_OK = frozenset({"조인", "벽 자동 조인", "문 호스팅", "패밀리 인스턴스 호스팅", "벽 개구 호스트", "개구부로 함께 자르기"})


def input_keys_of(effects: list) -> set:
    """효과들이 건드리는 그래프 입력 키. `_apply_effect` 가 pending 에 넣는 키와 같아야 한다(시험이 대조한다).
    view.affected 가 요소 id 만이 아니라 버킷·개수·관계 키까지 따라가게 하려고 있다: 새 요소를 만들면 그 요소의 노드는 아직 없고,
    그 요소를 처음 읽게 될 뷰는 버킷(`wall` 목록)이나 관계(`on_level`)를 이미 읽고 있기 때문이다."""
    keys = set()
    for e in effects:
        keys |= EFFECTS[e[0]].keys(e)   # 태그별 키 계산은 kinds.EFFECTS 한 곳에 있다(att 처럼 키가 없는 태그도 거기서 정해진다)
    return keys


def affected_of(effects: list) -> dict:
    created, deleted, modified = set(), set(), set()
    for e in effects:
        if e[0] == "el":
            if e[2] is None:
                created.add(e[1])
            elif e[3] is None:
                deleted.add(e[1])
            else:
                modified.add(e[1])
        elif e[0] == "rel":
            modified.update((e[2], e[3]))
        else:
            modified.add(e[1])
    both = created & deleted  # 같은 실행 안에서 만들고 지운 요소는 흔적을 남기지 않는다
    created -= both
    deleted -= both
    modified -= created | deleted | both
    return {"created": sorted(created), "modified": sorted(modified), "deleted": sorted(deleted)}


class Engine:
    def __init__(self, path: str | Path, actor: str = "py", *, create: bool = False, guid: str | None = None,
                 busy_ms: int = 5000, synchronous: str = "NORMAL", eager_t0: bool = True, seed=None):
        self.path = str(path)
        self.actor = actor
        self.eager_t0 = eager_t0
        self.workspace = Path.cwd()
        self.timing: dict[str, float] = {}
        self._busy_ms = int(busy_ms)
        self._base_sha: str | None = None   # 외래 기반 원본의 sha256(저장 캐시 키)
        self.fmesh_source: str | None = None   # 외래 형상을 어디서 얻었나: "stored"(저장 캐시) / "computed"(이 세션에서 계산)
        self._tainted: str | None = None   # IFC 투영이 로그와 어긋났을 수 있는 이유(복구되면 None)
        self.conn = sqlite3.connect(self.path, isolation_level=None, timeout=busy_ms / 1000.0)
        self.conn.execute(f"PRAGMA busy_timeout={int(busy_ms)}")
        self.conn.execute("PRAGMA foreign_keys=OFF")
        try:
            if create:
                self._create_schema(guid, seed)
            self.conn.execute(f"PRAGMA synchronous={synchronous}")
            self._load()
        except BaseException:
            self.conn.close()   # 만들다 실패한 연결을 쥐고 있으면 호출자가 파일을 치우지 못한다(윈도)
            raise

    # ------------------------------------------------------------ 생성·열기
    @classmethod
    def create(cls, path, actor="py", guid=None, **kw) -> "Engine":
        p = Path(path)
        if p.exists():
            raise DobimError("FILE_EXISTS", f"이미 있는 파일이다: {p.name}", path="/path")
        return cls(p, actor, create=True, guid=guid, **kw)

    @classmethod
    def create_imported(cls, path, data: bytes | list, plan, actor="py", guid=None, **kw) -> "Engine":
        """외래 IFC(data)를 기반으로 새 프로젝트를 만든다. plan 은 foreign.plan_import 의 분류 결과다.
        data 를 [바이트] 목록으로 주면 넘겨받는 것으로 본다: 프로젝트에 적은 뒤 바이트와 plan 의 rows·rels 를 비운다(부른 쪽은 필요한 값을 먼저 셀 것)."""
        p = Path(path)
        if p.exists():
            raise DobimError("FILE_EXISTS", f"이미 있는 파일이다: {p.name}", path="/path")
        try:
            eng = cls(p, actor, create=True, guid=guid, seed=(data, plan), **kw)
        except BaseException:
            for suffix in ("", "-wal", "-shm", "-journal"):   # 반쯤 만든 프로젝트 파일을 남기지 않는다
                try:
                    Path(str(p) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        # 외래 형상 저장 캐시(ADR-0017): 가져올 때 한 번 계산해 담는다. 실패해도 가져오기는 그대로다(뷰가 그때 계산한다: 지금까지와 같다)
        try:
            eng.fmesh_prepare(wait=True)
        except Exception:
            eng.timing.pop("fmesh", None)
        return eng

    def _seed_import(self, data, plan) -> None:
        """생성 트랜잭션 안에서 외래 기반 원본과 분류 결과를 적는다. 가져온 상태는 프로젝트의 시작 상태(rev 0)다.
        element/relation 테이블에 풀어 두는 것과 함께, 같은 상태를 로그 seq 0 항목(GENESIS_OP)으로도 적는다: 병합은 로그만 접어 상태를
        알기 때문에(S8) 시작 상태가 로그에 없으면 가져온 프로젝트의 요소가 "출처 없는 속성"으로 보여 병합할 수 없었다.
        seq 0 항목은 리비전에 세지 않고 되돌리기 스택에도 들어가지 않는다. 같은 파일을 가져온 복사본끼리는 이 항목이 같아 공통 조상이 된다.
        element.projection_hash 는 가져오는 순간의 클로저 해시이고 이후 바뀌지 않는다(변조 판정은 가져오는 순간에만 한다)."""
        c = self.conn
        hand_over = isinstance(data, list)   # 원본 바이트와 계획의 행을 넘겨받는다(create_imported): 다 적으면 놓아, 곧 여는 IFC 와 겹쳐 메모리를 쥐지 않는다
        if hand_over:
            data = data.pop()
        c.execute("INSERT INTO meta VALUES ('closure_format', ?)", (CLOSURE_FORMAT,))
        if not plan.index_ok:   # 번호를 두 번 쓴 원본 등: 색인만 남은 역참조가 있어 validate 가 빠른 길을 쓰지 않는다
            c.execute("INSERT INTO meta VALUES ('base_index', 'stale')")
        sha = hashlib.sha256(data).hexdigest()
        eff = genesis_effects(plan.rows, plan.rels)
        c.execute("INSERT INTO op_log (seq, txn_id, actor, base_rev, ts, op, args, inverse) VALUES (0,'t0',?,0,?,?,?,?)",
                  (self.actor, time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), GENESIS_OP,
                   canon({"schema": plan.schema, "sha256": sha, "size": len(data)}), canon(invert(eff))))
        c.execute("INSERT INTO foreign_base (id, schema, size, sha256, data) VALUES (1,?,?,?,?)",
                  (plan.schema, len(data), sha, zlib.compress(data, 6)))
        c.executemany("INSERT INTO element (id, kind, ifc_class, origin, family_id, params, projection_hash) VALUES (?,?,?,?,?,?,?)",
                      [(r["id"], r["kind"], r["ifc_class"], r["origin"], r["family_id"], canon(r["params"]), r.get("projection_hash"))
                       for r in plan.rows])
        c.executemany("INSERT INTO relation (kind, src, dst) VALUES (?,?,?)", plan.rels)
        # 저작 요소의 가져올 때 투영 명세 해시: 명세가 그대로면 첫 투영에서 들어온 엔티티를 그대로 둔다(스타일 등 외래 부속 보존)
        c.executemany("INSERT INTO import_spec (id, spec_hash) VALUES (?,?)",
                      [(r["id"], r["spec_hash"]) for r in plan.rows if r.get("spec_hash")])
        if hand_over:
            plan.rows.clear()
            plan.rels.clear()

    def _create_schema(self, guid, seed=None):
        c = self.conn
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("BEGIN IMMEDIATE")
        for stmt in DDL.split(";\n"):
            if stmt.strip():
                c.execute(stmt)
        u = uuid.UUID(guid) if guid else uuid.uuid4()
        c.executemany("INSERT INTO meta VALUES (?,?)", [
            ("schema_version", SCHEMA_VERSION), ("project_uuid", str(u)),
            ("confirm_secret", secrets.token_hex(16))])
        if seed is not None:
            try:
                self._seed_import(*seed)
            except BaseException:
                c.execute("ROLLBACK")
                raise
        c.execute("COMMIT")

    def _load(self):
        """프로젝트를 읽어 메모리 상태·IFC 투영·빈 그래프를 만든다(열기·낡음 복구 때). 객체 수백만 개를 한꺼번에 만드는 동안
        순환 쓰레기 수집기가 새 객체를 계속 훑어 시간을 쓰므로(5만 요소 합성 모델 열기의 약 5%, 신원 생성이 빨라진 뒤에는 더 큰 몫) 이 동안만 멈춘다.
        끝나면(예외로 끝나도) 원래 상태로 되돌린다. 값·순서는 그대로다."""
        was = gc.isenabled()
        gc.disable()
        try:
            self._load_state()
        finally:
            if was:
                gc.enable()

    def _load_state(self):
        c = self.conn
        try:
            c.execute("BEGIN")
            meta = dict(c.execute("SELECT key, value FROM meta"))
            if meta.get("schema_version") not in READABLE_VERSIONS:
                raise DobimError("USAGE", "지원하지 않는 프로젝트 형식이다")
            self.project_guid_uuid = meta["project_uuid"]
            self.schema_version = meta["schema_version"]
            self.confirm_secret = meta["confirm_secret"]
            self.st = State()
            for eid, kind, ifc_class, origin, fam, params in c.execute(
                    "SELECT id, kind, ifc_class, origin, family_id, params FROM element ORDER BY id"):
                self.st.apply_el(eid, None, {"kind": kind, "ifc_class": ifc_class, "origin": origin,
                                             "family_id": fam, "params": json.loads(params)})
            for kind, src, dst in c.execute("SELECT kind, src, dst FROM relation"):
                self.st.apply_rel(kind, src, dst, True)
            log = c.execute("SELECT seq, txn_id, op, inverse FROM op_log ORDER BY seq").fetchall()
            base = None
            self._import_spec: dict[str, str] = {}
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='foreign_base'").fetchone():
                row = c.execute("SELECT data, sha256 FROM foreign_base WHERE id=1").fetchone()
                base = zlib.decompress(row[0]) if row else None
                self._base_sha = row[1] if row else None
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_spec'").fetchone():
                    self._import_spec = dict(c.execute("SELECT id, spec_hash FROM import_spec"))
            c.execute("COMMIT")
        except Exception:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        self.head = log[-1][0] if log else 0
        self.rejudged: list[str] = []   # 해시 형식이 바뀌어 다시 판정하며 동결된 요소 id
        self.undo_stack: list[str] = []
        self.redo_stack: list[str] = []
        # 논리 상태 번호(W2 백열두 번째 PR): 새 편집은 마지막 로그 번호, 되돌리기·다시 실행은 그 편집의 앞·뒤 상태 번호로 돌아간다
        self._state = 0
        self._txns: dict[str, list] = {}   # 트랜잭션 -> [앞 상태, 뒤 상태, 마지막으로 뒤집기 직전 리비전]
        for seq, txn, op, _ in log:
            if op != GENESIS_OP:   # 시작 상태 기록은 되돌리기 대상이 아니다
                self._note_state(op, txn, seq)
                self._note_entry(op, txn)
        self.has_base = base is not None
        self._ifc_stale = None   # 되돌리기·다시 실행·롤백 뒤 살아 있는 IFC 투영이 다시 연 것과 다를 수 있다: None | True(_mark_stale)
        self._flush_mark = -1    # 마지막 flush 가 본 리비전(변경 커맨드 안의 flush 는 head+1). 열기 뒤 flush 가 없으면 -1
        self._clean: dict[int, tuple] = {}   # 상태 번호 -> (낡지 않은 투영의 의미 해시, IFC 개체 수, 속성·재료를 직접 쓴 적이 없는 투영인가)
        self._reset_direct()
        self._verify_off = False   # 살아 있는 투영이 한 번이라도 어긋난 세션은 견주지 않고 바로 다시 만든다
        self._verified = None      # 방금 flush 가 견주며 계산한 의미 해시(ifc_hash 가 다시 계산하지 않게)
        if base is not None and meta.get("closure_format") != CLOSURE_FORMAT:
            self._rejudge_import(base)
        self.ifc = IfcModel(self.project_guid_uuid, base)
        self.ifc.index_ok = meta.get("base_index") != "stale"   # 표시가 없는(이 확인 전에 가져온) 프로젝트는 이전처럼 색인을 믿는다
        self._rebuild_ifc(log)
        self.ifc.detached_broken = self.ifc.defs_detached = False   # 로그에서 만든 것이 기준이다(다시 열기 중의 떼기는 다시 만들 이유가 아니다)
        self._seen: dict = {}      # (상태 번호, 요소) -> 그 상태에서 고치기 전의 읽기(IfcModel.read_sig)
        self._sharers: dict = {}   # 요소 -> 속성셋을 함께 쓰던 요소(좁힐 수 없으면 None)
        self._pending: set = set()
        self._dead_views: set = set()   # 지워진 뷰: 그래프에 남은 그 뷰의 노드를 다음 갱신 때 정리한다
        self._reset_projection()
        inputs = _Inputs(self)
        self.g = Graph(inputs)
        self.g.on_mark = self._spec_mark
        inputs.graph = self.g   # 일괄로 읽은 입력을 이 그래프에 심는다(_Inputs.warm_rows)

    _in_mutate = False   # 변경 커맨드(mutate) 안인가
    _guard = False       # 커맨드 함수를 실행하는 중인가: 달라졌을 수 있는 것을 읽으면 NeedSettle(_Doubted)
    _capturing = 0       # 변경 커맨드의 효과를 적용하는 중이면 앞으로 읽기를 적어 둘 수 있는 요소 수
    _doubt_any = False   # 되돌리기·다시 실행·롤백 뒤 살아 있는 투영을 아직 마치지 않았고 다시 연 것과 다를 수 있다
    _flushes = 0         # flush 횟수: dry_run·실패 롤백 도중에 투영이 있었는지 본다(복구로 다시 읽어도 이어 센다)

    def _reset_projection(self) -> None:
        """IFC 투영 장부를 처음 상태로: 다음 flush 가 모든 요소의 명세를 다시 보고 정의·벽 조인을 처음부터 맞춘다(열기·복구·다시 투영)."""
        self._proj_stamp: dict[str, int] = {}
        self._defs_cache: dict[str, tuple] = {}   # 뷰·주석 id -> (행 객체, IFC 에 적을 정의 텍스트). 행은 불변이라 같은 객체면 텍스트도 같다
        self._wc_memo: dict[tuple, tuple] = {}   # 벽 조인 (작은 id, 큰 id) -> (작은 벽 행, 큰 벽 행, 연결 끝 종류 또는 None). 행은 불변이라 같은 객체면 결과도 같다(W2 아흔두 번째 PR)
        self._wc_res: dict | None = None   # 마지막으로 맞춘 벽 조인 표(wallconn_map 과 같은 꼴). None = 아직 전체를 계산하지 않았다(열기·복구 뒤 첫 flush 는 전체를 계산한다, W2 아흔네 번째 PR)
        self._wc_dirty: set = set()   # 마지막 flush 뒤 행이 바뀐(만들어지거나 지워진 것 포함) 벽 id
        self._wc_touch: set = set()   # 마지막 flush 뒤 조인(joins)·접합 순서(join_through) 관계가 바뀐 쌍 (작은 id 쪽 src, 큰 id 쪽 dst)
        self._wc_mode = "none"   # 마지막 flush 의 벽 조인 연결 맞추기 방식: none(벽 없음)·full(전체 계산)·delta(바뀐 벽·쌍만): 시험이 증분 길을 탔는지 본다
        # flush 의 요소별 IFC 명세 질의를 바뀐 요소로 좁히는 장부(W2 아흔다섯 번째 PR, baseline.md 154절).
        # _spec_dirty: 그래프가 "확인 필요"로 표시한 ifc_spec 노드의 요소 id(on_mark 훅이 쌓는다) — 명세 값이 달라질 수 있는 요소는 이 안에만 있다.
        # _spec_todo: 요소 효과(만듦·지움·행 변경)가 건드렸거나 투영 스탬프를 지운 요소 — 그래프 표시와 무관하게 투영 여부를 다시 봐야 하는 요소.
        # _spec_full: 열기·복구 뒤 첫 flush 는 전체를 훑는다(스탬프 표가 비어 있고 어떤 요소가 투영 대상인지 장부가 모른다)
        self._spec_dirty: set = set()
        self._spec_todo: set = set()
        self._spec_full = True
        self._spec_mode = "none"   # 마지막 flush 의 명세 질의 방식: full(전체 순회)·delta(바뀐 요소만). 시험이 증분 길을 탔는지 본다
        self._spec_seen = 0   # 마지막 flush 가 ifc_spec 을 물은 요소 수

    def _spec_mark(self, node) -> None:
        """그래프 훅(Graph.on_mark): ifc_spec 노드가 "확인 필요"가 되면 그 요소를 다음 flush 가 볼 요소로 적는다.
        노드 값이 바뀌려면 먼저 이 표시를 거친다(CLEAN -> 확인 필요, 또는 치워진 노드를 읽던 노드가 NEW): 표시 없이 changed 가 오르는 길이 없다."""
        k = node.key
        if k[0] is Q.ifc_spec:
            self._spec_dirty.add(k[1])

    def _unstamp(self, eid: str) -> None:
        """투영 스탬프를 지우고 다음 flush 가 이 요소를 다시 보게 한다(스탬프가 없으면 명세가 그대로여도 투영한다)."""
        self._proj_stamp.pop(eid, None)
        self._spec_todo.add(eid)

    # ------------------------------------------------------------ 외래 형상 저장 캐시(ADR-0017)
    def fmesh_prepare(self, *, wait: bool = False) -> str:
        """지금 IFC 모델에 외래 정리 메시를 붙인다. 저장 캐시가 지금 키와 같고 온전하면 그것("stored"), 아니면 뷰가 요청할 때와 같은 길로
        전체를 계산해 붙이고("computed") 저장을 시도한다(잠겨 있거나 트랜잭션 안이거나 읽기 전용이면 건너뛴다: 다음에 다시 계산할 뿐이다)."""
        t0 = time.perf_counter()
        key = FG.cache_key(self._base_sha or "")
        store = self._fmesh_read(key)
        if store is not None:
            FG.attach(self._ifc, store)
            self.fmesh_source = "stored"
        else:
            meshes = FG.compute_all(self._ifc, sorted(self.st.by_kind.get("foreign", ())))
            FG.attach(self._ifc, meshes)
            self.fmesh_source = "computed"
            self.fmesh_write(key, meshes, wait=wait)
        self.timing["fmesh"] = time.perf_counter() - t0
        return self.fmesh_source

    def prop_kind(self, eid: str, pset: str, prop: str) -> str | None:
        """속성이 면적("area")·체적("volume") 측정 형식으로 실려야 하는가(W2 쉰아홉 번째 PR). 패밀리 인스턴스·유형의 속성이 레시피에서 면적(mm2)·체적(mm3)
        수 매개변수를 **그대로 가리키는**({"expr": 매개변수 이름}) 속성이고, 프로젝트 면적·체적 단위가 SI 제곱미터·세제곱미터일 때만 값을 낸다(아니면 None: 이전처럼 단위 없는 수).
        상태(요소 행·레시피)와 IFC 단위만의 함수라 로그에서 다시 만들어도 같다."""
        row = self.st.el.get(eid)
        if row is None or row["kind"] not in ("finst", "ftype"):
            return None
        if row["kind"] == "ftype":
            tp, on = row["params"], "type"
        else:
            t = self.st.el.get(row["params"].get("type"))
            if t is None:
                return None
            tp, on = t["params"], "instance"
        rc = tp.get("recipe")
        if rc is None:
            return None
        cache = self.__dict__.setdefault("_mspec", {})
        hit = cache.get(id(rc))
        if hit is None or hit[0] is not rc:
            spec = {}
            try:
                from dobim_core.family import evaluate as FE
                from dobim_core.family.recipe import ExprVal
                r, _plan = FE.load_recipe(rc)
                for pn, ps in r.psets.items():
                    for k, v in ps.props.items():
                        p = r.params.get(v.expr.strip()) if isinstance(v, ExprVal) else None
                        if p is not None and p.type == "number" and p.unit in ("mm2", "mm3"):
                            spec[(ps.on, pn, k)] = "area" if p.unit == "mm2" else "volume"
            except Exception:   # 읽을 수 없는 레시피는 이전처럼 단위 없는 수로 둔다
                spec = {}
            if len(cache) > 512:
                cache.clear()
            hit = cache[id(rc)] = (rc, spec)
        kind = hit[1].get((on, pset, prop))
        return kind if kind is not None and self.ifc.measure_unit_ok(kind) else None

    def prop_measure(self, eid: str, pset: str, prop: str) -> str | None:
        """prop_kind 의 IFC 측정 형식 이름(IfcAreaMeasure·IfcVolumeMeasure). 해당 없으면 None."""
        k = self.prop_kind(eid, pset, prop)
        return None if k is None else ("IfcAreaMeasure" if k == "area" else "IfcVolumeMeasure")

    def georef_scaled(self) -> list:
        """가져온 원본 IFC 에서 스키마가 모르는 IfcMapConversionScaled 줄을 문자열 수준으로 찾는다(W2 쉰네 번째 PR, ifc_georef.scan_scaled): ifcopenshell 은 IFC4 파일
        안의 그 줄을 열 때 버리므로 엔티티 API 로는 보이지 않는다. 원본(foreign_base)은 바뀌지 않아 결과를 한 번만 만든다. 열기·가져오기 경로에서는 부르지 않는다
        (coords.georef·coords.adopt 가 부를 때만 읽는다)."""
        if not self.has_base:
            return []
        got = getattr(self, "_scaled_scan", None)
        if got is None:
            from dobim_core import ifc_georef as GEO
            row = self.conn.execute("SELECT data FROM foreign_base WHERE id=1").fetchone()
            got = self._scaled_scan = GEO.scan_scaled(zlib.decompress(row[0])) if row else []
        return got

    def _fmesh_read(self, key: str):
        try:
            row = self.conn.execute("SELECT cache_key, ids, counts, verts, tris, digest FROM foreign_mesh WHERE id=1").fetchone()
        except sqlite3.Error:   # 테이블이 없다(형식 1 파일)
            return None
        if row is None or row[0] != key:
            return None
        return FG.unpack(*row[1:])

    def fmesh_write(self, key: str, meshes: dict, *, wait: bool = False) -> bool:
        """정리 메시를 저장 캐시로 쓴다. 형식 1 파일이면 테이블을 만들고 형식 번호를 2 로 올린다(같은 트랜잭션).
        wait=False 면 잠금을 기다리지 않는다(뷰를 그리는 도중의 저장은 덤이다). 썼으면 True."""
        c = self.conn
        if c.in_transaction:
            return False
        cols = FG.pack(meshes)
        if not wait:
            c.execute("PRAGMA busy_timeout=0")
        try:
            c.execute("BEGIN IMMEDIATE")
            c.execute(FMESH_DDL)
            c.execute("INSERT OR REPLACE INTO foreign_mesh (id, cache_key, ids, counts, verts, tris, digest) VALUES (1,?,?,?,?,?,?)", (key,) + cols)
            c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
            c.execute("COMMIT")
            self.schema_version = SCHEMA_VERSION
            return True
        except sqlite3.Error:   # 잠김·읽기 전용·디스크 부족: 캐시는 파생물이라 쓰지 못해도 결과는 같다
            if c.in_transaction:
                c.execute("ROLLBACK")
            return False
        finally:
            if not wait:
                c.execute(f"PRAGMA busy_timeout={self._busy_ms}")

    def _rejudge_import(self, data: bytes) -> None:
        """해시 형식(CLOSURE_FORMAT)이 바뀌었으면 가져온 프로젝트를 다시 판정한다. 가져올 때 저장한 element.projection_hash 는 그때 형식의
        해시라서(예: S4 가 IfcTypeObject 를 참조로 접도록 정규화를 바꿨다) 새 형식으로 비교하면 모두 어긋난다.
        원본 바이트(foreign_base)로 가져오기와 같은 판정(plan_import)을 현재 형식으로 다시 하고 해시를 갱신한다.
        판정이 저작 → 분리로 바뀐 요소는 동결한다(안전한 쪽). 분리 → 저작으로는 되살리지 않는다(이미 외부 형상을 쥔 채 편집이 쌓였을 수 있다).
        동결로 바뀌면 시작 상태 기록(seq 0)도 같이 고쳐 로그와 상태가 어긋나지 않게 한다. 형식 번호는 같은 트랜잭션에서 올린다."""
        from dobim_core.foreign import plan_import
        plan = plan_import(data, check_voids=False)   # 개구 형상 대조는 가져올 때만: 이미 저작으로 쓰던 요소를 여는 것만으로 동결하지 않는다
        by_id = {r["id"]: r for r in plan.rows}
        c = self.conn
        try:
            c.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as ex:
            raise DobimError("LOCKED", f"프로젝트가 잠겨 있다: {ex}", hint="잠시 뒤 다시 시도하세요") from ex
        try:
            cur = c.execute("SELECT value FROM meta WHERE key='closure_format'").fetchone()
            if cur is not None and cur[0] == CLOSURE_FORMAT:   # 다른 프로세스가 먼저 다시 판정했다: 그 결과(동결·명세 해시)를 메모리로 가져온다
                self._reload_judgement()
                c.execute("COMMIT")
                return
            frozen = []
            for eid, r in sorted(by_id.items()):
                row = self.st.el.get(eid)
                if row is None:
                    continue   # 가져온 뒤 지워진 요소
                c.execute("UPDATE element SET projection_hash=? WHERE id=?", (r.get("projection_hash"), eid))
                if row["origin"] == "authored" and r["origin"] == "detached":
                    frozen.append(eid)
                    c.execute("UPDATE element SET origin='detached' WHERE id=?", (eid,))
                    c.execute("DELETE FROM import_spec WHERE id=?", (eid,))
                    self.st.apply_el(eid, row, dict(row, origin="detached"))
                elif row["origin"] == "authored" and r.get("spec_hash"):
                    c.execute("INSERT OR REPLACE INTO import_spec (id, spec_hash) VALUES (?,?)", (eid, r["spec_hash"]))
            g0 = c.execute("SELECT inverse FROM op_log WHERE seq=0").fetchone() if frozen else None
            if g0 is not None:   # 옛 형식 프로젝트(시작 상태 기록이 없다)는 고칠 기록이 없다: 요소 테이블만 동결한다
                inv = json.loads(g0[0])
                eff = invert(inv)
                for e in eff:
                    if e[0] == "el" and e[1] in frozen:
                        e[3] = dict(e[3], origin="detached")
                c.execute("UPDATE op_log SET inverse=? WHERE seq=0", (canon(invert(eff)),))
            c.execute("INSERT OR REPLACE INTO meta VALUES ('closure_format', ?)", (CLOSURE_FORMAT,))
            self._reload_judgement()   # 메모리의 명세 해시도 방금 고친 값으로(열기 전에 읽어 둔 값은 낡았다: 첫 세션과 재오픈 세션이 다르게 투영한다)
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        self.rejudged = frozen

    def _reload_judgement(self) -> None:
        """DB 에 적힌 가져온 요소의 판정(출처)과 투영 명세 해시를 메모리 상태로 다시 읽는다(다시 판정한 뒤)."""
        c = self.conn
        for eid, origin in c.execute("SELECT id, origin FROM element").fetchall():
            row = self.st.el.get(eid)
            if row is not None and row["origin"] != origin:
                self.st.apply_el(eid, row, dict(row, origin=origin))
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_spec'").fetchone():
            self._import_spec = dict(c.execute("SELECT id, spec_hash FROM import_spec"))

    def _rebuild_ifc(self, log):
        """IFC 쪽 정본(속성셋·재료)은 로그의 효과를 순서대로 접어 최종값만 한 번에 만든다."""
        psets: dict[tuple, Any] = {}
        mats: dict[str, Any] = {}
        gen_eff = None   # 시작 상태 기록(seq 0)의 역효과를 뒤집은 것: 아래 타입·정의 집합에도 쓰므로 한 번만 푼다(큰 가져오기에선 수십 MB JSON)
        for seq, _, op, inv in log:
            genesis = gen_eff is None and seq == 0 and op == GENESIS_OP
            # 속성셋·재료 효과의 머리글자("pset"·"mat")가 글자 그대로 들어 있지 않은 항목은 풀어 볼 필요가 없다(JSON 은 영문자를 이스케이프하지 않는다).
            # 긴 이력(요소 수만 개)의 열기에서 항목마다 json.loads 하던 시간을 던다. 시작 상태 기록(seq 0)은 타입·정의 집합에도 쓰므로 늘 푼다
            if not genesis and '"pset"' not in inv and '"mat"' not in inv:
                continue
            eff = invert(json.loads(inv))
            if genesis:
                gen_eff = eff
            for e in eff:
                if e[0] == "pset":
                    psets[(e[1], e[2], e[3])] = e[5]
                elif e[0] == "mat":
                    mats[e[1]] = e[3]
        base = self.ifc.base_mode
        el = self.st.el
        self.ifc.create_identities([(eid, el[eid]["kind"], el[eid]["ifc_class"]) for eid in sorted(el)
                                    if el[eid]["kind"] not in Q.NON_IFC_KINDS])
        if base:
            # 시작 상태 기록(seq 0)에 패밀리 타입으로 들어 있던 id: 지금 요소가 아니면 가져온 뒤 지워진 타입이다(제품과 달리 타입은 색인으로 알 수 없다)
            types = {e[1] for e in gen_eff if e[0] == "el" and e[3] is not None and e[3]["kind"] == "ftype"} if gen_eff is not None else set()
            self.ifc.prune(types)
            # 시작 상태 기록(seq 0)에 정의(뷰·치수·태그)로 들어 있던 id: 그 속성은 이 프로젝트가 소유한다(지금 요소가 아니면 가져온 뒤 지워졌으니 내보낼 때 지운다).
            # 되살리지 못한 정의(손상·참조 불일치)는 여기 없으니 파일에 그대로 남는다(ADR-0015)
            owned = {e[1] for e in gen_eff if e[0] == "el" and e[3] is not None and e[3]["kind"] in VD.DEF_KINDS} if gen_eff is not None else set()
            self.ifc.adopt_defs(owned)
        self.ifc.set_appearance(self.appearance_map(), restyle=False)   # 재료를 만들기 전에 외관 정의 표를 놓는다(처음부터 맞는 스타일로 만든다)
        self._write_values((psets, mats))

    def _write_values(self, values: tuple[dict, dict]) -> None:
        """접은 속성·재료 값을 IFC 에 쓴다. 다시 열기(_rebuild_ifc)와 살아 있는 투영의 견주기(_keeps_live)가 같은 길을 쓴다."""
        psets, mats = values
        if not psets and not mats:
            return
        base = self.ifc.base_mode
        el = self.st.el
        # 속성 효과는 (요소, 속성셋) 단위로 묶어 쓴다. 새 속성셋은 일괄 쓰기기(IfcModel.pset_writer)가 같은 엔티티를 같은 순서로 직접 만들어
        # 속성 하나마다 API 를 도는 시간(위상 모델 열기 +16s)을 줄인다. 쓰기기가 맡지 못하는 묶음(측정 형식·템플릿 속성셋·이미 있는 속성셋·삭제 등)은 예전 경로 그대로다
        items = sorted(psets.items(), key=lambda kv: (kv[0][0], name_key(kv[0][1]), name_key(kv[0][2])))   # 결함 파일: 이름 없는 속성셋·속성이 섞인다
        writer = self.ifc.pset_writer()
        n, i = len(items), 0
        while i < n:
            eid, pset = items[i][0][0], items[i][0][1]
            j = i + 1
            while j < n and items[j][0][0] == eid and items[j][0][1] == pset:
                j += 1
            group, i = items[i:j], j
            if eid not in self.ifc.ents:
                continue
            # 외래 기반에는 가져온 속성이 이미 있으므로 삭제(None)도 적용한다. 빈 파일에서 시작하는 일반 프로젝트는 건너뛴다
            # 측정 형식(면적·체적)은 패밀리 인스턴스·유형의 속성만 갖는다(prop_kind 의 첫 판정과 같다): 다른 요소는 속성마다 묻지 않는다
            row = el.get(eid)
            fam = row is not None and row["kind"] in ("finst", "ftype")
            todo = [(k[2], v, self.prop_measure(eid, pset, k[2]) if fam else None) for k, v in group if v is not None or base]
            if not todo:
                continue
            if writer is not None and all(m is None for _, _, m in todo) and writer.add(eid, pset, [(p, v) for p, v, _ in todo]):
                continue
            for prop, v, m in todo:
                self.ifc.set_prop(eid, pset, prop, v, measure=m)
        for eid, name in sorted(mats.items()):
            if (name is not None or base) and eid in self.ifc.ents:
                self.ifc.set_material(eid, name)

    def close(self):
        self.conn.close()

    # ------------------------------------------------------------ IFC 모델
    @property
    def ifc(self):
        return _Doubted(self._ifc, self) if self._guard and self._doubt_any else self._ifc

    @ifc.setter
    def ifc(self, model) -> None:
        self._ifc = model

    # ------------------------------------------------------------ 이력 스택
    def _note_entry(self, op: str, txn: str) -> None:
        if op == "history.undo":
            self.redo_stack.append(self.undo_stack.pop())
        elif op == "history.redo":
            self.undo_stack.append(self.redo_stack.pop())
        else:
            if not self.undo_stack or self.undo_stack[-1] != txn:
                self.undo_stack.append(txn)
            self.redo_stack.clear()

    def txn_entries(self, txn: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT seq, actor, op, args, inverse FROM op_log WHERE txn_id=? ORDER BY seq", (txn,)).fetchall()

    # ------------------------------------------------------------ 효과 적용 (유일한 상태 변경 관문)
    def _apply_effect(self, e: list, persist: bool) -> None:
        t = e[0]
        if t not in EFFECTS:
            raise DobimError("INTERNAL", f"알 수 없는 효과: {t}")
        if self._capturing and self.has_base and (t in ("pset", "mat", "att") or (t == "el" and e[3] is None)):
            self._capture(e[1])
        # 건드린 그래프 입력 키는 input_keys_of 와 같은 표(kinds.EFFECTS)에서 얻는다: 따로 적으면 태그마다 어긋난다(att 가 그랬다)
        self._pending |= EFFECTS[t].keys(e)
        if t == "el":
            _, eid, old, new = e
            if (new is not None and new["kind"] == "wall") or (old is not None and old["kind"] == "wall"):
                self._wc_dirty.add(eid)   # 벽 행·신원이 바뀌었다: 다음 flush 가 그 벽이 낀 조인 쌍의 IFC 연결을 다시 본다(W2 아흔네 번째 PR)
            self.st.apply_el(eid, old, new)
            self._spec_todo.add(eid)   # 만들어지거나 지워지거나 행(종류·출처 포함)이 바뀐 요소는 명세가 그대로여도 투영 여부를 다시 본다(W2 아흔다섯 번째 PR)
            if new is None and old is not None and old["kind"] == "view":
                self._dead_views.add(eid)
            try:   # IFC 쪽이 실패하면 메모리 상태도 되돌리고, IFC 는 어떤 상태인지 모르니 오염으로 표시한다
                if (new or old)["kind"] in Q.NON_IFC_KINDS:
                    pass   # 뷰 정의 같은 비 IFC 요소는 신원이 없다
                elif old is None:
                    self.ifc.create_identity(eid, new["kind"], new["ifc_class"])
                    self._restamp_parent(new)
                elif new is None:
                    for d in self.ifc.remove_identity(eid):   # 벽과 함께 개구부를 잃은 문은 다시 투영해야 한다
                        self._unstamp(d)
                    self._unstamp(eid)
                    self._restamp_parent(old)
            except BaseException as ex:
                self.st.apply_el(eid, new, old)
                self._taint(f"요소 {eid}", ex)
                raise
            if persist:
                if new is None:
                    self._sql(f"요소 {eid}", "DELETE FROM element WHERE id=?", (eid,))
                else:
                    self._sql(f"요소 {eid}",
                              "INSERT OR REPLACE INTO element (id, kind, ifc_class, origin, family_id, params, projection_hash) "
                              "VALUES (?,?,?,?,?,?, (SELECT projection_hash FROM element WHERE id=?))",   # 가져올 때의 해시는 유지한다
                              (eid, new["kind"], new["ifc_class"], new["origin"], new["family_id"], canon(new["params"]), eid))
        elif t == "rel":
            _, kind, src, dst, _, new = e
            if kind == "joins":
                self._wc_touch.add((src, dst))   # 조인 쌍이 생기거나 풀렸다
            elif kind == "join_through":
                self._wc_touch.add((dst, src))   # 접합 순서: src = 닫는 큰 id 벽, dst = 작은 id 벽이라 조인 쌍은 (dst, src) 다
            self.st.apply_rel(kind, src, dst, bool(new))
            if persist:
                if new:
                    self._sql(f"관계 {kind}", "INSERT OR IGNORE INTO relation (kind, src, dst) VALUES (?,?,?)", (kind, src, dst))
                else:
                    self._sql(f"관계 {kind}", "DELETE FROM relation WHERE kind=? AND src=? AND dst=?", (kind, src, dst))
        elif t == "pset":
            self._direct = True
            try:   # 실패한 효과는 effects 에 들어가지 않아 롤백되지 않는다: 오염으로 표시해 로그에서 다시 만들게 한다
                self.ifc.set_prop(e[1], e[2], e[3], e[5], measure=self.prop_measure(e[1], e[2], e[3]))
            except BaseException as ex:
                self._taint(f"속성 {e[2]}/{e[3]}", ex)
                raise
        elif t == "mat":
            self._direct = True
            try:
                self.ifc.set_material(e[1], e[3])
            except BaseException as ex:
                self._taint(f"재료 {e[1]}", ex)
                raise
        elif t == "att":
            # new 가 있으면 되살리고(실행 취소), 없으면(지우기 쪽) 할 일이 없다: 부속은 요소 제거 때 함께 사라지고 old 가 로그에 남는다
            if e[3] is not None:
                try:
                    self.ifc.restore_attachments(e[1], e[3])
                except BaseException as ex:
                    self._taint(f"부속 {e[1]}", ex)
                    raise

    def _sql(self, what: str, sql: str, params: tuple) -> None:
        """효과의 SQL 쓰기. 메모리 상태와 IFC 는 이미 바뀐 뒤라, 쓰기가 실패하면(디스크 오류 등) 메모리가 디스크와 어긋난다.
        실패한 효과는 effects 에 들어가지 않아 롤백되지 않으므로 IFC 실패와 같게 오염으로 표시한다: 호출 쪽 실패 경로가
        트랜잭션을 롤백한 뒤 로그(디스크)에서 상태와 투영을 다시 만든다."""
        try:
            self.conn.execute(sql, params)
        except BaseException as ex:
            self._taint(f"SQL 쓰기 {what}", ex)
            raise

    def _taint(self, what: str, ex: BaseException) -> None:
        """IFC 호출이 예외를 던졌다: 호출이 어디까지 적용됐는지 알 수 없다(고아 재료·중복 재료·반쯤 지워진 요소).
        그래서 제자리 복원을 믿지 않고 오염으로 표시한다. 호출 쪽 실패 경로가 로그에서 상태와 투영을 다시 만든다.
        DobimError 는 IFC 를 건드리기 전의 검증 실패이므로 오염이 아니다."""
        if isinstance(ex, (DobimError, NeedSettle)):
            return
        self._tainted = self._tainted or f"{what}: IFC 호출 실패({type(ex).__name__})"

    @property
    def tainted(self) -> str | None:
        """IFC 투영이 로그와 어긋났을 수 있는 이유. 정상이면 None. 다음 호출 때 자동으로 복구를 시도한다."""
        return self._tainted or getattr(getattr(self, "ifc", None), "tainted", None)

    def _heal(self) -> None:
        """오염된 상태를 디스크의 로그에서 다시 만든다(프로젝트를 다시 여는 것과 같다). 못 하면 ENGINE_TAINTED.
        트랜잭션 밖에서만 부른다."""
        reason = self.tainted
        if reason is None:
            return
        self._guard = False
        self._tainted = reason   # 다시 만드는 도중 실패해도 오염 표시가 남아야 한다
        try:
            self._load()
        except BaseException as ex:
            if isinstance(ex, KeyboardInterrupt):
                raise
            internal_error(ex)   # 트레이스백은 stderr 로만 남긴다
            raise DobimError("ENGINE_TAINTED", f"IFC 투영이 오염됐고 로그에서 다시 만들지 못했다: {reason} / 복구 실패: "
                             f"{type(ex).__name__}", hint="원인을 없앤 뒤 다시 시도하면 자동으로 복구를 시도한다. "
                             "프로젝트 파일(.dobim)의 로그는 온전하다: 다시 열면 복구된다") from ex
        self._tainted = None

    def _note_state(self, op: str, txn: str, seq: int) -> int:
        """로그 항목 하나를 논리 상태 번호에 반영한다(_note_entry 로 스택을 바꾸기 **전에** 부른다).
        되돌리기·다시 실행이면 뒤집는 대상이 마지막으로 적용되기 직전의 리비전을 돌려준다."""
        if op in ("history.undo", "history.redo"):
            t = self.undo_stack[-1] if op == "history.undo" else self.redo_stack[-1]
            rec = self._txns[t]
            since, rec[2] = rec[2], seq - 1
            self._state = rec[0] if op == "history.undo" else rec[1]
            return since
        if self.undo_stack and self.undo_stack[-1] == txn:
            self._txns[txn][1] = seq
        else:
            self._txns[txn] = [self._state, seq, seq - 1]
        self._state = seq
        return seq - 1

    @staticmethod
    def _ifc_untouched(effects: list) -> bool:
        """이 효과들을 적용해도(거꾸로 적용해도) IFC 객체에는 아무것도 쓰지 않는가(_apply_effect 의 분기 그대로):
        관계, 앞뒤가 모두 있는 행 값 변경, IFC 신원이 없는 요소(뷰·주석 등)의 만듦·지움. 속성·재료·부속·IFC 요소의 만듦·지움은 바로 쓴다."""
        for e in effects:
            if e[0] == "rel":
                continue
            if e[0] != "el":
                return False
            _, _, old, new = e
            if (old is None or new is None) and (new or old)["kind"] not in Q.NON_IFC_KINDS:
                return False
        return True

    def _reset_direct(self) -> None:
        """살아 있는 투영이 로그에서 만든 것과 같다고 본 때(열기·다시 만들기·견주기 통과)의 상태(W2 백열세 번째 PR, baseline.md 172절)."""
        self._direct = False   # 그 뒤로 속성·재료 효과를 IFC 에 직접 썼는가
        self._strict = False   # 낡음 표시의 원인에 속성·재료 효과가 있는가: 있으면 직접 쓴 적 없는 투영의 기록하고만 견준다
        self._replay: dict[tuple, Any] = {}   # 되돌리기·다시 실행이 쓴 속성·재료의 마지막 값: ("pset", id, 속성셋, 속성) | ("mat", id) -> 값
        self._reborn = False   # 그 뒤로 되돌리기·다시 실행·롤백이 IFC 개체를 새로 만들거나 지웠는가(_settle)
        self._settled = None   # _settle 이 견주며 계산해 둔 (head, 의미 해시): 그 뒤 편집이 없으면 ifc_hash 가 다시 계산하지 않는다
        self._doubt_any = self._doubt_all = False
        self._differs = False   # 되살린 요소의 읽기가 고치기 전과 다르다: 살아 있는 투영은 견줘도 맞지 않는다(W2 백열여섯 번째 PR, baseline.md 175절)
        self._doubt_pset: set = set()    # 속성 읽기가 다시 연 것과 다를 수 있는 요소
        self._doubt_mat: set = set()     # 재료 읽기
        self._doubt_write: set = set()   # 쓰기·부속 읽기(새 개체가 됐거나 생김새가 달라졌거나 속성셋을 함께 쓴다)

    def _after_history(self, effects: list, since: int) -> None:
        """되돌리기·다시 실행 뒤(W2 백열두 번째 PR, baseline.md 171절). 뒤집는 대상이 적용된 뒤로 flush 가 없었고(_flush_mark <= since) 그 효과가 IFC 에 바로 쓰는 것이
        없으면, IFC 객체는 그 편집 전 그대로다(한 번도 건드리지 않았다): 그 상태의 투영이므로 표시하지 않는다.
        속성·재료 효과가 있으면 다시 열 때 로그에서 그 값을 다시 써(_rebuild_ifc) 같은 상태라도 결과가 달라질 수 있다: 그 값들을 모아 두었다가
        살아 있는 투영에도 같은 방법으로 쓴 뒤에 견준다(_keeps_live, W2 백열세 번째 PR)."""
        if not self.has_base:
            return
        self._note_reborn(effects)
        for e in effects:
            if e[0] == "pset":
                self._replay[("pset", e[1], e[2], e[3])] = e[5]
                self._strict = True
            elif e[0] == "mat":
                self._replay[("mat", e[1])] = e[3]
                self._strict = True
        if self._flush_mark <= since and self._ifc_untouched(effects):
            return
        self._mark_stale()
        self._doubt(effects)

    def _note_reborn(self, effects: list) -> None:
        """효과가 IFC 개체를 만들거나 지우는가(되살린 요소의 새 개체는 다시 연 것의 개체와 담은 것이 다를 수 있다)."""
        if any(e[0] == "el" and (e[2] is None or e[3] is None) and (e[2] or e[3])["kind"] not in Q.NON_IFC_KINDS for e in effects):
            self._reborn = True

    def _capture(self, eid: str) -> None:
        """고치거나 지우기 전의 읽기를 적어 둔다: 되돌린 뒤 같으면 다시 만들지 않고 읽는다(_doubt). 상태 번호마다 처음 한 번, 커맨드마다 몇 요소까지만
        (요소 하나를 고치고 되돌리는 흐름을 위한 것이다. 적어 두지 않은 요소는 읽을 때 마친다)."""
        key = (self._state, eid)
        if key in self._seen or eid in self._doubt_pset or eid in self._doubt_mat or eid in self._doubt_write:
            return
        row = self.st.el.get(eid)
        if row is None or row["kind"] in Q.NON_IFC_KINDS or eid not in self._ifc.ents:
            return
        self._capturing -= 1
        if len(self._seen) >= 4096:
            self._seen.clear()
        self._seen[key] = self._ifc.read_sig(eid)
        others = self._ifc.shared_with(eid)
        old = self._sharers.get(eid, set())
        self._sharers[eid] = None if others is None or old is None else old | others

    def _doubt(self, effects: list) -> None:
        """되돌리기·다시 실행·롤백의 효과 뒤에, 다시 연 것과 다르게 읽힐 수 있는 요소를 적는다(W2 백열다섯 번째 PR, baseline.md 174절).

        속성·재료를 직접 썼거나 개체를 새로 만든 낡음만 해당한다(값만 바꾼 편집을 되돌린 것은 IFC 의 속성·재료가 그대로다). 효과가 닿은 요소마다
        고치기 전에 적어 둔 읽기(_capture)와 견줘 같으면 새 개체가 됐어도 그대로 읽고 쓴다. 다른 것이 있는 요소와 함께 쓰던 속성셋의 다른 요소의 쓰기는
        마친 뒤에 한다. 지워진 요소는 읽을 것이 없고 다른 요소의 읽기를 바꾸지 않는다. 그래프에 읽어 둔 값은 다시 읽게 표시한다."""
        if not self.has_base or not (self._strict or self._reborn):
            return
        self._doubt_any = True
        ids: set = set()
        for e in effects:
            if e[0] in ("pset", "mat"):
                ids.add(e[1])
            elif e[0] == "att":
                ids.add(e[1])
                if (e[2] or e[3] or {}).get("held"):
                    others = self._sharers.get(e[1])
                    if others is None:
                        self._doubt_all = True
                    else:
                        self._doubt_write |= others
            elif e[0] == "el" and (e[2] is None or e[3] is None) and (e[2] or e[3])["kind"] not in Q.NON_IFC_KINDS:
                ids.add(e[1])
        for eid in sorted(ids):
            row = self.st.el.get(eid)
            if row is None or row["kind"] in Q.NON_IFC_KINDS or eid not in self._ifc.ents:
                for s in (self._doubt_pset, self._doubt_mat, self._doubt_write):
                    s.discard(eid)
                continue
            was = self._seen.get((self._state, eid))
            now = None if was is None else self._ifc.read_sig(eid)
            if was is None or now is None or was[0] != now[0]:
                self._doubt_pset.add(eid)
            if was is None or now is None or was[1] != now[1]:
                self._doubt_mat.add(eid)
            if was is None or was != now:
                self._doubt_write.add(eid)
            if not self._strict and was is not None and now is not None and was[:2] != now[:2]:   # 다시 쓸 속성·재료 값이 없어 그대로 남는 차이
                self._differs = True
        self._expire_doubted()

    def _expire_doubted(self) -> None:
        keys = [("pset", e) for e in self._doubt_pset] + [("mat", e) for e in self._doubt_mat]
        if self._doubt_pset:
            keys += [("phasing",), ("dopts",)]
        self.g.expire(keys)

    def _settle(self, force: bool = False) -> None:
        """되돌리기·다시 실행·롤백 뒤에 밀린 견주기·다시 만들기를 마친다(W2 백열다섯 번째 PR, baseline.md 174절).

        살아 있는 투영은 flush_ifc 가 돌기 전까지 다시 연 것과 다를 수 있다(빈 값 속성의 되살리기, 결함 파일의 재료 떼기 등). 마치는 데는 큰 모델에서
        수 초가 걸려, 달라졌을 수 있는 것을 커맨드가 실제로 읽거나 쓸 때만(force: NeedSettle) 한다. 어느 요소인지 좁힐 수 없으면(결함 파일의 관계를
        떼었다, 다른 연결이 공유 속성셋의 요소를 되살렸다) 다음 커맨드 앞에서 한다. 트랜잭션 안에서는 하지 않는다."""
        if self.conn.in_transaction:
            return
        if force or (self._doubt_any and self._doubt_all) or self._ifc.defs_detached:
            self._verified = None
            self.flush_ifc()
            got, self._verified = self._verified, None
            if got:
                self._settled = (self.head, got)

    def _guarded(self, fn, *args):
        """커맨드 함수를 실행한다: 그 안에서 달라졌을 수 있는 것을 읽으면 NeedSettle."""
        was, self._guard = self._guard, True
        try:
            return fn(*args)
        finally:
            self._guard = was

    def _mark_stale(self) -> None:
        """가져온 프로젝트에서 되돌리기·다시 실행·롤백으로 살아 있는 투영이 다시 연 것과 달라졌을 수 있다고 적는다(W2 백열한 번째 PR, baseline.md 170절).

        지운 요소를 되살리거나 다시 투영하면 새 IFC 개체가 만들어져, 파일에 있던 개체가 담은 것(분리된 벽과의 조인 관계, 덮개 형상, 개구부 분류,
        관계 이름 등)이 살아 있는 세션에서만 빠지거나 달라진다. 원본(foreign_base)과 로그는 온전해서 다시 열면 같아지므로, IFC 를 내놓기 전에
        (flush_ifc: 해시·내보내기·검증) 살아 있는 투영을 기록해 둔 해시와 먼저 견주고, 다르면 로그에서 다시 만든다. 편집과 되돌리기 자체는 느려지지 않는다.
        가져온 것이 없는 프로젝트는 해당 없다."""
        self._settled = None
        if self.has_base:
            self._ifc_stale = True

    def _keeps_live(self) -> bool:
        """낡음 표시가 있는 살아 있는 투영을 밀린 투영까지 한 뒤 기록해 둔 그 상태의 (의미 해시, 개체 수)와 견준다. 같으면 원본을 다시 파싱하지 않는다
        (라이브러리가 파싱한 파일의 메모리를 돌려주지 않는다). 개체 수까지 보는 것은 의미 해시가 읽지 않는 남은 개체(고아)를 놓치지 않으려는 것이다.
        다르거나 투영이 실패하면 False(호출 쪽이 다시 만든다).

        속성·재료 효과가 끼면(_strict) 두 가지를 더 한다(W2 백열세 번째 PR, baseline.md 172절). 기록은 속성·재료를 직접 쓴 적 없는 투영의 것만 쓰고(직접 쓴
        투영은 다시 연 것과 같다고 볼 수 없다), 되돌리기가 로그에 남긴 값(_replay)은 다시 열 때처럼 살아 있는 투영에 한 번 더 쓴 뒤 견준다: 그 쓰기가
        아무것도 바꾸지 않아야 기록(그 값을 쓰지 않고 만든 투영)이 다시 연 것과도 같다. 롤백은 로그를 바꾸지 않아 다시 쓰지 않는다."""
        want = self._clean.get(self._state)
        if (not self._ifc_stale or want is None or self._verify_off or self._differs or self._in_mutate or self.ifc.detached_broken or self.conn.in_transaction
                or (self._strict and not want[2])):
            return False
        try:
            self._write_values(self._replay_values())
            self._project_pass()
            got = (self.ifc.semantic_hash(), len(self.ifc.f.entity_names()))
        except Exception as ex:   # 어긋난 투영 위의 투영은 실패할 수 있다: 다시 만든 모델에서 다시 한다(투영 실패 경로가 이미 다시 읽었을 수 있다)
            internal_error(ex)
            got = None
        if got != want[:2] or self.ifc.detached_broken or self.ifc.tainted:
            self._verify_off = True
            return False
        self._retouch_replayed()   # 다시 쓰기 전의 값으로 계산해 둔 그래프 입력이 남지 않게
        self._ifc_stale = None
        self._verified = got[0]
        self._reset_direct()
        return True

    def _retouch_replayed(self) -> None:
        """다시 쓴 속성·재료의 그래프 입력 가운데 값이 달라진 것만 알린다."""
        nodes = self.g.nodes
        for tag, read in (("pset", self.ifc.get_psets), ("mat", self.ifc.get_material)):
            for eid in {k[1] for k in self._replay if k[0] == tag}:
                k = (tag, eid)
                if k in nodes and eid in self.ifc.ents and read(eid) != nodes[k].value:
                    self.g.touch(k)

    def _replay_values(self) -> tuple[dict, dict]:
        """모아 둔 값을 _write_values 의 모양(속성, 재료)으로."""
        psets = {k[1:]: v for k, v in self._replay.items() if k[0] == "pset"}
        mats = {k[1]: v for k, v in self._replay.items() if k[0] == "mat"}
        return psets, mats

    def _refresh_projection(self) -> None:
        """되돌리기 뒤의 IFC 투영을 로그에서 다시 만든다. 상태·그래프(도면 캐시)는 두고 IFC 만 새로 만든다.
        만들다 실패하면 전체 복구(_heal: 상태까지 다시 읽기)로 넘어가고, 그것도 실패하면 ENGINE_TAINTED 다. 트랜잭션 밖에서만 부른다."""
        self._tainted = self._tainted or "되돌리기 뒤 투영 다시 만들기"   # 도중에 끊겨도(KeyboardInterrupt) 다음 호출이 전체 복구를 한다
        try:
            self._reproject()
        except KeyboardInterrupt:
            raise
        except BaseException as ex:
            internal_error(ex)   # 트레이스백은 stderr 로만 남긴다
            self._heal()
        else:
            self._tainted = None

    def _reproject(self) -> None:
        """다시 여는 것과 같은 방법(원본 기반 + 로그)으로 IfcModel 만 새로 만든다. 메모리 상태는 방금 sync 로 디스크(self.head)와 같다.
        그래프의 입력 가운데 IFC 에서 읽는 값(속성·재료·위상·옵션)은 달라진 것만 알려 나머지 계산(도면 캐시)을 살린다.
        외래 형상(fgeom·fopen)은 바뀌지 않는 원본에서 온 것이라 그대로 두고, 계산해 둔 정리 메시는 새 모델에 이어 붙인다."""
        log = self.conn.execute("SELECT seq, txn_id, op, inverse FROM op_log WHERE seq <= ? ORDER BY seq", (self.head,)).fetchall()
        row = self.conn.execute("SELECT data FROM foreign_base WHERE id=1").fetchone()
        old = self.ifc
        ifc = IfcModel(self.project_guid_uuid, zlib.decompress(row[0]))
        ifc.index_ok = old.index_ok
        self.ifc = ifc
        self._rebuild_ifc(log)
        ifc.detached_broken = ifc.defs_detached = False
        self._reset_direct()
        store = getattr(old, FG._STORE, None)
        if store is not None:
            FG.attach(ifc, store)
        self._reset_projection()
        self._retouch_ifc_inputs()
        self._ifc_stale = None

    def _retouch_ifc_inputs(self) -> None:
        """그래프에 있는 IFC 입력 노드를 새 모델의 값과 견줘 달라진 것만 touch 한다. 속성·재료는 일괄 읽기로 견준다(요소마다 읽지 않는다)."""
        nodes = self.g.nodes
        for tag, bulk in (("pset", self.ifc.psets_bulk), ("mat", self.ifc.materials_bulk)):
            keys = [k for k in nodes if k[0] == tag]
            if not keys:
                continue
            now = bulk([k[1] for k in keys])
            for k in keys:
                if now[k[1]] != nodes[k].value:
                    self.g.touch(k)
        for k in (("phasing",), ("dopts",)):
            self.g.touch(k)   # 값이 같으면 아무것도 표시하지 않는다(Graph.touch)

    def _touch_pending(self) -> None:
        keys, self._pending = self._pending, set()
        if self._doubt_pset or self._doubt_mat:   # 달라졌을 수 있는 입력은 지금 읽지 않고 다시 읽게 표시만 한다
            keys = {k for k in keys if not (k[0] == "pset" and k[1] in self._doubt_pset or k[0] == "mat" and k[1] in self._doubt_mat
                                            or self._doubt_pset and k[0] in ("phasing", "dopts"))}
            self._expire_doubted()
        for k in keys:
            self.g.touch(k)
        if self._dead_views:   # 삭제·생성 취소된 뷰의 낡은 노드를 치운다(되살리면 처음부터 다시 계산한다)
            dead, self._dead_views = self._dead_views, set()
            D.forget_views(self.g, {v for v in dead if v not in self.st.el})

    # ------------------------------------------------------------ 따라잡기 (다른 프로세스의 쓰기)
    def sync(self) -> int:
        """다른 프로세스가 로그에 추가한 항목을 메모리 상태에 반영한다 (15.6절 4항)."""
        if not self.conn.in_transaction:
            self._heal()   # 이전 실패로 오염됐으면 먼저 로그에서 다시 만든다(못 하면 ENGINE_TAINTED)
        rows = self.conn.execute(
            "SELECT seq, txn_id, op, inverse FROM op_log WHERE seq > ? ORDER BY seq", (self.head,)).fetchall()
        guard, self._guard = self._guard, False
        try:
            for seq, txn, op, inv in rows:
                effects = invert(json.loads(inv))
                for e in effects:
                    self._apply_effect(e, persist=False)
                since = self._note_state(op, txn, seq)
                self._note_entry(op, txn)
                self.head = seq
                if op.startswith("history."):
                    self._after_history(effects, since)
        except BaseException:
            if self.tainted and not self.conn.in_transaction:
                self._heal()   # 다시 만들었으면 디스크 기준으로 최신이다
                return len(rows)
            raise   # 트랜잭션 안이면 mutate 의 실패 경로가 롤백한 뒤 복구한다
        finally:
            self._guard = guard
        if rows:
            self._touch_pending()
        return len(rows)

    @property
    def rev(self) -> int:
        return self.head

    # ------------------------------------------------------------ 실행
    def _t0(self) -> None:
        self._touch_pending()
        if self.eager_t0:
            # T0 상태를 처음 만들 때는 노드 수십만 개를 한꺼번에 만든다. 그 동안 순환 쓰레기 수집기가 새 객체를 계속 훑어
            # (5만 요소 합성 모델에서 T0 의 약 1/3) 시간을 쓰므로 이 계산 동안만 멈춘다. 값·순서는 그대로고 끝나면 원래 상태로 되돌린다
            was = gc.isenabled()
            gc.disable()
            try:
                self.g.q(Q.t0_state)
            finally:
                if was:
                    gc.enable()

    def read(self, cmd: Command, model) -> tuple[Any, list[str]]:
        """조회 커맨드. 다른 프로세스의 쓰기를 먼저 따라잡고 스냅숏 위에서 계산한다."""
        self.sync()
        if cmd.name != "model.hash":   # hashes() 는 flush 부터 한다: 여기서 먼저 하면 견주기의 의미 해시를 두 번 계산한다
            self._settle()
        self._touch_pending()
        ctx = Ctx(self, self.head + 1, self.actor, True)
        try:
            result = self._guarded(cmd.func, ctx, model)
        except NeedSettle:   # 조회는 읽기만 한다: 마치고 처음부터 다시 실행한다
            self._settle(force=True)
            self._touch_pending()
            ctx = Ctx(self, self.head + 1, self.actor, True)
            result = self._guarded(cmd.func, ctx, model)
        return result, ctx.warnings

    def preview(self, cmd: Command, model) -> Any:
        """확인이 필요한 커맨드의 미리보기(읽기만 한다)."""
        try:
            return self._guarded(cmd.preview, Ctx(self, self.rev + 1, self.actor, True), model)
        except NeedSettle:
            self._settle(force=True)
            return self._guarded(cmd.preview, Ctx(self, self.rev + 1, self.actor, True), model)

    def mutate(self, cmds: list[tuple[Command, Any]], *, expected_rev: int | None = None,
               dry_run: bool = False, label: str | None = None) -> dict:
        """변경 커맨드 1개 이상을 하나의 트랜잭션으로 실행한다. 실패하면 전체를 되돌린다.

        편집이 무엇을 읽을지는 미리 알 수 없다: 되돌린 뒤 달라졌을 수 있는 것을 읽으면 그 시도를 통째로 되돌리고(NeedSettle), 트랜잭션 밖에서
        투영을 마친 뒤 처음부터 다시 한다(트랜잭션 안에서는 다시 만들 수 없다)."""
        while True:
            try:
                return self._mutate(cmds, expected_rev=expected_rev, dry_run=dry_run)
            except NeedSettle:
                self._settle(force=True)

    def _mutate(self, cmds: list, *, expected_rev: int | None, dry_run: bool) -> dict:
        t_start = time.perf_counter()
        c = self.conn
        self._heal()   # 이전 실패로 오염됐으면 쓰기 전에 로그에서 다시 만든다(못 하면 ENGINE_TAINTED 로 거부)
        if not all(cmd.name.startswith("history.") for cmd, _ in cmds):   # 되돌리기·다시 실행은 로그만 읽는다: 잇달아 되돌릴 때 매번 다시 만들지 않는다
            self.sync()
            self._settle()
        self._settled = None
        if not dry_run:
            try:
                c.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as ex:
                raise DobimError("LOCKED", f"프로젝트가 잠겨 있다: {ex}", hint="잠시 뒤 다시 시도하세요") from ex
        applied: list = []
        flushes = self._flushes
        self._in_mutate = True
        try:
            self.sync()
            t_sync = time.perf_counter()
            if expected_rev is not None and expected_rev != self.head:
                raise DobimError("REV_CONFLICT", f"리비전이 어긋났다: 기대 {expected_rev}, 현재 {self.head}",
                                 path="/expected_rev", details={"expected": expected_rev, "actual": self.head})
            base = self.head
            txn = f"t{base + 1}"
            ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            entries, results, warnings, seqs = [], [], [], []
            for i, (cmd, model) in enumerate(cmds):
                if cmd.name.startswith("history.") and len(cmds) > 1:
                    raise DobimError("USAGE", "history.* 는 배치에 섞을 수 없다")
                seq = base + len(entries) + 1
                ctx = Ctx(self, seq, self.actor, dry_run)
                self._guard = not cmd.name.startswith("history.")   # 되돌리기·다시 실행은 로그만 읽는다
                self._capturing = 32
                try:
                    res = cmd.func(ctx, model)
                    if self.st.cons:   # 치수 잠금·균등 구속(W2 서른일곱 번째 PR): 구속이 없는 프로젝트는 이 분기를 타지 않는다
                        from dobim_core import dimcons
                        dimcons.enforce(ctx, cmd.name)
                    if self.st.gb:   # 글로벌 매개변수 연결(W2 서른여덟 번째 PR): 연결이 없는 프로젝트는 이 분기를 타지 않는다
                        from dobim_core import gparams
                        gparams.enforce(ctx, cmd.name)
                    if self.st.ks:   # 키 일람표 지정(W2 서른아홉 번째 PR): 키를 지정한 요소가 없는 프로젝트는 이 분기를 타지 않는다
                        from dobim_core import keyscheds
                        keyscheds.enforce(ctx, cmd.name)
                    PH.enforce(ctx, cmd.name)   # 위상(W2 예순 번째 PR, VIEW-22): 새 요소의 생성 위상 표시·위상 속성 검사. 위상 속성도 새 요소도 없는 커맨드는 효과를 한 번 훑고 끝난다
                    DO.enforce(ctx, cmd.name)   # 디자인 옵션(W2 예순두 번째 PR, VIEW-23): 옵션 속성(DesignOption) 검사. 옵션 속성이 없는 커맨드는 효과를 한 번 훑고 끝난다
                    if self.st.by_kind.get("space"):   # 벽 편집 뒤 낡은 실 안내(W2 여든세 번째 PR, baseline.md 142절): 실이 없는 프로젝트는 이 분기를 타지 않는다. 경고만 더하고 데이터는 바꾸지 않는다
                        from dobim_core import commands_spacebound as CSB
                        CSB.warn_wall_edits(ctx, cmd.name)
                    if self.st.by_kind.get("wall"):   # 벽 위·아래로 나가게 된 문·창·개구 알림(W2 백다섯 번째 PR, baseline.md 164절): 경고만 더한다
                        from dobim_core import hostfit
                        hostfit.warn_vertical(ctx, cmd.name)
                except DobimError as ex:
                    if len(cmds) > 1:   # 배치(원자적 script 포함)에서는 몇 번째 항목이 실패했는지 경로로 알린다(파싱 오류의 /commands/i 와 같은 꼴)
                        ex.path = f"/commands/{i}{ex.path or ''}"
                    raise
                finally:
                    self._guard, self._capturing = False, 0
                    applied.extend(ctx.effects)  # 중간에 실패해도 적용된 효과는 되돌려야 한다
                results.append(res)
                warnings.extend(ctx.warnings)
                if ctx.effects:
                    entries.append((seq, cmd.name, log_args(model), invert(ctx.effects)))
                    seqs.append(seq)
                else:
                    seqs.append(None)
                    warnings.append(f"{cmd.name}: 변경 없음")
            t_apply = time.perf_counter()
            if self._doubt_pset or self._doubt_mat:   # 일람표 값을 미리 계산하면 마치지 않은 속성·재료를 읽는다: 읽는 조회가 있을 때 계산한다
                self._touch_pending()
            else:
                self._t0()
            t_t0 = time.perf_counter()
            aff = affected_of(applied)
            if dry_run:
                done, applied[:] = list(applied), []   # 되돌리는 도중 실패해도 실패 경로가 같은 효과를 또 되돌리지 않게
                self._rollback(done, flushes)
                return {"rev": self.head, "results": results, "seqs": seqs, "affected": aff, "warnings": warnings,
                        "entries": len(entries), "dry_run": True}
            for seq, op, args, inv in entries:
                c.execute("INSERT INTO op_log (seq, txn_id, actor, base_rev, ts, op, args, inverse) "
                          "VALUES (?,?,?,?,?,?,?,?)", (seq, txn, self.actor, base, ts, op, args, canon(inv)))
            c.execute("COMMIT")
            for seq, op, _, _ in entries:
                since = self._note_state(op, txn, seq)
                self._note_entry(op, txn)
                self.head = seq
                if op.startswith("history."):   # history.* 는 배치에 섞이지 않아 applied 가 곧 그 효과다
                    self._after_history(applied, since)
            t_end = time.perf_counter()
            self.timing = {"sync_ms": (t_sync - t_start) * 1e3, "apply_ms": (t_apply - t_sync) * 1e3,
                           "t0_ms": (t_t0 - t_apply) * 1e3, "commit_ms": (t_end - t_t0) * 1e3,
                           "total_ms": (t_end - t_start) * 1e3}
            return {"rev": self.head, "results": results, "seqs": seqs, "affected": aff, "warnings": warnings,
                    "entries": len(entries), "dry_run": False}
        except BaseException as ex:
            if not dry_run and c.in_transaction:
                c.execute("ROLLBACK")
            if applied and not self.tainted:   # 오염이면 되돌리기를 건너뛴다: 어긋난 IFC 에 더 쓰지 않고 바로 다시 만든다
                try:
                    self._rollback(applied, flushes)
                except BaseException:
                    pass   # 삼키는 것이 아니다: _rollback 이 이미 오염으로 표시했고, 바로 아래에서 로그로 다시 만든다
            if self.tainted:
                try:
                    self._heal()   # 복원 실패로 IFC 가 로그와 어긋났다: 로그에서 다시 만든다
                except DobimError as healing_failed:
                    raise healing_failed from ex   # 다시 만들 수 없으면 이후 쓰기는 ENGINE_TAINTED 로 거부된다
            if isinstance(ex, (DobimError, KeyboardInterrupt, NeedSettle)):
                raise
            if isinstance(ex, sqlite3.OperationalError) and "locked" in str(ex):
                raise DobimError("LOCKED", f"프로젝트가 잠겨 있다: {ex}") from ex
            raise internal_error(ex) from ex
        finally:
            self._in_mutate = False

    def _restamp_parent(self, row: dict) -> None:
        """보 시스템의 자식 보(W2 스물네 번째 PR)가 생기거나 사라지면 시스템의 투영을 다시 하게 한다: 집합 관계는 시스템 명세(자식 id 목록)가 그대로여도
        자식 엔티티의 존재에 달려 있다(IFC 에서 자식을 지우면 집합 관계가 줄고, 되돌려 자식이 돌아와도 명세가 같아 건너뛰면 집합에서 빠진 채 남는다)."""
        if row["kind"] == "beam":
            for key in ("bsys", "truss"):   # 보 시스템·트러스(W2 스물다섯 번째 PR)의 자식
                par = row["params"].get(key)
                if par is not None:
                    self._unstamp(par)

    def _rollback(self, applied: list, flushes: int | None = None) -> None:
        """적용한 효과를 거꾸로 되돌린다. 도중에 실패하면 오염으로 표시하고 예외를 올린다. flushes = 커맨드를 시작할 때의 flush 횟수.

        도중에 flush 가 없었고 효과가 IFC 에 바로 쓰는 것이 없으면 IFC 객체는 그대로라 낡음 표시를 하지 않는다. 아니면 표시한다: 롤백은 상태·로그를
        바꾸지 않아, 다시 연 결과의 해시는 기록해 둔 지금 상태의 해시 그대로다(속성·재료를 되돌렸으면 직접 쓴 적 없는 투영의 기록만 믿는다)."""
        try:
            for e in invert(applied):
                self._apply_effect(e, persist=False)
            if applied and not (flushes == self._flushes and self._ifc_untouched(applied)):
                if any(e[0] in ("pset", "mat") for e in applied):
                    self._strict = True
                self._note_reborn(applied)
                self._mark_stale()
                self._doubt(applied)
            self._touch_pending()
        except BaseException as rb:
            self._tainted = self._tainted or f"롤백 실패({type(rb).__name__})"
            raise

    # ------------------------------------------------------------ IFC 투영 (T1 이후, 요청 시)
    def flush_ifc(self) -> int:
        """바뀐 요소만 IFC 로 다시 투영한다. 스펙 노드의 변경 스탬프가 같으면 건너뛴다(조기 차단).

        투영하는 동안 파이썬 순환 쓰레기 수집(gc)을 멈추고 끝나면 원래대로 되돌린다(W2 백 번째 PR, baseline.md 159절). 5만 요소 모델은 살아 있는 파이썬 객체가
        수백만 개라 전체 수집(gen2) 한 번이 0.5~4초이고 투영은 그 객체를 쉼 없이 만들어 flush 하나에 여러 번 불린다. 언제 불리는지는 그때까지의 할당 이력에 달려 있어
        0.7초짜리 편집 flush 에 4초 정지가 얹히기도 했다(bench: 벽 200개를 옮긴 뒤 flush). flush 안에서는 멈춰 두면 정지가 flush 시간에 끼지 않는다."""
        if self._doubt_any and self._in_mutate and self._guard:
            raise NeedSettle   # 커맨드 안에서는 다시 만들 수 없다
        gc_on = gc.isenabled()
        gc.disable()
        self._flushes += 1
        guard, self._guard = self._guard, False
        try:
            return self._flush_ifc()
        finally:
            self._guard = guard
            if gc_on:
                gc.enable()

    def _flush_ifc(self) -> int:
        self.sync()
        self._touch_pending()
        self._flush_mark = max(self._flush_mark, self.head + (1 if self._in_mutate else 0))
        if (self._ifc_stale or self.ifc.detached_broken) and not self.conn.in_transaction:   # 되돌리기 뒤: 다시 연 것과 같은 투영을 로그에서 만든다(_mark_stale)
            if self._keeps_live():   # sync 뒤에 본다: 방금 따라잡은 다른 연결의 되돌리기까지 담는다
                return 0
            if self._ifc_stale or self.ifc.detached_broken:   # 견주다 전체 복구를 했으면 표시가 이미 없다
                self._refresh_projection()
        return self._project_pass()

    def _project_pass(self) -> int:
        """밀린 투영: 바뀐 요소의 명세와 정의를 IFC 에 맞춘다."""
        n = 0
        # 어떤 요소를 볼 것인가(W2 아흔다섯 번째 PR, baseline.md 154절). 예전에는 투영 대상 요소 전부(5만 요소 모델에서 편집 1개 뒤에도 약 5만 2천 번)에
        # ifc_spec 을 물어 스탬프를 견줬다. 명세 값이 달라지려면 그 노드가 먼저 "확인 필요"로 표시돼야 하므로(Graph.on_mark -> _spec_dirty),
        # 마지막 flush 뒤 표시된 요소(_spec_dirty)와 효과가 건드렸거나 스탬프를 지운 요소(_spec_todo)만 보면 전체를 훑은 것과 같다.
        # 전체로 떨어지는 경우: 열기·복구 뒤 첫 flush(_spec_full), 그래프 훅이 바뀐 경우(다른 곳이 on_mark 를 가져갔다 = 표시를 믿을 수 없다)
        full = self._spec_full or self.g.on_mark != self._spec_mark
        cand = None if full else self._spec_dirty | self._spec_todo
        if full:
            plan = ((kind, sorted(self.st.by_kind.get(kind, ()))) for kind in PROJECTED_KINDS)
        else:
            by_kind: dict[str, list] = {}
            for eid in cand:
                row = self.st.el.get(eid)
                if row is not None:   # 지워진 요소는 볼 것이 없다(지울 때 신원·스탬프는 이미 치웠다)
                    by_kind.setdefault(row["kind"], []).append(eid)
            plan = ((kind, sorted(by_kind.get(kind, ()))) for kind in PROJECTED_KINDS)
        self._spec_mode = "full" if full else "delta"
        seen = 0
        # 묶음 쓰기(W2 백 번째 PR, baseline.md 159절): 이 flush 가 새로 투영하는 요소의 층 담기·집합 관계 목록 갱신을 모았다가 투영이 끝나면(실패해도) 한 번에 쓴다.
        # 하나씩 더하면 요소마다 관계의 대상 목록 전체를 다시 쓰기 때문이다. 쓰는 순서·목록 순서는 하나씩 한 것과 같다(IfcModel.begin_bulk)
        bulk = self.ifc.begin_bulk()
        try:
            for kind, eids in plan:   # 투영 순서는 kinds.py 가 정한다(타입이 인스턴스보다 먼저: 인스턴스가 타입의 표현 지도를 가리킨다)
                for eid in eids:
                    if self.st.el[eid]["origin"] != "authored":
                        continue   # 외래·분리 요소의 형상은 IFC 가 정본이다: 투영하지 않는다(동결)
                    seen += 1
                    spec = self.g.q(Q.ifc_spec, eid)
                    stamp = self.g.nodes[(Q.ifc_spec, eid)].changed
                    if self._proj_stamp.get(eid) != stamp:
                        # 가져온 뒤 이 세션에서 한 번도 투영하지 않았고 명세가 가져올 때와 같으면, 들어온 엔티티가 이미 그 투영이다(가져오기가
                        # 클로저 해시로 확인했다). 다시 투영하면 외부 도구가 붙인 스타일·개구부 신원처럼 의도 밖의 부분이 사라지므로 그대로 둔다.
                        if (self.ifc.base_mode and eid not in self._proj_stamp and eid in self.ifc.base_ents
                                and self._import_spec.get(eid) == digest(spec)):
                            self._proj_stamp[eid] = stamp
                            continue
                        try:
                            self.ifc.project(eid, spec)
                        except BaseException as ex:
                            # 투영이 중간에 멈추면 고아 개구부·반쯤 놓인 배치가 남을 수 있다: 오염으로 표시하고 다시 만든다
                            self._taint(f"투영 {eid}", ex)
                            try:
                                self._heal()
                            except DobimError as healing_failed:
                                raise healing_failed from ex
                            raise
                        self._proj_stamp[eid] = stamp
                        n += 1
        finally:
            if bulk:
                self._end_bulk()
        self._spec_seen = seen
        if full:   # 전체를 훑었으니 장부는 비운다(훑는 동안 쌓인 표시는 없다: 표시는 touch 에서만 생기고 touch 는 flush 맨 앞에서 끝났다)
            self._spec_dirty.clear()
            self._spec_todo.clear()
            self._spec_full = False
        else:   # 본 요소만 장부에서 뺀다(중간에 실패했으면 여기까지 오지 않아 전부 남는다: 다음 flush 가 다시 본다)
            self._spec_dirty -= cand
            self._spec_todo -= cand
        self._flush_defs()
        return n

    def _end_bulk(self) -> None:
        """묶음 쓰기를 끝내며 모아 둔 관계 목록 갱신을 쓴다. 쓰다 실패하면 IFC 가 로그와 어긋났을 수 있으므로 오염으로 표시하고 다시 만든다
        (투영 중 실패로 이미 다시 만들었다면 self.ifc 는 새 모델이라 할 일이 없다)."""
        try:
            self.ifc.end_bulk()
        except BaseException as ex:
            self._taint("묶음 쓰기", ex)
            try:
                self._heal()
            except DobimError as healing_failed:
                raise healing_failed from ex
            raise

    def appearance_map(self) -> dict:
        """재료 외관 정의 행(matdef) -> {재료 이름: (r, g, b, 투명도, 광택)}. 정의가 없으면 빈 표(IFC 는 18단계 그대로)."""
        from dobim_core import appearance as AP
        return {self.st.el[i]["params"]["name"]: AP.appearance_key(self.st.el[i]["params"]) for i in sorted(self.st.by_kind.get("matdef", ()))}

    def walltype_map(self) -> dict:
        """벽 유형 행(walltype) -> {유형 id: (이름, 기능, 두께, 층 구성 ((재료, 두께), ...), 그 유형을 쓰는 IFC 벽 id 들)}. 유형이 없으면 빈 표.
        저작·투영된 벽만 센다(외래·분리 벽은 의도의 유형을 IFC 에 걸지 않는다)."""
        tids = self.st.by_kind.get("walltype")
        if not tids:
            return {}
        out = {}
        for t in sorted(tids):
            p = self.st.el[t]["params"]
            walls = tuple(w for w in self.st.inn.get(("of_type", t), ()) if w in self.ifc.ents and self.st.el[w]["origin"] == "authored")
            layers = tuple((x["material"], float(x["thickness"])) for x in p.get("layers", ()))
            out[t] = (p["name"], p.get("function"), float(p["thickness"]), layers, walls)
        return out

    def rooftype_map(self) -> dict:
        """지붕 유형 행(rooftype, W2 여덟 번째 PR) -> {유형 id: (이름, 기능, 두께, 층 구성, 그 유형을 쓰는 IFC 지붕 id 들)}. 유형이 없으면 빈 표."""
        tids = self.st.by_kind.get("rooftype")
        if not tids:
            return {}
        out = {}
        for t in sorted(tids):
            p = self.st.el[t]["params"]
            roofs = tuple(sorted(r for r in self.st.inn.get(("of_type", t), ()) if r in self.ifc.ents and self.st.el[r]["origin"] == "authored"))
            layers = tuple((x["material"], float(x["thickness"])) for x in p.get("layers", ()))
            out[t] = (p["name"], p.get("function"), float(p["thickness"]), layers, roofs)
        return out

    def railtype_map(self) -> dict:
        """난간 유형 행(railtype, W2 열세 번째 PR) -> {유형 id: (이름, 발루스터 있음, 그 유형을 쓰는 IFC 난간 id 들)}. 유형이 없으면 빈 표."""
        tids = self.st.by_kind.get("railtype")
        if not tids:
            return {}
        out = {}
        for t in sorted(tids):
            p = self.st.el[t]["params"]
            rails = tuple(sorted(r for r in self.st.inn.get(("of_type", t), ()) if r in self.ifc.ents and self.st.el[r]["origin"] == "authored"))
            out[t] = (p["name"], "baluster" in p["parts"], rails)
        return out

    def fndtype_map(self) -> dict:
        """기초 유형 행(fndtype, W2 스물아홉 번째 PR) -> {유형 id: (이름, 형식, 그 유형을 쓰는 IFC 기초 id 들)}. 유형이 없으면 빈 표."""
        tids = self.st.by_kind.get("fndtype")
        if not tids:
            return {}
        out = {}
        for t in sorted(tids):
            p = self.st.el[t]["params"]
            fnds = tuple(sorted(f for f in self.st.inn.get(("of_type", t), ()) if f in self.ifc.ents and self.st.el[f]["origin"] == "authored"))
            out[t] = (p["name"], p["form"], fnds)
        return out

    def beamtype_map(self) -> dict:
        """보 유형 행(beamtype, W2 열다섯 번째 PR) -> {유형 id: (이름, 그 유형을 쓰는 IFC 보 id 들, 재료 묶음 또는 None)}. 유형이 없으면 빈 표.
        재료 묶음(W2 열여덟 번째 PR) = (재료 이름, 단면 표기, 단면 (키, 값) 들): 유형 재료가 있을 때만(IfcBeamType 의 IfcMaterialProfileSet)."""
        tids = self.st.by_kind.get("beamtype")
        if not tids:
            return {}
        out = {}
        for t in sorted(tids):
            beams = tuple(sorted(b for b in self.st.inn.get(("of_type", t), ()) if b in self.ifc.ents and self.st.el[b]["origin"] == "authored"
                                 and not self.st.el[b]["params"].get("brace")))   # 가새(W2 스물네 번째 PR)는 IfcMemberType 로 묶는다(braces_map)
            tp = self.st.el[t]["params"]
            mat = (tp["material"], BM.section_label(tp["section"]), tuple(sorted(tp["section"].items()))) if "material" in tp else None
            out[t] = (tp["name"], beams, mat)
        return out

    def bracetype_map(self) -> dict:
        """가새(brace 표식이 있는 보, W2 스물네 번째 PR)가 쓰는 보 유형 -> {유형 id: (이름, 그 유형을 쓰는 IFC 가새 id 들, 재료 묶음 또는 None)}.
        IfcMemberType(PredefinedType BRACE)로 투영한다. 가새가 없으면 빈 표."""
        out = {}
        for t in sorted(self.st.by_kind.get("beamtype", ())):
            braces = tuple(sorted(b for b in self.st.inn.get(("of_type", t), ()) if b in self.ifc.ents and self.st.el[b]["origin"] == "authored"
                                  and self.st.el[b]["params"].get("brace")))
            if not braces:
                continue
            tp = self.st.el[t]["params"]
            mat = (tp["material"], BM.section_label(tp["section"]), tuple(sorted(tp["section"].items()))) if "material" in tp else None
            out[t] = (tp["name"], braces, mat)
        return out

    def grid_map(self) -> dict:
        """통심선 행 -> {id: (기호, 선분, 원호 정보 또는 None)}(W2 열 번째 PR, IfcGrid 투영). 없으면 빈 표."""
        from dobim_core import arcgeom as AG
        out = {}
        for gid in sorted(self.st.by_kind.get("grid", ())):
            p = self.st.el[gid]["params"]
            out[gid] = (p["name"], tuple(p["line"]), AG.info(p["line"], p["arc"]) if "arc" in p else None)
        return out

    def group_maps(self) -> tuple:
        """(모델 그룹 배치 {id: (이름, 정의 이름, 부속 id 들)}, 조립품 {id: (이름, 유형, 층 id 또는 None, 부속 id 들)}) (W2 열한 번째 PR). 없으면 빈 표.
        저작·투영된 부속만 싣는다(외래·분리 요소는 의도의 묶음을 IFC 에 걸지 않는다). 그룹 부속은 부속 번호 순서다."""
        st = self.st
        groups, asms = {}, {}
        for gid in sorted(st.by_kind.get("mgroup", ())):
            p = st.el[gid]["params"]
            t = st.el.get(p["type"])
            ms = tuple(m for _k, m in sorted(zip(p["keys"], p["members"])) if m in st.el and st.el[m]["origin"] == "authored")
            groups[gid] = (p["name"], t["params"]["name"] if t is not None and t["kind"] == "mgtype" else p["name"], ms)
        for aid in sorted(st.by_kind.get("assembly", ())):
            p = st.el[aid]["params"]
            ms = tuple(m for m in p["members"] if m in st.el and st.el[m]["origin"] == "authored")
            lv = next((st.out.get(("on_level", m), [None])[0] for m in ms if st.out.get(("on_level", m))), None)
            asms[aid] = (p["name"], p["type"], lv, ms)
        return groups, asms

    def _is_authored(self, eid) -> bool:
        r = self.st.el.get(eid)
        return r is not None and r["origin"] == "authored"

    def wallconn_map(self) -> dict:
        """벽 조인 -> {(작은 벽 id, 큰 벽 id): (작은 벽 쪽 끝, 큰 벽 쪽 끝)}(W2 아흔두 번째 PR, IfcRelConnectsPathElements 투영). 끝 = ATSTART|ATEND|ATPATH.
        저작·투영된 벽끼리, 내보낼 연결인 조인만 싣는다(commands.join_conn: 교점이 없거나 벽 밖인 조인은 뺀다). 조인이 없으면 빈 표.
        쌍마다 결과를 두 벽 행(불변)에 묶어 기억한다: 행이 그대로면 다시 계산하지 않는다."""
        st = self.st
        walls = st.by_kind.get("wall")
        if not walls:
            self._wc_memo = {}
            return {}
        rel = st.out
        old, memo, res = self._wc_memo, {}, {}
        for lo in walls:
            dsts = rel.get(("joins", lo))
            if not dsts:
                continue
            for hi in dsts:
                self._wc_pair((lo, hi), old, memo, res)
        self._wc_memo = memo
        return res

    def _wc_pair(self, key: tuple, old: dict, memo: dict, res: dict) -> None:
        """조인 쌍 key = (src, dst) 하나의 연결 표 값을 계산해 memo·res 에 더한다(내보낼 연결이 아니면 res 에 더하지 않고, 조인·저작·투영 조건을 못 채우면 memo 에도 더하지 않는다).
        전체 계산(wallconn_map)과 증분 계산(wallconn_update)이 같은 이 함수를 쓴다: 한 쌍의 값은 어느 길로 구해도 같다."""
        st = self.st
        lo, hi = key
        rl, rh = st.el.get(lo), st.el.get(hi)
        if rl is None or rl["kind"] != "wall" or rl["origin"] != "authored" or lo not in self.ifc.ents:
            return
        if rh is None or rh["origin"] != "authored" or hi not in self.ifc.ents:
            return
        from dobim_core import commands as C   # 지연 import: 조인이 있을 때만 쓴다(commands 가 엔진을 import 한다)
        hit = old.get(key)
        v = hit[2] if hit is not None and hit[0] is rl and hit[1] is rh else C.join_conn(lo, rl["params"], hi, rh["params"])
        memo[key] = (rl, rh, v)
        if v is not None:
            if st.jt and (hi, lo) in st.jt and C._is_corner(lo, rl["params"], hi, rh["params"]):   # 접합 순서를 정한 L 모서리: 큰 id 벽이 닫는다(RelatedPriorities 가 더 높다). 정하지 않은 쌍은 이전 값 그대로(우선순위 빈 목록)
                v = (v[0], v[1], (0,) * _wc_layers(rl["params"]), (100,) * _wc_layers(rh["params"]))
            res[key] = v

    # 넓은 변경의 기준(W2 아흔네 번째 PR): 바뀐 벽·쌍이 max(WC_WIDE_MIN, 벽 수 / WC_WIDE_DIV) 개를 넘으면 전체를 다시 계산한다.
    # 증분은 바뀐 것마다 조인 목록을 찾아 쌍을 다시 보고(전체는 벽마다 한 번 훑는다) 어느 쪽이든 결과가 같아 기준은 속도만 정한다.
    # 5만 합성(벽 21,120)에서 잰 교차점이 바뀐 벽 약 1만 개(벽 수의 절반)라 2 로 둔다(baseline.md 153.4)
    WC_WIDE_MIN = 64
    WC_WIDE_DIV = 2

    def wallconn_update(self) -> tuple:
        """flush 가 쓸 벽 조인 연결 표를 맞춘다: (표, 다시 본 쌍 집합 또는 None(전체), 행이 바뀐 벽 집합 또는 None).
        전체를 계산하는 경우(열기·복구 뒤 첫 flush, 벽이 하나도 없음, 넓은 변경)는 wallconn_map 과 같고 둘째·셋째가 None 이다.
        아니면 지난 flush 의 표(_wc_res)에서 마지막 flush 뒤 바뀐 벽(_wc_dirty)·조인 쌍(_wc_touch)이 낀 쌍만 다시 계산한다.
        표는 어느 길로 구해도 wallconn_map() 과 같다(시험이 무작위 편집 열로 대조한다). 바뀐 목록은 flush 가 끝난 뒤에야 비운다(wallconn_commit)."""
        st = self.st
        walls = st.by_kind.get("wall")
        res = self._wc_res
        dirty, touch = self._wc_dirty, self._wc_touch
        self._wc_res = None   # 이 flush 의 동기화가 끝까지 가야(wallconn_commit) 표를 믿는다: 중간에 실패하면 다음 flush 는 전체를 계산한다
        if res is None or not walls or len(dirty) + len(touch) > max(self.WC_WIDE_MIN, len(walls) // self.WC_WIDE_DIV):
            self._wc_mode = "full" if walls else "none"
            return self.wallconn_map(), None, None
        rel_out, rel_in = st.out, st.inn
        cand = set(touch)
        for w in dirty:   # 행이 바뀐 벽이 낀 지금의 조인 쌍(관계가 그대로여도 끝 종류가 달라질 수 있다). 풀린 쌍은 touch 에 이미 있다
            for d in rel_out.get(("joins", w), ()):
                cand.add((w, d))
            for s in rel_in.get(("joins", w), ()):
                cand.add((s, w))
        memo = self._wc_memo
        for key in cand:
            res.pop(key, None)
            old = {key: memo.pop(key)} if key in memo else {}   # 행 객체 기억은 _wc_pair 가 읽고 다시 쓴다(조건을 못 채우면 기억도 지운다)
            if key[1] in rel_out.get(("joins", key[0]), ()):   # 조인 관계가 지금도 있는 쌍만(없으면 전체 계산에도 없다)
                self._wc_pair(key, old, memo, res)
        self._wc_mode = "delta"
        return res, cand, set(dirty)

    def wallconn_commit(self, res: dict) -> None:
        """벽 조인 연결 동기화가 끝났다: 표를 믿고 바뀐 목록을 비운다."""
        self._wc_res = res
        self._wc_dirty = set()
        self._wc_touch = set()

    def georef_want(self):
        """공유 좌표 행(pcoords, W2 마흔다섯 번째 PR) -> IFC 에 맞출 설정 (동, 북, 고도, 진북 각, 좌표계 이름, 위도, 경도) 또는 None(행 없음).
        위도·경도는 프로젝트 위치(W2 쉰 번째 PR)이고 없으면 None 이다."""
        r = self.st.el.get(PCO.ID)
        if r is None:
            return None
        e = PCO.effective(r["params"])
        return (e["east"], e["north"], e["elevation"], e["north_angle"], e["crs"], e.get("latitude"), e.get("longitude"))

    def _flush_defs(self) -> None:
        """뷰·치수·태그의 정의를 IFC 프로젝트 속성셋에 맞춘다(ADR-0015). 정의가 없으면 아무것도 하지 않는다(IFC 가 그대로다).
        행은 불변이라 같은 객체면 텍스트를 다시 만들지 않는다. 바뀐 정의의 속성만 쓴다."""
        old, cache = self._defs_cache, {}
        for kind in VD.DEF_KINDS:
            for eid in self.st.by_kind.get(kind, ()):
                row = self.st.el[eid]
                hit = old.get(eid)
                cache[eid] = hit if hit is not None and hit[0] is row else (row, VD.def_text(eid, row))
        self._defs_cache = cache
        try:
            self.ifc.sync_defs({eid: t for eid, (_, t) in cache.items()})
            self.ifc.set_appearance(self.appearance_map())   # 재료 외관 정의(W2 다섯 번째 PR): 값이 바뀐 재료의 IFC 표면 스타일만 다시 붙인다
            self.ifc.sync_wall_types(self.walltype_map())   # 벽 유형(W2 일곱 번째 PR): IfcWallType·층 집합·타입 지정 관계. 유형이 없으면 아무것도 하지 않는다
            self.ifc.sync_roof_types(self.rooftype_map())   # 지붕 유형(W2 여덟 번째 PR): IfcRoofType. 유형이 없으면 아무것도 하지 않는다
            self.ifc.sync_rail_types(self.railtype_map())   # 난간 유형(W2 열세 번째 PR): IfcRailingType. 유형이 없으면 아무것도 하지 않는다
            self.ifc.sync_beam_types(self.beamtype_map(), self.bracetype_map())   # 보 유형(W2 열다섯 번째 PR): IfcBeamType. 유형이 없으면 아무것도 하지 않는다
            self.ifc.sync_foundation_types(self.fndtype_map())   # 기초 유형(W2 스물아홉 번째 PR): IfcFootingType. 유형이 없으면 아무것도 하지 않는다
            self.ifc.sync_grids(self.grid_map())   # 통심선 IfcGrid(W2 열 번째 PR, ARC-38). 통심선이 없으면 아무것도 하지 않는다
            self.ifc.sync_groups(*self.group_maps())   # 모델 그룹 IfcGroup·조립품 IfcElementAssembly(W2 열한 번째 PR). 없으면 아무것도 하지 않는다
            want, touched, dirty = self.wallconn_update()   # 벽 조인 IfcRelConnectsPathElements(W2 아흔두 번째 PR). 조인이 없으면 아무것도 하지 않는다. 바뀐 벽·쌍만 다시 맞춘다(W2 아흔네 번째 PR)
            self.ifc.sync_wall_connects(want, self._is_authored, touched, dirty)
            self.wallconn_commit(want)
            self.ifc.sync_georef(self.georef_want())   # 공유 좌표 IfcMapConversion·TrueNorth(W2 마흔다섯 번째 PR, COL-06). 행이 없으면 아무것도 하지 않는다
        except BaseException as ex:
            self._taint("정의 속성", ex)
            try:
                self._heal()
            except DobimError as healing_failed:
                raise healing_failed from ex
            raise

    # ------------------------------------------------------------ 해시 (정규화된 의미 해시)
    def state_dump(self) -> dict:
        self.sync()
        ids = sorted(self.st.el)
        real = [i for i in ids if self.st.el[i]["kind"] not in Q.NON_IFC_KINDS]
        # 속성·재료는 관계를 한 번 훑는 일괄 읽기로 읽는다(값은 요소마다 get_psets·get_material 을 부른 것과 같다, W2 백열세 번째 PR).
        # IFC 에 없는 요소는 요소마다 읽을 때 실패했으므로(투영이 어긋난 것) 일괄 읽기가 빈 값으로 감추지 않게 먼저 확인한다
        for i in real:
            self.ifc.ents[i]
        layered = {i for i in real if self.st.el[i]["kind"] in ("wall", "slab", "roof") and "layers" in self.st.el[i]["params"]}
        plain_ids = [i for i in real if i not in layered]
        try:
            psets = self.ifc.psets_bulk(real)
            mats = self.ifc.materials_bulk(plain_ids)
        except Exception:   # noqa: BLE001  결함 파일(관계 대상이 객체 목록이 아님 등): 일괄 훑기가 못 읽는 모양이면 요소마다 읽는다(이전과 같은 결과·같은 실패)
            psets = {i: self.ifc.get_psets(i) for i in real}
            mats = {i: self.ifc.get_material(i) for i in plain_ids}
        mats.update((i, self._material_label(i)) for i in layered)
        return {
            "elements": [[i, self.st.el[i]] for i in ids],
            "relations": self.st.relations(),
            "psets": {i: p for i in real if (p := psets[i])},
            "materials": {i: m for i in real if (m := mats[i]) is not None},
        }

    def _material_label(self, eid: str):
        """재료 이름표. 층 구성이 있는 벽·슬래브는 투영 여부와 무관하게 층 구성(의도)에서 나온다(투영이 늦어도 해시가 같다)."""
        row = self.st.el[eid]
        if row["kind"] in ("wall", "slab", "roof") and "layers" in row["params"]:
            return layers_label(row["params"]["layers"])
        return self.ifc.get_material(eid)

    def state_hash(self) -> str:
        return digest(self.state_dump())

    def derived_hash(self, reference: bool = False) -> str:
        self.sync()
        self._touch_pending()
        g = RefGraph(_Inputs(self)) if reference else self.g
        bundle = Q.derived_bundle(g, sorted(self.st.el))
        if self.st.by_kind.get("dim") or self.st.by_kind.get("tag"):   # 주석이 없으면 키를 더하지 않아 기존 파생 해시가 그대로다
            bundle["annot"] = AN.annot_bundle(g)
        return digest(bundle)

    def ifc_hash(self) -> str:
        self._verified = None
        self.flush_ifc()
        got, self._verified = self._verified, None
        if not got and self._settled and self._settled[0] == self.head and not (self._ifc_stale or self.ifc.detached_broken or self._in_mutate):
            got = self._settled[1]
        got = got or self.ifc.semantic_hash()
        if self.has_base and not (self._ifc_stale or self.ifc.detached_broken or self._in_mutate or self.conn.in_transaction):
            old = self._clean.get(self._state)
            if old is None or not (old[2] and self._direct):   # 같은 상태의 직접 쓴 적 없는 기록은 직접 쓴 투영의 것으로 덮지 않는다
                self._clean[self._state] = (got, len(self.ifc.f.entity_names()), not self._direct)   # 되돌아온 투영을 견줄 기준(_keeps_live)
        return got

    def hashes(self) -> dict:
        # IFC 해시를 먼저: 밀린 투영(flush_ifc)을 마친 뒤의 IFC 에서 state(속성·재료)와 derived(그 값을 읽는 그래프)를 구해야 부른 횟수와 무관하다
        ifc = self.ifc_hash()
        return {"rev": self.head, "state": self.state_hash(), "derived": self.derived_hash(), "ifc": ifc}

    def intent_consistency(self) -> list[str]:
        """IFC 에 복제된 DoBIM_Intent 가 의도 저장소와 일치하는지 (S0 발견 8: 낡은 의도 방지)."""
        self.flush_ifc()
        bad = []
        texts = self.ifc.intent_texts()
        for eid in sorted(self.st.el):
            if self.st.el[eid]["kind"] in Q.NON_IFC_KINDS or self.st.el[eid]["origin"] == "foreign":
                continue   # 요소 단위 IFC 투영이 없는 요소(뷰·주석: 정의는 아래에서 따로 본다)와 의도가 없는 외래 요소
            want = canon(self.g.q(Q.intent_of, eid))
            got = texts.get(eid)
            if self.has_base:   # 외부 도구가 쓴 의도 텍스트는 모양이 달라도 뜻이 같으면 일치로 본다
                try:
                    got = canon(json.loads(got))
                except (TypeError, ValueError):
                    pass
            if got != want:
                bad.append(eid)
        want_defs = {eid: t for eid, (_, t) in self._defs_cache.items()}   # flush_ifc 가 방금 맞춘 정의 텍스트: IFC 에 실려 있는 것과 같아야 한다
        got_defs = self.ifc.defs_texts()
        bad += [eid for eid in sorted(want_defs) if got_defs.get(eid) != want_defs[eid]]
        return bad
