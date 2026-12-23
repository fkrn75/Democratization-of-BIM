# SPDX-License-Identifier: MPL-2.0
"""패밀리 유형 카탈로그 커맨드(W2 마흔여섯 번째 PR, FAM-11). 읽기 규칙·형식은 family/catalog.py, 설계는 baseline.md 105절.

- family.catalog.list  카탈로그(CSV 파일·텍스트)를 읽어 유형 이름·매개변수 값 표와 오류 목록을 돌려준다. 읽기만 하고 프로젝트를 바꾸지 않는다.
                       패밀리(레시피)를 주면 머리글의 매개변수 이름·종류를 레시피와 맞춰 보고 값을 레시피의 범위·제약으로 평가한다.
- family.catalog.load  고른 유형 이름만 패밀리 유형(ftype)으로 만든다(한 번의 실행 취소 단위). 이름이 같은 유형이 이미 있으면
                       on_exists=skip(기본)은 건너뛰고 overwrite 는 그 유형의 값을 카탈로그 값으로 바꾼다(그 유형을 쓰는 인스턴스는 새 값으로 다시 평가한다).
- family.catalog.export  패밀리의 프로젝트 유형을 위 두 명령이 그대로 읽는 카탈로그 파일(.txt·.csv)로 쓴다(W2 마흔아홉 번째 PR). 프로젝트는 바꾸지 않고 파일만 쓴다
                       (schedule.export 와 같은 destructive 규칙: 확인 토큰·덮어쓰기 인자·스냅숏). 쓰기 규칙은 family/catalog.py 의 export_text.
W2 쉰다섯 번째 PR: 길이 칸의 피트·인치 분수 표기 읽기(family/catalog.py ftin_mm)·내보내기의 피트·인치 표기(length_format)·여러 레시피 version 내보내기(versions=all).
W2 쉰여덟 번째 PR: 레시피의 면적(mm2)·체적(mm3) 수 매개변수와 카탈로그 AREA·VOLUME 열(읽기·내보내기 area_unit·volume_unit, baseline.md 117절).
만들어진 유형은 family.register 가 만든 것과 같은 행이라 IFC 내보내기·가져오기·일람표·도면이 같은 길을 탄다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import hashlib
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
         summary="유형 카탈로그(CSV)를 읽어 유형 이름·매개변수 값 표와 오류 목록을 돌려준다(머리글 단위는 내부 mm·도로 환산, 길이 칸의 피트·인치 표기 3'-0 1/2\" 도 읽는다). 패밀리를 주면 열을 레시피와 맞춰 보고 값을 평가한다. 프로젝트는 바꾸지 않는다",
         args=FamilyCatalogList, needs_project=False, idempotent=True, since="0.46",
         examples=[{"text": ",width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##,is_external##YESNO##\n"
                            "D900,900,2100,NONE,no\nD1000,1000,2100,EI30,yes\nD50,50,2100,NONE,no\n", "family": "door.single"},
                   {"text": ",width##LENGTH##FEET,height##LENGTH##FEET\nD3ft,3'-0\",6' - 10 1/2\"\nD36in,36\",84 1/2\"\n", "family": "door.single"},
                   {"text": ",glass_area##AREA##SQUARE_FEET,tank##VOLUME##LITERS\nW1,12.5,200\nW2,20,350.5\n"}])
def family_catalog_list(env, a: FamilyCatalogList):
    """규칙:
    - 첫 행 머리글 `,이름##종류##단위`, 이후 행 `유형 이름,값...`. 길이·각도 값은 머리글 단위에서 내부 mm·도로 환산한다. 빈 칸은 레시피 기본값(값에 넣지 않는다)
    - 길이 칸에 `'`·`"` 가 있으면 피트·인치 표기(`3'-0 1/2"`·`2' 6"`·`36 1/2"`·`1/2"`·`-3'-6"`)로 읽어 머리글 단위와 무관하게 mm 로 환산한다(1 in = 25.4 mm 정확,
      소수 9자리 반올림). 읽을 수 없는 표기(분모 0·`1/2/3"` 등)는 그 행만 bad_value 오류다. 기호 없는 칸은 지금까지처럼 머리글 단위의 십진수다
    - 면적(AREA: SQUARE_MILLIMETERS·SQUARE_CENTIMETERS·SQUARE_METERS·SQUARE_INCHES·SQUARE_FEET)·체적(VOLUME: CUBIC_MILLIMETERS·CUBIC_CENTIMETERS·CUBIC_METERS·CUBIC_INCHES·CUBIC_FEET·
      CUBIC_YARDS·LITERS) 칸은 머리글 단위의 십진수를 내부 제곱 mm·세제곱 mm 로 환산한다(1 in = 25.4 mm 정확값). 패밀리를 주면 AREA 열은 mm2 수 매개변수에, VOLUME 열은 mm3 수 매개변수에만
      묶인다(길이·각도·단위 없는 수와 서로 바꿔 쓰면 그 열이 kind_mismatch). 칸에 단위 글자(`12 m2`)나 `'`·`"` 가 있으면 그 행만 bad_value 다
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


