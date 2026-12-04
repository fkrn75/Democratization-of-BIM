# SPDX-License-Identifier: MPL-2.0
"""패밀리 유형 카탈로그 커맨드(W2 마흔여섯 번째 PR, FAM-11). 읽기 규칙·형식은 family/catalog.py, 설계는 baseline.md 105절.

- family.catalog.list  카탈로그(CSV 파일·텍스트)를 읽어 유형 이름·매개변수 값 표와 오류 목록을 돌려준다. 읽기만 하고 프로젝트를 바꾸지 않는다.
                       패밀리(레시피)를 주면 머리글의 매개변수 이름·종류를 레시피와 맞춰 보고 값을 레시피의 범위·제약으로 평가한다.
- family.catalog.load  고른 유형 이름만 패밀리 유형(ftype)으로 만든다(한 번의 실행 취소 단위). 이름이 같은 유형이 이미 있으면
                       on_exists=skip(기본)은 건너뛰고 overwrite 는 그 유형의 값을 카탈로그 값으로 바꾼다(그 유형을 쓰는 인스턴스는 새 값으로 다시 평가한다).
만들어진 유형은 family.register 가 만든 것과 같은 행이라 IFC 내보내기·가져오기·일람표·도면이 같은 길을 탄다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import commands_family as CF
from dobim_core import limits
from dobim_core.commands import A, Name, command
from dobim_core.errors import DobimError
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE
from dobim_core.family import spec as FS
from dobim_core.family.recipe import FamilyError
from dobim_core.paths import resolve_in_workspace

COLUMNS_SHOWN = 24      # 응답에 보이는 열 수(응답 크기 상한 6,000B 안에서)
ERRORS_SHOWN = 8        # 응답에 보이는 오류 수(전체 개수는 errors_total)
LOADED_SHOWN = 20       # load 응답에 보이는 처리 결과 수
REJECTED_SHOWN = 8      # load 응답에 보이는 거절 수
TYPES_MAX = 100         # load 한 번에 고르는 유형 수 상한
REASON_MAX = 140        # 거절 이유 문장 길이 상한(응답 크기)


# ---------------------------------------------------------------- 인자
class CatalogSource(A):
    catalog: str | None = Field(None, max_length=260, description="작업 폴더 안의 카탈로그 파일(.txt, CSV). 생략하고 path(레시피 파일)를 주면 그 옆의 같은 이름 .txt 를 읽는다")
    text: Annotated[str, Field(max_length=CAT.MAX_BYTES)] | None = Field(None, description="카탈로그 텍스트를 직접 넘긴다(512KB 이하). 첫 행 `,이름##종류##단위,...`, 이후 행 `유형 이름,값,...`")
    encoding: Literal["auto", "utf-8", "utf-16", "cp949"] = Field(
        "auto", description="파일 인코딩. auto 는 UTF-8(BOM 허용)·BOM 이 있는 UTF-16 만 받고 그 밖은 거절한다. 다른 인코딩이면 utf-16(BOM 없음)·cp949 를 명시한다")
    unknown: Literal["error", "ignore"] = Field(
        "error", description="레시피에 없는 매개변수 열: error=오류(기본), ignore=그 열을 무시한다(제조사·설명 같은 추가 열). 종류가 맞지 않는 열은 늘 오류다")
    family: CF.FamilyId | None = Field(None, description="기본 라이브러리의 레시피 id. 카탈로그 열을 이 패밀리의 유형 매개변수와 맞춘다")
    path: str | None = Field(None, max_length=260, description="작업 폴더 안의 레시피 .json 경로")
    recipe: dict | None = Field(None, description="레시피 JSON 객체를 직접 넘긴다(64KB 이하)")

    @model_validator(mode="after")
    def _sources(self):
        if self.catalog is not None and self.text is not None:
            raise ValueError("catalog 와 text 는 함께 줄 수 없다")
        if self.catalog is None and self.text is None and self.path is None:
            raise ValueError("catalog(파일) 또는 text(텍스트)가 필요하다(레시피 path 만 주면 그 옆의 같은 이름 .txt)")
        if sum(x is not None for x in (self.family, self.path, self.recipe)) > 1:
            raise ValueError("family, path, recipe 는 하나만 줄 수 있다")
        return self


def _has_recipe(a) -> bool:
    return any(x is not None for x in (a.family, a.path, a.recipe))


def _read(workspace, a) -> tuple[CAT.Catalog, str]:
    """카탈로그를 읽는다(텍스트 인자 또는 작업 폴더 안의 파일). 파일 전체가 못 쓰게 틀렸으면 CONSTRAINT."""
    try:
        if a.text is not None:
            text, enc = a.text, "text"
        else:
            p = resolve_in_workspace(workspace, a.catalog or str(Path(a.path).with_suffix(".txt")), must_exist=True)
            if not p.is_file():
                raise DobimError("CONSTRAINT", "파일이 아니다", path="/catalog")
            if p.stat().st_size > CAT.MAX_BYTES:
                raise ValueError(f"카탈로그가 {CAT.MAX_BYTES // 1024}KB 를 넘는다")
            text, enc = CAT.decode(p.read_bytes(), a.encoding)
        return CAT.parse(text), enc
    except ValueError as ex:
        raise DobimError("CONSTRAINT", f"카탈로그를 읽을 수 없다: {ex}", path="/catalog",
                         hint="첫 행은 `,이름##종류##단위,...`, 이후 행은 `유형 이름,값,...` 인 CSV(UTF-8·UTF-16)") from None


def _recipe(workspace, a):
    """(레시피 사전, Recipe, Plan). 구조 오류는 FAMILY_INVALID."""
    data = CF._load_source(workspace, a)
    try:
        r, plan = FE.load_recipe(data)
    except FamilyError as ex:
        raise CF._fam_error(ex) from None
    return data, r, plan


def _check_row(r, plan, values: dict) -> str | None:
    """한 행의 값을 레시피로 끝까지 평가한다(범위·제약·형상, 문 높이 규칙). 실패하면 이유 문장, 통과하면 None."""
    try:
        tv, _ = FE.resolve_values(r, values, None)
        CF._check_door(r, tv)
        FE.evaluate(r, plan, tv, None, None)
    except FamilyError as ex:
        i = ex.issues[0]
        return i.message + (f" ({i.path})" if i.path else "")
    except DobimError as ex:
        return ex.message
    return None


def _column_views(cat: CAT.Catalog, bound: list[CAT.Bound] | None, ignored: list[dict]) -> list[dict]:
    """열 요약: 머리글 이름·종류·단위, 레시피에 묶였으면 매개변수 이름, 쓸 수 있는지(ok)."""
    by_col = {b.column.index: b.param for b in bound or ()}
    skipped = {e["column"] for e in ignored}
    out = []
    for c in cat.columns:
        v = c.view()
        if c.index in by_col:
            v["param"] = by_col[c.index]
        v["ok"] = c.error is None and (bound is None or c.index in by_col)
        if c.index in skipped:
            v["ignored"] = True
        out.append(v)
    return out


def _shown(errors: list[dict]) -> list[dict]:
    return errors[:ERRORS_SHOWN]


# ---------------------------------------------------------------- family.catalog.list
class FamilyCatalogList(CatalogSource):
    limit: int = Field(100, ge=1, le=1000, description="한 번에 돌려줄 유형 수 상한. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("family.catalog.list", kind="query", risk="read", group="family",
         summary="유형 카탈로그(CSV)를 읽어 유형 이름·매개변수 값 표와 오류 목록을 돌려준다(머리글 단위는 내부 mm·도로 환산). 패밀리를 주면 열을 레시피와 맞춰 보고 값을 평가한다. 프로젝트는 바꾸지 않는다",
         args=FamilyCatalogList, needs_project=False, idempotent=True, since="0.46",
         examples=[{"text": ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##\n"
                            "D900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD50,50,2100,NONE,no\n", "family": "door.single"}])
def family_catalog_list(env, a: FamilyCatalogList):
    """규칙:
    - 첫 행 머리글 `,이름##종류##단위`, 이후 행 `유형 이름,값...`. 길이·각도 값은 머리글 단위에서 내부 mm·도로 환산한다. 빈 칸은 레시피 기본값(값에 넣지 않는다)
    - 파일 전체가 못 쓰게 틀렸으면(인코딩·CSV 구문·머리글 없음) CONSTRAINT. 열·행 하나의 문제는 errors 에 담고 나머지는 계속 읽는다
    - 패밀리(family·path·recipe)를 주면 열을 유형 매개변수에 묶고(이름은 대소문자·공백·하이픈 무시) 종류를 맞춰 보며, 행 값은 범위·열거·제약까지 평가한다"""
    r = plan = None
    if _has_recipe(a):
        _, r, plan = _recipe(env.workspace, a)
    cat, enc = _read(env.workspace, a)
    bound = None
    errors = [c.error for c in cat.columns if c.error]
    ignored: list[dict] = []
    if r is not None:
        bound, bind_errors, ignored = CAT.bind(cat, r, ignore_unknown=a.unknown == "ignore")
        errors += bind_errors
    items, row_errors = [], []
    for row in cat.rows:
        values, err = CAT.row_values(row, bound) if r is not None else CAT.plain_row_values(row, cat)
        if err is None and r is not None:
            why = _check_row(r, plan, values)
            if why:
                err = CAT.issue("invalid", why, line=row.line, name=limits.clip_chars(row.name, 40))
        if err is not None:
            row_errors.append(err)
        else:
            items.append({"name": row.name, "line": row.line, "values": values})
    errors += row_errors
    start = C._dec_cursor(a.cursor, "int") or 0
    window = items[start:start + a.limit]
    base = {"family": {"id": r.id, "name": r.name} if r is not None else None, "encoding": enc,
            "columns": _column_views(cat, bound, ignored)[:COLUMNS_SHOWN], "columns_total": len(cat.columns),
            "errors": _shown(errors), "errors_total": len(errors),
            "counts": {"types": len(cat.rows), "valid": len(items), "invalid": len(row_errors)}}
    if ignored:
        base["ignored"] = [e["name"] for e in ignored][:COLUMNS_SHOWN]
    shown, cut = C._fit(window, base=base, cursor_of=lambda i: C._enc_cursor(start + i + 1))
    more = start + len(shown) < len(items)
    return {**base, "items": shown, "page": C._page(C._enc_cursor(start + len(shown)) if more else None, len(items), cut)}


# ---------------------------------------------------------------- family.catalog.load
class FamilyCatalogLoad(CatalogSource):
    types: Annotated[list[Name], Field(min_length=1, max_length=TYPES_MAX)] = Field(description=f"불러올 유형 이름 목록(카탈로그 첫 칸의 이름, 중복 없이 {TYPES_MAX}개 이하)")
    on_exists: Literal["skip", "overwrite"] = Field(
        "skip", description="같은 패밀리에 같은 이름의 유형이 이미 있을 때: skip=건너뜀(기본), overwrite=그 유형의 값을 카탈로그 값으로 바꾼다(유형 id 는 그대로, 쓰는 인스턴스는 새 값으로 다시 평가)")

    @model_validator(mode="after")
    def _load(self):
        if len(set(self.types)) != len(self.types):
            raise ValueError("types 에 같은 이름이 두 번 있다")
        if not _has_recipe(self):
            raise ValueError("family, path, recipe 중 하나가 필요하다(유형을 만들 패밀리)")
        return self


def _find_existing(ctx, family_id: str, name: str) -> list[str]:
    """같은 패밀리(레시피 id)에 같은 이름의 유형 id 목록(id 순)."""
    st = ctx.st
    return [t for t in sorted(st.by_kind.get("ftype", ())) if st.el[t]["family_id"] == family_id and st.el[t]["params"]["name"] == name]


def _reject(out: list, name: str, code: str, reason: str) -> None:
    out.append({"name": limits.clip_chars(name, 40), "code": code, "reason": limits.clip_chars(reason, REASON_MAX)})


def _stale_props(ctx, tid: str, old: dict, new: dict) -> None:
    """이전 평가에는 있었는데 새 평가에는 없는 속성(레시피의 when 이 거짓이 된 것)을 지운다. 사용자가 따로 단 속성은 건드리지 않는다."""
    for pset, props in sorted(old.items()):
        for prop in sorted(props):
            if prop not in new.get(pset, {}):
                ctx.set_prop(tid, pset, prop, None)


def _plan_overwrite(ctx, tid: str, r, new_tp: dict) -> list[tuple[str, dict, dict, dict]]:
    """덮어쓸 유형을 쓰는 인스턴스를 새 값으로 미리 다시 평가한다(아직 아무것도 쓰지 않는다). [(인스턴스 id, 새 params, 새 평가, 이전 인스턴스 속성)].
    평가·호스트 적합이 하나라도 실패하면 DobimError(그 유형은 덮어쓰지 않는다)."""
    old_tp = ctx.st.el[tid]["params"]
    out = []
    for d in sorted(ctx.rels_in("of_type", tid)):
        row = ctx.st.el[d]
        if row["origin"] != "authored":
            raise DobimError("ELEMENT_FROZEN", f"덮어쓸 유형을 쓰는 인스턴스 {d} 가 저작이 아니다", path="/types")
        p = row["params"]
        hosted = "offset" in p
        try:
            _, iv = FE.resolve_values(r, new_tp["type_values"], p["values"])
        except FamilyError as ex:
            raise CF._fam_error(ex, "인스턴스") from None
        host_id = ctx.rels_in("hosts", d)[0] if hosted else None
        also = tuple(p.get("also_cuts", ()))
        ev, host_ctx = CF._inst_geometry(ctx, new_tp, iv, host_id, p.get("offset"), p["elevation"], p["rotation"], also)
        try:   # 이전 속성(새 평가에 없어지는 것을 지우려고): 이전에 평가되던 인스턴스라 보통 성공한다. 실패하면 지울 것을 모른 채 넘어간다
            old_psets = FS.finst_eval(old_tp, {"values": p["values"]}, host_ctx)["psets"]["instance"]
        except FamilyError:
            old_psets = {}
        out.append((d, CF._inst_params(p["name"], tid, iv, ev, hosted, p.get("offset"), p.get("position"), p["rotation"], p["elevation"], also), ev, old_psets))
    return out


def _apply_overwrite(ctx, tid: str, r, plan, new_tp: dict, inst: list[tuple[str, dict, dict, dict]]) -> None:
    row = ctx.st.el[tid]
    old_ev = FE.evaluate(r, plan, row["params"]["type_values"], None, None)
    new_ev = FE.evaluate(r, plan, new_tp["type_values"], None, None)
    ctx.put_el(tid, dict(row, params=new_tp))
    for pset, props in sorted(new_ev["psets"]["type"].items()):
        for prop, v in sorted(props.items()):
            ctx.set_prop(tid, pset, prop, v)
    _stale_props(ctx, tid, old_ev["psets"]["type"], new_ev["psets"]["type"])
    for d, params, ev, old_psets in inst:
        ctx.put_el(d, dict(ctx.st.el[d], params=params))
        for pset, props in sorted(ev["psets"]["instance"].items()):
            for prop, v in sorted(props.items()):
                ctx.set_prop(d, pset, prop, v)
        _stale_props(ctx, d, old_psets, ev["psets"]["instance"])


@command("family.catalog.load", kind="mutation", risk="write", group="family",
         summary="유형 카탈로그에서 고른 유형 이름만 패밀리 유형으로 만든다(한 번의 실행 취소 단위). 같은 이름의 유형이 이미 있으면 on_exists 정책(건너뜀·덮어씀)에 따른다",
         args=FamilyCatalogLoad, since="0.46",
         examples=[{"text": ",width##LENGTH##METERS,height##LENGTH##METERS,mullions##INTEGER##\n"
                            "카탈로그 창 A,1.2,1.5,1\n카탈로그 창 B,1.8,1.5,2\n카탈로그 창 C,2.4,1.5,3\n", "family": "window.fixed", "types": ["카탈로그 창 A", "카탈로그 창 B"]}])
def family_catalog_load(ctx, a: FamilyCatalogLoad):
    """규칙:
    - 카탈로그를 family.catalog.list 와 같은 규칙으로 읽는다. 열 수준 오류(없는 매개변수·인스턴스 매개변수·종류 불일치·머리글)가 있으면
      아무것도 만들지 않고 FAMILY_INVALID 로 거절한다(unknown=ignore 면 레시피에 없는 열만 무시). 행 수준 오류는 그 행만 rejected 에 넣고 나머지는 계속한다
    - 고른 이름이 카탈로그에 없으면 rejected(not_found). 값은 레시피의 범위·제약·형상을 모두 통과해야 한다(invalid)
    - 이름이 같은 유형이 없으면 만든다(created). 값이 같은 유형이 다른 이름으로 이미 있으면 새로 만들지 않는다(reused: 유형은 내용으로 id 가 정해진다)
    - 이름이 같은 유형이 있고 값도 같으면 unchanged. 값이 다르면 skip 은 건너뛰고(skipped) overwrite 는 값을 바꾼다(overwritten). 덮어쓰는 유형을 쓰는 인스턴스는
      새 값으로 다시 평가하고 호스트에 맞지 않으면 그 유형만 거절한다(instances_invalid). 다른 레시피(내용·version)로 올라온 유형·가져온(외래) 유형은 덮어쓰지 않는다"""
    data, r, plan = _recipe(ctx.eng.workspace, a)
    if a.family is None:   # 사용자 레시피(path·recipe)는 family.register 와 같은 판정을 거친다. 기본 라이브러리는 시험이 지킨다
        CF._gate_recipe(data)
    cat, _ = _read(ctx.eng.workspace, a)
    bound, col_errors, ignored = CAT.bind(cat, r, ignore_unknown=a.unknown == "ignore")
    col_errors = [c.error for c in cat.columns if c.error] + col_errors
    if col_errors:
        first = col_errors[0]
        raise DobimError("FAMILY_INVALID", f"카탈로그 열이 패밀리 {r.id} 와 맞지 않는다: {first['message']}", path="/catalog",
                         hint="머리글의 매개변수 이름·종류를 레시피에 맞추세요. 레시피에 없는 열은 unknown=ignore 로 무시할 수 있다(family.catalog.list 로 전체 오류를 보세요)",
                         details={"total": len(col_errors), "issues": col_errors[:5]})
    for e in ignored:
        ctx.warn(f"카탈로그 열 {e['name']} 은 레시피에 없어 무시했다")
    by_name = {row.name: row for row in cat.rows if not (row.error and row.error["code"] == "duplicate_name")}
    rhash = FS.recipe_hash_of(data)
    plain = SimpleNamespace(type_values={}, transoms=None, bays=None, cols=None)
    loaded: list[dict] = []
    rejected: list[dict] = []
    counts = dict.fromkeys(("created", "overwritten", "unchanged", "skipped", "reused"), 0)
    warned = False
    for name in a.types:
        row = by_name.get(name)
        if row is None:
            _reject(rejected, name, "not_found", "카탈로그에 이 이름의 유형이 없다")
            continue
        values, err = CAT.row_values(row, bound)
        if err is not None:
            _reject(rejected, name, err["code"], err["message"])
            continue
        try:
            tv, _ = FE.resolve_values(r, values, None)
            CF._check_type(r, plan, tv, plain)
            FE.evaluate(r, plan, tv, None, None)
        except FamilyError as ex:
            _reject(rejected, name, "invalid", f"레시피로 평가하지 못했다: {ex.issues[0].message}")
            continue
        except DobimError as ex:
            _reject(rejected, name, "invalid", f"레시피로 평가하지 못했다: {ex.message}")
            continue
        key = FE.canon(tv)
        same = _find_existing(ctx, r.id, name)
        status, tid = "created", None
        if same:
            tid = same[0]
            tp = ctx.st.el[tid]["params"]
            if len(same) == 1 and tp["recipe_hash"] == rhash and FE.canon(tp["type_values"]) == key:
                status = "unchanged"
            elif a.on_exists == "skip":
                status = "skipped"
            elif len(same) > 1:
                _reject(rejected, name, "ambiguous_name", f"같은 이름의 유형이 {len(same)}개라 덮어쓸 대상을 정할 수 없다")
                continue
            elif tp["recipe_hash"] != rhash:
                _reject(rejected, name, "other_recipe", "다른 내용(또는 version)의 레시피로 올라온 유형이라 덮어쓰지 않는다")
                continue
            elif ctx.st.el[tid]["origin"] != "authored":
                _reject(rejected, name, "frozen", "가져온(외래·분리) 유형이라 덮어쓰지 않는다")
                continue
            else:
                status = "overwritten"
        if status == "created":
            tid = CF._content_tid(ctx, rhash, tv)   # 같은 내용의 저작 타입이 있으면 그 id, 없으면 비어 있는 새 id
            if tid in ctx.st.el:
                status = "reused"
            else:
                if not warned:
                    CF._warn_same_id(ctx, r, rhash)
                    warned = True
                CF._make_type(ctx, tid, data, r, plan, tv, name)
        elif status == "overwritten":
            twin = CF._content_tid(ctx, rhash, tv)   # 새 값과 같은 내용의 다른 유형이 있으면 같은 유형이 둘이 된다
            if twin != tid and twin in ctx.st.el:
                _reject(rejected, name, "duplicate_values", f"같은 값의 유형({ctx.st.el[twin]['params']['name']})이 이미 있다")
                continue
            new_tp = dict(ctx.st.el[tid]["params"], name=name, type_values=tv)
            try:
                inst = _plan_overwrite(ctx, tid, r, new_tp)
            except DobimError as ex:
                _reject(rejected, name, "instances_invalid", f"이 유형을 쓰는 인스턴스가 새 값을 받아들이지 못한다: {ex.message}")
                continue
            _apply_overwrite(ctx, tid, r, plan, new_tp, inst)
        counts[status] += 1
        entry = {"name": limits.clip_chars(name, 40), "type": tid, "status": status}
        if status == "reused":   # 값이 같은 유형이 다른 이름으로 이미 있다: 새로 만들지 않고 그 유형을 가리킨다
            entry["as"] = limits.clip_chars(ctx.st.el[tid]["params"]["name"], 40)
        loaded.append(entry)
    out = {"family": r.id, "counts": {**counts, "rejected": len(rejected)}, "loaded": loaded[:LOADED_SHOWN], "rejected": rejected[:REJECTED_SHOWN]}
    if len(loaded) > LOADED_SHOWN or len(rejected) > REJECTED_SHOWN:
        out["truncated"] = True
    return out