# ---------------------------------------------------------------- family.catalog.export
EXPORT_SKIPPED_SHOWN = 8   # export 응답에 보이는 건너뛴 유형 수
EXPORT_LOSSY_SHOWN = 8     # export 응답에 보이는 왕복 불일치 이름 수


class FamilyCatalogExport(A):
    family: CF.FamilyId = Field(description="내보낼 패밀리의 레시피 id. 프로젝트에 그 패밀리의 유형이 있어야 한다(가장 높은 version 의 레시피로 열을 정한다)")
    path: str = Field(max_length=260, description="작업 폴더 안의 .txt(Revit 유형 카탈로그와 같은 확장자) 또는 .csv 경로. 기존 파일은 overwrite=true 일 때만 덮어쓰며 덮어쓰기 전에 자동 스냅숏을 남긴다(확인 토큰 필요)")
    types: Annotated[list[Name], Field(min_length=1, max_length=CAT.MAX_ROWS)] | None = Field(
        None, description="내보낼 유형 이름 목록(그 패밀리의 유형 이름, 중복 없이). 생략하면 그 패밀리의 모든 유형. 순서는 무시한다(행은 이름의 자연 순서)")
    unit: Literal["MILLIMETERS", "CENTIMETERS", "METERS", "INCHES", "FEET"] = Field(
        "MILLIMETERS", description="길이 열의 머리글 단위(값도 이 단위로 쓴다). family.catalog.list·load 가 읽는 길이 단위만")
    angle_unit: Literal["DEGREES", "RADIANS"] = Field("DEGREES", description="각도 열의 머리글 단위")
    area_unit: Literal["SQUARE_MILLIMETERS", "SQUARE_CENTIMETERS", "SQUARE_METERS", "SQUARE_INCHES", "SQUARE_FEET"] = Field(
        "SQUARE_MILLIMETERS", description="면적 열(레시피의 mm2 수 매개변수)의 머리글 단위(값도 이 단위로 쓴다). 길이 unit 과 같은 규칙이며 기본은 내부 단위(제곱 mm). 면적 열이 없는 패밀리에서는 무시한다")
    volume_unit: Literal["CUBIC_MILLIMETERS", "CUBIC_CENTIMETERS", "CUBIC_METERS", "CUBIC_INCHES", "CUBIC_FEET", "CUBIC_YARDS", "LITERS"] = Field(
        "CUBIC_MILLIMETERS", description="체적 열(레시피의 mm3 수 매개변수)의 머리글 단위(값도 이 단위로 쓴다). 기본은 내부 단위(세제곱 mm). 체적 열이 없는 패밀리에서는 무시한다")
    bom: bool = Field(False, description="참이면 UTF-8 BOM 을 앞에 붙인다(Excel 이 UTF-8 로 여는 데 필요할 수 있다). 읽기는 BOM 을 허용한다")
    newline: Literal["crlf", "lf"] = Field("crlf", description="줄 끝: crlf(기본, 윈도우 텍스트 파일·CSV 표준) 또는 lf")
    overwrite: bool = Field(False, description="거짓이면 이미 있는 파일을 덮어쓰지 않는다. 참이면 덮어쓰며 덮어쓰기 전에 자동 스냅숏을 남긴다(확인 토큰 필요)")
    length_format: Literal["decimal", "feet_inches"] = Field(
        "decimal", description="길이 칸 표기: decimal=머리글 단위의 십진수(기본), feet_inches=피트·인치 분수 표기(`3' - 0 1/2\"`, family.catalog.list·load 가 그대로 읽는다). "
                               "분수로 쓰면 값은 가장 가까운 1/ftin_denominator 인치로 반올림되며 달라진 유형은 lossy 로 알린다")
    ftin_denominator: Literal[1, 2, 4, 8, 16, 32, 64, 128, 256] = Field(
        64, description="feet_inches 의 분모 상한(인치를 1/이 값 눈금으로 반올림): 1·2·4·...·256, 기본 64. length_format=feet_inches 일 때만 줄 수 있다")
    versions: Literal["latest", "all"] = Field(
        "latest", description="latest=가장 높은 version 의 레시피로 올라온 유형만(기본, 다른 version 유형은 건너뜀). "
                              "all=그 패밀리의 모든 version 유형을 함께 쓴다(열은 모든 version 의 유형 매개변수 합집합, 그 version 에 없는 값의 칸은 비워 읽으면 기본값). "
                              "가장 높은 version 에 없는 열이 생기면 load 에 unknown=ignore 가 필요하다")

    @model_validator(mode="after")
    def _types(self):
        if self.types is not None and len(set(self.types)) != len(self.types):
            raise ValueError("types 에 같은 이름이 두 번 있다")
        given = self.model_fields_set
        if self.length_format != "feet_inches":
            if "ftin_denominator" in given:
                raise ValueError("ftin_denominator 는 length_format=feet_inches 일 때만 줄 수 있다")
        elif "unit" in given and self.unit not in ("FEET", "INCHES"):
            raise ValueError("length_format=feet_inches 에서 길이 머리글 단위는 FEET(기본)·INCHES 만 쓴다(칸의 표기가 단위를 정한다)")
        return self

    @property
    def header_unit(self) -> str:
        """길이 머리글 단위: 피트·인치 표기는 Revit 관례대로 FEET(INCHES 를 고를 수 있다), 십진은 unit."""
        if self.length_format == "feet_inches":
            return self.unit if "unit" in self.model_fields_set else "FEET"
        return self.unit


def _export_target(ctx, a: FamilyCatalogExport):
    """.txt·.csv 만, 작업 폴더 안에서, 스냅숏 폴더·폴더·프로젝트 파일이 아닌 곳에(schedule.export 의 .csv 와 같은 검사). 기존 파일은 overwrite 여야 한다."""
    p = resolve_in_workspace(ctx.eng.workspace, a.path)
    name = p.name.lower()
    if p.suffix.lower() not in (".txt", ".csv") or any(name.endswith(x) for x in C._FORBIDDEN_SUFFIX):
        raise DobimError("PATH_DENIED", f"카탈로그는 .txt 또는 .csv 파일로만 내보낸다: {p.name}", path="/path")
    if C.SNAP_DIR.lower() in [x.lower() for x in p.parts] or p.is_dir() or ":" in p.name:
        raise DobimError("PATH_DENIED", f"쓸 수 없는 경로다: {p.name}", path="/path")
    if p.exists() and not a.overwrite:
        raise DobimError("FILE_EXISTS", f"이미 있는 파일이다: {p.name}", path="/path", hint="overwrite=true 로 덮어쓰거나 다른 이름을 쓰세요")
    return p


def _export_preview(ctx, a: FamilyCatalogExport):
    p = _export_target(ctx, a)
    C._snap_dir(p, ctx.eng.workspace)
    return {"will_write": p.name, "family": a.family, "overwrites": p.exists(), "snapshot_before_overwrite": p.exists()}


def _version_plan(ctx, r, tids: list[str], want: set[str] | None):
    """versions=all: 그 패밀리의 모든 version 유형 -> (열 정의 합집합, {유형 id: 그 유형의 Recipe}, 건너뛴 [{...}], 쓰는 유형 id 목록).
    열 정의는 그 매개변수를 유형 매개변수로 가진 가장 높은 version 의 것(같은 version 이면 레시피 해시 순). 같은 이름이 두 정의로 갈리면(종류·단위가 다름)
    가장 높은 정의와 다른 version 의 유형은 건너뛴다(param_conflict). 같은 이름의 유형이 다른 version 에 있으면 가장 높은 version 의 것만 쓴다(shadowed)."""
    st = ctx.st
    recs: dict[str, tuple] = {}   # 레시피 해시 -> (Recipe 또는 None, 레시피 version 또는 None)
    for t in tids:
        tp = st.el[t]["params"]
        h = tp["recipe_hash"]
        if h not in recs:
            try:
                rec, _ = FE.load_recipe(tp["recipe"])
                recs[h] = (rec, rec.version)
            except FamilyError:
                recs[h] = (None, None)
    order = sorted((h for h, (rec, _) in recs.items() if rec is not None), key=lambda h: (-recs[h][1], h))
    union: dict = {}
    for h in order:   # 높은 version 부터: 처음 본 정의가 열 정의
        for k, p in recs[h][0].params.items():
            if p.kind == "type":
                union.setdefault(k, p)
    heads = {k: CAT.header_of(k, p, "MILLIMETERS", "DEGREES")[1:] for k, p in union.items()}
    skipped: list[dict] = []
    picked: list[tuple[str, int, str, str]] = []   # (이름, version, 유형 id, 레시피 해시)
    for t in tids:
        tp = st.el[t]["params"]
        nm = tp["name"]
        if want is not None and nm not in want:
            continue
        rec = recs[tp["recipe_hash"]][0]
        if rec is None:
            skipped.append({"name": limits.clip_chars(nm, 40), "code": "recipe_invalid", "reason": "이 유형이 올라온 레시피를 읽을 수 없다"})
            continue
        clash = sorted(k for k, p in rec.params.items() if p.kind == "type" and CAT.header_of(k, p, "MILLIMETERS", "DEGREES")[1:] != heads[k])
        if clash:
            skipped.append({"name": limits.clip_chars(nm, 40), "code": "param_conflict",
                            "reason": f"레시피 version {rec.version} 의 {clash[0]} 가 더 높은 version 과 종류·단위가 달라 한 열에 쓸 수 없다"})
            continue
        picked.append((nm, rec.version, t, tp["recipe_hash"]))
    best: dict[str, int] = {}   # 이름 -> 그 이름 유형의 가장 높은 version
    for nm, ver, _, _ in picked:
        best[nm] = max(ver, best.get(nm, ver))
    use: list[str] = []
    for nm, ver, t, h in picked:
        if best[nm] == ver:
            use.append(t)
        else:
            skipped.append({"name": limits.clip_chars(nm, 40), "code": "shadowed",
                            "reason": f"같은 이름의 더 높은 version({best[nm]}) 유형이 있어 건너뛴다(한 줄에 하나만 쓸 수 있다)"})
    return union, {t: recs[st.el[t]["params"]["recipe_hash"]][0] for t in use}, skipped, use


def _export_rows(ctx, a: FamilyCatalogExport):
    """(Recipe, [(이름, 타입 값, 유형 id)], 다른 레시피라 건너뛴 [{...}], 여러 version 계획 또는 None). 거절 사유는 DobimError."""
    st = ctx.st
    tids = [t for t in sorted(st.by_kind.get("ftype", ())) if st.el[t]["family_id"] == a.family]
    if not tids:
        raise DobimError("NOT_FOUND", f"프로젝트에 패밀리 {a.family} 의 유형이 없다", path="/family",
                         hint="family.register 또는 family.catalog.load 로 유형을 먼저 만드세요")
    data = CF._recipe_of(ctx, a.family)
    try:
        r, _ = FE.load_recipe(data)
    except FamilyError as ex:
        raise CF._fam_error(ex) from None
    if not any(p.kind == "type" for p in r.params.values()):
        raise DobimError("CONSTRAINT", f"{r.id} 에는 유형 매개변수가 없어 카탈로그로 내보낼 값이 없다", path="/family")
    rhash = FS.recipe_hash_of(data)
    want = set(a.types) if a.types is not None else None
    rows: list[tuple[str, dict, str]] = []
    other: list[dict] = []
    seen: set[str] = set()
    plan = None
    if a.versions == "all":   # 여러 version: 열은 모든 version 의 합집합, 행은 그 version 의 레시피로 푼다
        union, recs, other, use = _version_plan(ctx, r, tids, want)
        plan = {"params": union, "recs": recs}
        for t in use:
            tp = st.el[t]["params"]
            rows.append((tp["name"], tp["type_values"], t))
        seen = {st.el[t]["params"]["name"] for t in tids}
    else:
        for t in tids:
            tp = st.el[t]["params"]
            nm = tp["name"]
            if want is not None and nm not in want:
                continue
            seen.add(nm)
            if tp["recipe_hash"] != rhash:
                other.append({"name": limits.clip_chars(nm, 40), "code": "other_recipe",
                              "reason": "다른 내용(또는 version)의 레시피로 올라온 유형이라 가장 높은 version 의 열과 맞지 않는다"})
                continue
            rows.append((nm, tp["type_values"], t))
    if want is not None and want - seen:
        miss = sorted(want - seen)
        raise DobimError("NOT_FOUND", f"그 패밀리에 없는 유형 이름이다: {', '.join(limits.clip_chars(m, 30) for m in miss[:3])}" + (" 외" if len(miss) > 3 else ""),
                         path="/types", details={"missing": [limits.clip_chars(m, 64) for m in miss[:20]], "total": len(miss)})
    count: dict[str, int] = {}
    for nm, _, _ in rows:
        count[nm] = count.get(nm, 0) + 1
    dup = sorted(n for n, c in count.items() if c > 1)
    if dup:
        raise DobimError("CONSTRAINT", f"같은 이름의 유형이 둘 이상이라 카탈로그의 한 줄로 쓸 수 없다: {', '.join(limits.clip_chars(d, 30) for d in dup[:3])}" + (" 외" if len(dup) > 3 else ""),
                         path="/types", hint="family.type.rename 으로 이름을 달리하거나 types 에서 그 이름을 빼세요",
                         details={"duplicates": [limits.clip_chars(d, 64) for d in dup[:20]], "total": len(dup)})
    if len(rows) > CAT.MAX_ROWS:
        raise DobimError("CONSTRAINT", f"유형이 {len(rows)}개라 카탈로그 상한 {CAT.MAX_ROWS}개를 넘는다", path="/types", hint="types 로 나눠 내보내세요")
    return r, rows, other, plan


@command("family.catalog.export", kind="session", risk="destructive", group="family",
         summary="패밀리의 프로젝트 유형을 유형 카탈로그(.txt·.csv)로 내보낸다(family.catalog.list·load 가 그대로 읽는 형식, 길이·각도·면적·체적 단위 선택, 길이를 피트·인치 분수 표기로, 여러 레시피 version 의 유형을 함께). 프로젝트는 바꾸지 않는다",
         args=FamilyCatalogExport, since="0.49", preview=_export_preview,
         examples=[{"family": "door.single", "path": "catalog-door.txt", "unit": "METERS", "overwrite": True},
                   {"family": "door.single", "path": "catalog-door-ftin.txt", "length_format": "feet_inches", "ftin_denominator": 32, "overwrite": True},
                   {"family": "door.single", "path": "catalog-door-all.txt", "versions": "all", "overwrite": True},
                   {"family": "door.single", "path": "catalog-door-area.txt", "area_unit": "SQUARE_METERS", "volume_unit": "LITERS", "overwrite": True}])
def family_catalog_export(ctx, a: FamilyCatalogExport):
    """규칙:
    - 열 = 레시피의 유형 매개변수를 이름 순으로(인스턴스 매개변수는 두지 않는다). 머리글 `이름##종류##단위`: mm 수 LENGTH(unit)·deg 수 ANGLE(angle_unit)·
      mm2 수 AREA(area_unit)·mm3 수 VOLUME(volume_unit)·단위 없는 수 NUMBER·정수 INTEGER·참거짓 YESNO·문자·열거 OTHER. 모든 칸을 채운다(기본값도 쓴다).
      면적·체적 칸의 글자·반올림·lossy 규칙은 길이 십진 칸과 같고 기본 머리글 단위는 내부 단위(SQUARE_MILLIMETERS·CUBIC_MILLIMETERS)다
    - 행 = 유형 이름의 자연 순서(D900 < D1000). 값은 지수 없는 십진 문자열(끝의 0 제거), 참거짓 yes/no, 문자는 CSV 따옴표 규칙. 인코딩 UTF-8(bom 선택)
    - 쓸 수 없는 유형(이름이 64자 초과·앞뒤 공백·제어 문자, 값이 칸에 안 들어감, 다른 레시피로 올라온 유형)은 건너뛰고 skipped 로 알린다. 같은 이름의 유형이 둘이면 거절(CONSTRAINT)
    - 만든 텍스트를 읽기 규칙으로 실제로 다시 읽어 값이 처음과 같은지 확인하고, 다른 유형(소수 9자리 넘는 값·앞뒤 공백 있는 문자 값)은 lossy 로 알린다
    - length_format=feet_inches: 길이 칸을 피트·인치 분수 표기(`3' - 0 1/2"`)로 쓴다(머리글 단위는 FEET 기본, 읽기는 칸의 표기가 단위를 정한다). 값은 가장 가까운
      1/ftin_denominator 인치(기본 1/64)로 반올림하고(절반은 크기가 커지는 쪽) 달라진 유형은 lossy 로, 값 개수와 최대 오차(mm)는 ftin 으로 알린다
    - versions=all: 그 패밀리의 모든 레시피 version 유형을 함께 쓴다. 열은 모든 version 유형 매개변수의 합집합(정의는 가장 높은 version 의 것), 그 유형의 version 에 없는
      매개변수의 칸은 비운다(읽으면 레시피 기본값). 같은 이름이 여러 version 에 있으면 가장 높은 version 만 쓰고, 열 종류·단위가 어긋나는 version 의 유형은 건너뛴다
    - 프로젝트(요소·이력·해시)는 바꾸지 않는다: 파일만 쓴다(schedule.export 와 같은 경로·덮어쓰기·스냅숏 규칙)"""
    p = _export_target(ctx, a)
    r, rows, other, plan = _export_rows(ctx, a)
    ftin = a.length_format == "feet_inches"
    stats: dict = {}
    if plan is None:
        sel = [(n, tv) for n, tv, _ in rows]
    else:
        sel = [(n, tv, plan["recs"][t]) for n, tv, t in rows]
    text, columns, cut, lossy = CAT.export_text(r, sel, length_unit=a.header_unit, angle_unit=a.angle_unit, newline=a.newline,
                                                length_format=a.length_format, denominator=a.ftin_denominator,
                                                params=None if plan is None else plan["params"], stats=stats,
                                                area_unit=a.area_unit, volume_unit=a.volume_unit)
    skipped = other + cut
    written = len(rows) - len(cut)
    if written <= 0:
        raise DobimError("CONSTRAINT", "내보낼 수 있는 유형이 없다", path="/types", details={"skipped": skipped[:EXPORT_SKIPPED_SHOWN], "total": len(skipped)})
    blob = (("﻿" if a.bom else "") + text).encode("utf-8")
    if len(blob) > CAT.MAX_BYTES:
        raise DobimError("CONSTRAINT", f"카탈로그가 {CAT.MAX_BYTES // 1024}KB 를 넘는다({len(blob)}바이트)", path="/types", hint="types 로 나눠 내보내세요")
    if lossy:
        why = "소수 9자리 넘는 값·앞뒤 공백이 있는 문자 값 등"
        if ftin and stats["inexact"]:
            why = f"피트·인치를 1/{a.ftin_denominator} 인치로 반올림했다(최대 오차 {stats['max_error_mm']:.4g} mm)·" + why
        if plan is not None:
            why += "·가장 높은 version 의 레시피 범위를 벗어난 값"
        ctx.warn(f"유형 {len(lossy)}개는 다시 읽으면 값이 달라진다({why}): {', '.join(limits.clip_chars(n, 30) for n in lossy[:3])}" + (" 외" if len(lossy) > 3 else ""))
    top = {k for k, p in r.params.items() if p.kind == "type"}
    extra = sorted(c["name"] for c in columns if c["name"] not in top) if plan is not None else []
    if extra:
        ctx.warn(f"열 {len(extra)}개({', '.join(limits.clip_chars(n, 20) for n in extra[:3])}{' 외' if len(extra) > 3 else ''})는 가장 높은 version({r.version}) 의 레시피에 없다: "
                 "그 레시피로 family.catalog.load·list 를 하려면 unknown=ignore 를 주세요")
    snap = C._snapshot_existing(p, ctx.eng.workspace)
    try:
        C._replace(p, lambda tmp: tmp.write_bytes(blob))
    except BaseException:
        C._drop_snapshot(p, snap, ctx.eng.workspace)
        raise
    out = {"path": p.name, "family": {"id": r.id, "name": r.name}, "unit": a.header_unit, "angle_unit": a.angle_unit,
           "encoding": "utf-8-bom" if a.bom else "utf-8", "newline": a.newline,
           "counts": {"types": written, "skipped": len(skipped), "lossy": len(lossy)},
           "columns": columns[:COLUMNS_SHOWN], "columns_total": len(columns), "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
           "rev": ctx.eng.rev, "snapshot": snap}
    if skipped:
        out["skipped"] = skipped[:EXPORT_SKIPPED_SHOWN]
    if lossy:
        out["lossy"] = [limits.clip_chars(n, 40) for n in lossy[:EXPORT_LOSSY_SHOWN]]
    if any(c["kind"] == "AREA" for c in columns):   # 면적·체적 열이 있는 패밀리만 키를 더한다(그런 열이 없으면 응답은 이전과 같다)
        out["area_unit"] = a.area_unit
    if any(c["kind"] == "VOLUME" for c in columns):
        out["volume_unit"] = a.volume_unit
    if ftin:   # 옵션을 쓴 때만 키를 더한다(기본 응답은 이전과 같다)
        out["length_format"] = "feet_inches"
        out["ftin"] = {"denominator": a.ftin_denominator, "inexact": stats["inexact"], "max_error_mm": round(stats["max_error_mm"], 6)}
    if plan is not None:
        cut_names = {s["name"] for s in cut}
        by_ver: dict[int, int] = {}
        for nm, _, t in rows:
            if limits.clip_chars(nm, 40) not in cut_names:   # 쓰지 못해 건너뛴 유형은 세지 않는다
                v = plan["recs"][t].version
                by_ver[v] = by_ver.get(v, 0) + 1
        out["versions"] = {"mode": "all", "types_by_version": {str(v): by_ver[v] for v in sorted(by_ver, reverse=True)}}
        if extra:
            out["versions"]["extra_columns"] = [limits.clip_chars(n, 40) for n in extra[:COLUMNS_SHOWN]]
    return out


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


def _plan_overwrite(ctx, tid: str, r, new_tp: dict, *, as_tid: str | None = None, tag: bool = False) -> list[tuple[str, dict, dict, dict]]:
    """덮어쓸 유형을 쓰는 인스턴스를 새 값으로 미리 다시 평가한다(아직 아무것도 쓰지 않는다). [(인스턴스 id, 새 params, 새 평가, 이전 인스턴스 속성)].
    평가·호스트 적합이 하나라도 실패하면 DobimError(그 유형은 덮어쓰지 않는다).
    as_tid: 인스턴스를 다른 유형(as_tid, 값은 new_tp)으로 바꿔 끼울 때 그 유형 id(family.type.delete 의 replace_with). 생략하면 같은 유형 tid 다.
    tag: 참이면 오류 메시지 앞에 어느 인스턴스인지 붙이고 details.instance 에 담는다."""
    old_tp = ctx.st.el[tid]["params"]
    out = []
    for d in sorted(ctx.rels_in("of_type", tid)):
        row = ctx.st.el[d]
        try:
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
            ev, host_ctx = CF._inst_geometry(ctx, new_tp, iv, host_id, p.get("offset"), p["elevation"], p["rotation"], also, d)
        except DobimError as ex:
            if not tag:
                raise
            raise DobimError(ex.code, f"인스턴스 {d}: {ex.message}", path=ex.path, hint=ex.hint, details={**(ex.details or {}), "instance": d}) from None
        try:   # 이전 속성(새 평가에 없어지는 것을 지우려고): 이전에 평가되던 인스턴스라 보통 성공한다. 실패하면 지울 것을 모른 채 넘어간다
            old_psets = FS.finst_eval(old_tp, {"values": p["values"]}, host_ctx)["psets"]["instance"]
        except FamilyError:
            old_psets = {}
        out.append((d, CF._inst_params(p["name"], as_tid or tid, iv, ev, hosted, p.get("offset"), p.get("position"), p["rotation"], p["elevation"], also), ev, old_psets))
    return out


def _apply_instances(ctx, inst: list[tuple[str, dict, dict, dict]], *, retype: tuple[str, str] | None = None) -> None:
    """_plan_overwrite 가 계획한 인스턴스를 쓴다. retype=(옛 유형 id, 새 유형 id)면 유형 관계(of_type)도 바꿔 끼운다."""
    for d, params, ev, old_psets in inst:
        ctx.put_el(d, dict(ctx.st.el[d], params=params))
        if retype is not None:
            ctx.rel("of_type", d, retype[0], False)
            ctx.rel("of_type", d, retype[1], True)
        for pset, props in sorted(ev["psets"]["instance"].items()):
            for prop, v in sorted(props.items()):
                ctx.family_prop(d, pset, prop, v)
        _stale_props(ctx, d, old_psets, ev["psets"]["instance"])


def _apply_overwrite(ctx, tid: str, r, plan, new_tp: dict, inst: list[tuple[str, dict, dict, dict]]) -> None:
    row = ctx.st.el[tid]
    old_ev = FE.evaluate(r, plan, row["params"]["type_values"], None, None)
    new_ev = FE.evaluate(r, plan, new_tp["type_values"], None, None)
    ctx.put_el(tid, dict(row, params=new_tp))
    for pset, props in sorted(new_ev["psets"]["type"].items()):
        for prop, v in sorted(props.items()):
            ctx.family_prop(tid, pset, prop, v)
    _stale_props(ctx, tid, old_ev["psets"]["type"], new_ev["psets"]["type"])
    _apply_instances(ctx, inst)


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
    - 이름이 같은 유형이 없으면 만든다(created). 값이 같은 유형이 다른 이름으로 이미 있으면 새로 만들지 않는다(reused: 유형은 내용으로 id 가 정해진다).
      같은 값인지는 유형에 지금 저장된 값으로 본다: 값을 편집해 id 와 값이 어긋난 유형도 찾고(W2 쉰두 번째 PR), 같은 값의 유형이 여럿이면 CF._content_tid 의 규칙으로 고른다
    - overwrite 가 새 값과 지금 값이 같은 다른 유형을 만들면 duplicate_values 로 거절한다(같은 기준)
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
            twins = [t for t in ctx.st.ftypes_by_value(rhash, key) if t != tid]   # 새 값과 같은 지금 값의 다른 유형이 있으면 같은 유형이 둘이 된다(값 편집으로 id 가 어긋난 유형도 본다: W2 쉰두 번째 PR)
            if twins:
                _reject(rejected, name, "duplicate_values", f"같은 값의 유형({ctx.st.el[twins[0]]['params']['name']})이 이미 있다")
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
