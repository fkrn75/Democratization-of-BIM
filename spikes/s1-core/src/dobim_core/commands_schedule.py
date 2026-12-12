# SPDX-License-Identifier: MPL-2.0
"""범용 일람표 커맨드(W1: DOC-07 모든 범주·DOC-08 필터/정렬/그룹/합계·DOC-09 계산 필드·DOC-10 재료 물량·DOC-13/IO-12 CSV).

schedule.categories : 범주 목록·요소 수·쓸 수 있는 필드
schedule.table      : 범주 하나의 일람표(필드 선택·계산 필드·필터·정렬·그룹·합계·단위)
schedule.takeoff    : 재료 물량(범주·레벨·재료별 면적·부피, 층 구성은 층마다)
schedule.export     : 일람표·재료 물량을 CSV 또는 일람표 시트(SVG·PDF·PNG)로 내보낸다

기존 schedule.rows·schedule.summary(문·벽)는 그대로다(응답·T0 상태 불변). 행 계산은 schedules.py(순수 질의)가 한다.
시트 그리기는 sheet.py 의 Sheet·표제란과 sheet_tables.draw_table 을 그대로 쓰고 공용 도면 파일은 고치지 않는다.
"""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import punits as PU
from dobim_core import schedopt as SOP
from dobim_core import schedules as S
from dobim_core import spaceredund as SR
from dobim_core.commands import A, Name, OptionScope, Text, command
from dobim_core.errors import DobimError

REDUNDANT_MAX = 200   # 응답에 싣는 중복 실 개수 상한(넘으면 앞에서부터 싣고 redundant_count 로 전체 수를 알린다)

Category = Literal["walls", "doors", "windows", "floors", "roofs", "ceilings", "finishes", "stairs", "railings", "columns", "beams", "foundations", "pads",
                   "rooms", "elevators", "plumbing_fixtures", "furniture", "piping", "ducts", "mechanical", "electrical",
                   "fire_protection", "generic"]
TableCategory = Literal["walls", "doors", "windows", "floors", "roofs", "ceilings", "finishes", "stairs", "railings", "columns", "beams", "foundations", "pads",
                        "rooms", "elevators", "plumbing_fixtures", "furniture", "piping", "ducts", "mechanical", "electrical",
                        "fire_protection", "generic", "multi"]   # multi: 다중 범주 일람표(W2 서른아홉 번째 PR, DOC-11)
FieldName = Name


class CalcField(A):
    name: Name = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", description="계산 필드 이름(영문·숫자·_). 기존 필드 이름과 겹치면 안 된다")
    expr: Text = Field(description="산식: 수·필드 이름·+ - * /·괄호. 예: 'area * 1.1', 'width * height / 1000000'. 빈 칸·0 나누기는 빈 값")


class Filter(A):
    field: FieldName
    op: Literal["eq", "ne", "lt", "le", "gt", "ge", "contains", "empty", "not_empty"] = "eq"
    value: str | float | bool | None = Field(None, description="비교 값(empty·not_empty 는 쓰지 않는다). 수 필드는 수로 비교, 나머지는 문자열로 비교")


class SortKey(A):
    field: FieldName
    desc: bool = False


class TableSpec(OptionScope):
    category: TableCategory = Field(description="일람표 범주(schedule.categories 가 목록·요소 수를 준다). multi 는 여러 범주를 한 표에 모으는 다중 범주 일람표로 categories 가 필요하고 "
                                                "모든 범주가 공유하는 필드(id·kind·category·ifc_class·name·type·level·elevation·material·fire_rating·is_external·count)만 쓴다")
    categories: list[Category] | None = Field(None, min_length=2, max_length=23, description="category 가 multi 일 때 한 표에 모을 범주(둘 이상, 중복 없음). multi 가 아니면 주지 않는다")
    fields: list[FieldName] | None = Field(None, max_length=30, description="열(순서대로). 비우면 범주 기본 필드. 계산 필드 이름도 쓸 수 있다")
    calc: list[CalcField] = Field(default_factory=list, max_length=10, description="계산 필드(앞의 계산 필드를 뒤에서 쓸 수 있다)")
    filters: list[Filter] = Field(default_factory=list, max_length=10, description="모두 만족하는 행만(AND)")
    sort: list[SortKey] = Field(default_factory=list, max_length=5, description="정렬 키(그룹 필드 다음). 마지막 키는 늘 id")
    group_by: list[FieldName] = Field(default_factory=list, max_length=3, description="그룹 필드. 그룹마다 개수·가산 필드 합계")
    itemize: bool = Field(True, description="거짓이면 그룹 행만(그룹 안 값이 모두 같은 칸은 그 값, 가산 칸은 합). group_by 가 있어야 한다")
    units: Literal["mm", "m", "project"] | None = Field(None, description="mm 이면 길이 mm·면적 mm²·부피 mm³, m 이면 길이 m·면적 m²·부피 m³, project 이면 프로젝트 단위 설정(units.set)을 따른다. "
                                                                    "주면(mm·m 도) 이 일람표의 자체 설정이 프로젝트 단위보다 우선한다. 생략하면 프로젝트 단위를 설정했으면 project, 아니면 mm")

    @model_validator(mode="after")
    def _check(self):
        if self.category == S.MULTI:
            if not self.categories:
                raise ValueError("다중 범주 일람표(category multi)는 categories(둘 이상의 범주)가 필요하다")
            if len(set(self.categories)) != len(self.categories):
                raise ValueError("categories 에 같은 범주가 겹쳐 있다")
        elif self.categories is not None:
            raise ValueError("categories 는 category 가 multi 일 때만 준다")
        known = set(S.fields_of(self.category))
        for c in self.calc:
            if c.name in known:
                raise ValueError(f"계산 필드 이름이 기존 필드와 겹친다: {c.name}")
            try:
                S.parse_expr(c.expr, known)
            except S.ExprError as ex:
                raise ValueError(f"계산 필드 {c.name}: {ex}")
            known.add(c.name)
        used = list(self.fields or ()) + [f.field for f in self.filters] + [s.field for s in self.sort] + list(self.group_by)
        bad = sorted({f for f in used if f not in known and f != SOP.PHASE_FIELD})   # phase_status(기준 위상에서 본 요소 상태)는 어느 범주에서나 쓰는 열이라 범주 필드 목록 밖에서 따로 허용한다(계산 필드 산식에는 쓰지 않는다: 문자 값)
        if bad and self.category == S.MULTI:
            raise ValueError(f"다중 범주 일람표는 모든 범주가 공유하는 필드만 쓸 수 있다(범주별 필드는 고를 수 없다): {', '.join(bad)} (쓸 수 있는 필드: {', '.join(S.fields_of(self.category))})")
        if bad:
            raise ValueError(f"{self.category} 범주에 없는 필드다: {', '.join(bad)} (쓸 수 있는 필드: {', '.join(S.fields_of(self.category))})")
        if not self.itemize and not self.group_by:
            raise ValueError("itemize=false 는 group_by 가 있어야 한다")
        return self


def resolve_units(ctx, units, legacy: str):
    """(모드, 프로젝트 단위 params) — 이 일람표가 쓸 단위. 일람표에 units 를 직접 줬으면 그것이 우선이다(자체 설정이 프로젝트 단위를 덮어쓴다: "project" 만 프로젝트 설정을 따른다).
    생략하면 프로젝트 단위를 설정했을 때만 project, 설정이 없으면 이전 기본(legacy)이다: 단위를 설정하지 않은 프로젝트의 일람표는 이전과 같다."""
    specs = PU.numeric_params(PU.of(ctx.g))   # 분수 길이 단위(ft-in·in-frac)는 숫자 열이라 소수 피트·인치로 보인다(W2 마흔네 번째 PR)
    if units is None:
        units = "project" if specs is not None else legacy
    return units, (specs if units == "project" else None)


def unit_info(specs) -> dict:
    """project 모드 응답에 더하는 {측정 종류: 단위}(설정한 종류만)."""
    return {m: specs[m]["unit"] for m in PU.MEASURES if specs is not None and m in specs and m != "angle"}


def columns_of(a: TableSpec) -> list:
    return list(a.fields) if a.fields else list(S.default_fields(a.category))


def option_scope(ctx, a):
    """(빼는 요소 판정 함수 또는 None, 응답에 더할 옵션 설명 또는 None): options·view 인자를 푼다(commands.sched_scope, schedopt.resolve)."""
    return C.sched_scope(ctx, a)


def compute(ctx, a: TableSpec, scope=None) -> tuple[list, dict]:
    """(열, build_table 결과). 행 = 요소 행 + 계산 필드(단위를 바꾼 뒤 계산한다: 산식은 보이는 단위의 값을 쓴다).
    scope = option_scope 의 결과(생략하면 a 에서 푼다). 옵션·뷰가 숨기는 요소는 행에서 빼고 뺀 수를 결과의 excluded 에 둔다(W2 예순다섯 번째 PR)."""
    g = ctx.g
    hid, _info = scope if scope is not None else option_scope(ctx, a)
    mode, specs = resolve_units(ctx, a.units, "mm")
    trees = [(c.name, S.parse_expr(c.expr, set(S.fields_of(a.category)) | {x.name for x in a.calc})) for c in a.calc]
    rows = []
    excluded = 0
    used = set(a.fields or ()) | {f.field for f in a.filters} | {s.field for s in a.sort} | set(a.group_by)
    label = SOP.status_labeler(g, a.phase, a.view) if SOP.PHASE_FIELD in used else None   # phase_status 열(W2 예순여섯 번째 PR): 쓸 때만 위상 표를 읽는다
    for e in (g.q(S.multi_ids, tuple(sorted(a.categories))) if a.category == S.MULTI else g.q(S.category_ids, a.category)):
        if hid is not None and hid(e):
            excluded += 1
            continue
        r = S.convert_project(g.q(S.element_row, e), S.FIELD_UNIT, specs, "mm") if mode == "project" else S.convert_units(g.q(S.element_row, e), mode, S.FIELD_UNIT)
        r = dict(r)
        if label is not None:
            r[SOP.PHASE_FIELD] = label(e)
        rows.append(r)
    redundant = []
    if a.category == "rooms":   # 같은 영역을 차지한 중복 실은 한 번만 센다(W2 일흔다섯 번째 PR, baseline.md 134절): 셈에 드는 행 중 id 순 첫 실이 대표, 나머지는 면적·둘레·부피 0(행·데이터는 그대로). 중복이 없으면 아무것도 바뀌지 않는다
        skip = SR.skipped_of(g, {r["id"] for r in rows})
        for r in rows:
            rep = skip.get(r["id"])
            if rep is not None:
                r.update(area=0.0, perimeter=0.0, volume=0.0)
                redundant.append({"id": r["id"], "counted": rep})
    for r in rows:
        for name, t in trees:
            r[name] = S.eval_expr(t, r)
    cols = columns_of(a)
    additive = set(S.ADDITIVE) | {name for name, _ in trees}   # 계산 필드도 합계를 낸다(수일 때)
    t = S.build_table(rows, cols, [f.model_dump() for f in a.filters], [s.model_dump() for s in a.sort], list(a.group_by), a.itemize, additive)
    if mode == "project":   # 프로젝트 단위의 자릿수로 반올림(합계는 반올림 전 값을 더한 뒤 반올림한다)
        t = S.round_table(t, cols, S.project_places(S.FIELD_UNIT, specs))
    t["excluded"] = excluded
    if redundant:   # 한 번만 세려고 값을 0 으로 본 중복 실(없으면 키 자체가 없다: 응답이 이전과 같다)
        t["redundant"] = redundant
    return cols, t


def display_lines(cols: list, t: dict, itemize: bool, group_by: list) -> list:
    """표를 줄 목록으로: 데이터 줄, (그룹·항목별이면) 그룹 소계 줄, 끝에 합계 줄. 소계·합계 줄은 첫 칸에 이름표를 둔다."""
    def total_line(label, tot):
        line = [tot.get(c) for c in cols]   # 합계가 없는 칸(치수·문자)은 빈칸
        return [label] + line[1:]
    out = []
    if group_by and itemize:
        for gr in t["groups"]:
            out.extend(t["rows"][gr["first"]:gr["last"] + 1])
            key = " / ".join("" if v is None else str(v) for v in gr["key"].values())
            out.append(total_line(f"소계 {key} ({gr['totals']['count']})", gr["totals"]))
    else:
        out.extend(t["rows"])
    out.append(total_line(f"합계 ({t['totals']['count']})", t["totals"]))
    return out


# ---------------------------------------------------------------- schedule.categories
class ScheduleCategories(OptionScope):
    pass


@command("schedule.categories", kind="query", risk="read", group="schedule", summary="일람표 범주·필드 목록",
         args=ScheduleCategories, idempotent=True, since="0.9", examples=[{}, {"options": "all"}, {"view": F.V1}, {"phase": "철거", "phase_filter": "demolished"}])
def schedule_categories(ctx, a: ScheduleCategories):
    hid, oinfo = option_scope(ctx, a)
    counts = ctx.g.q(S.category_counts) if hid is None else S.category_counts_in(ctx.g, hid)   # 요소 수도 옵션·뷰가 숨기는 요소를 뺀다(표와 같은 기준)
    out = {"items": [{"category": c, "label": S.CATEGORIES[c], "count": counts.get(c, 0), "fields": list(S.fields_of(c)),
                      "default_fields": list(S.default_fields(c))} for c in S.CATEGORIES],
           "additive": list(S.ADDITIVE),
           "multi": {"label": "다중 범주(여러 범주를 한 표에: category multi + categories)", "fields": list(S.MULTI_FIELDS),
                     "default_fields": list(S.MULTI_DEFAULT_FIELDS), "additive": ["count"], "categories": list(S.CATEGORIES)}}
    if oinfo is not None:   # 옵션 세트가 있는 프로젝트(또는 view·위상 인자를 준 호출)에만: 어느 기준의 요소 수인지
        out["design_options"] = oinfo
    return out


# ---------------------------------------------------------------- schedule.table
class ScheduleTable(TableSpec):
    limit: int = Field(200, ge=1, le=1000, description="최대 행 수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    offset: int = Field(0, ge=0, le=1_000_000, description="건너뛸 행 수(쪽 넘김: 이전 응답의 page.next_cursor 를 정수로 준다)")


def _clip_cells(ctx, items):
    from dobim_core import limits
    clipped = 0
    for row in items:
        for i, v in enumerate(row):
            if isinstance(v, str):
                row[i], was = limits.clip_text(v)
                clipped += was
    if clipped:
        ctx.warn(f"길이 상한을 넘는 문자열 {clipped}개는 앞부분만 보인다")


@command("schedule.table", kind="query", risk="read", group="schedule", summary="범주별 일람표(필드·필터·정렬·그룹·합계·계산)",
         args=ScheduleTable, idempotent=True, since="0.9",
         examples=[{"category": "walls", "fields": ["name", "level", "length", "area", "area_x"], "calc": [{"name": "area_x", "expr": "area * 1.1"}],
                    "filters": [{"field": "length", "op": "gt", "value": 1000}], "sort": [{"field": "length", "desc": True}],
                    "group_by": ["level"], "units": "m"},
                   {"category": "multi", "categories": ["walls", "doors", "windows"], "fields": ["category", "name", "type", "level", "count"], "group_by": ["category"], "itemize": False},
                   {"category": "walls", "fields": ["name", "length", "area"], "options": {"로비 배치": "B안"}},
                   {"category": "walls", "fields": ["name", "area"], "options": "all"},
                   {"category": "walls", "fields": ["name", "area"], "view": F.V1},
                   {"category": "walls", "fields": ["name", "phase_status", "area"], "phase": "철거", "phase_filter": "demolished", "units": "m"},
                   {"category": "walls", "fields": ["phase_status", "area", "count"], "group_by": ["phase_status"], "itemize": False, "phase": "철거"}])
def schedule_table(ctx, a: ScheduleTable):
    scope = option_scope(ctx, a)
    cols, t = compute(ctx, a, scope)
    window = [list(r) for r in t["rows"][a.offset:a.offset + a.limit]]
    _clip_cells(ctx, window)
    mode, specs = resolve_units(ctx, a.units, "mm")
    base = {"category": a.category, "columns": cols, "units": mode, "totals": t["totals"], "groups": t["groups"]}
    if mode == "project":   # 프로젝트 단위를 따랐다: 설정한 종류의 단위(설정하지 않은 종류는 mm 계열 이전 값)
        base["unit_of"] = unit_info(specs)
    if a.category == S.MULTI:   # 다중 범주 일람표: 모은 범주(정렬)를 알린다. 단일 범주 응답은 이전과 같다(키가 없다)
        base["categories"] = sorted(a.categories)
    if scope[1] is not None:   # 옵션 세트가 있는 프로젝트(또는 view 를 준 호출)에만: 어느 옵션 기준인지와 뺀 요소 수. 옵션을 쓰지 않은 프로젝트의 응답은 이전과 같다(키가 없다)
        base["design_options"] = {**scope[1], "excluded": t["excluded"]}
    if "redundant" in t:   # 실 일람표에서 중복 실을 한 번만 셌다: 값을 0 으로 본 실과 대표 실(W2 일흔다섯 번째 PR). 중복이 없으면 키가 없다
        base["redundant"] = t["redundant"][:REDUNDANT_MAX]
        if len(t["redundant"]) > REDUNDANT_MAX:
            base["redundant_count"] = len(t["redundant"])
        ctx.warn(f"같은 영역을 차지한 중복 실 {len(t['redundant'])}개는 면적·둘레·부피를 0 으로 세어 합계에 한 번만 든다(대표 실이 값을 가진다)")
    items, cut = C._fit(window, base=base, cursor_of=lambda i: str(a.offset + i + 1))
    end = a.offset + len(items)
    nxt = str(end) if end < len(t["rows"]) else None
    return {**base, "items": items, "page": C._page(nxt, len(t["rows"]), cut)}


# ---------------------------------------------------------------- schedule.takeoff
TAKEOFF_CATS = ("walls", "floors", "roofs", "ceilings", "finishes")


class TakeoffSpec(OptionScope):
    categories: list[Literal["walls", "floors", "roofs", "ceilings", "finishes", "beams", "foundations"]] = Field(
        default_factory=lambda: list(TAKEOFF_CATS), min_length=1, max_length=7, description="재료 물량을 낼 범주(기본: 벽·바닥·지붕·천장·마감). beams(보, W2 열다섯 번째 PR)는 부피만이고 기본에 들지 않는다. foundations(기초, W2 스물아홉 번째 PR)는 바닥 넓이와 부피이고 기본에 들지 않는다")
    by_level: bool = Field(True, description="참이면 레벨별로 나눈다")
    units: Literal["mm", "m", "project"] | None = Field(None, description="m 이면 면적 m²·부피 m³, mm 이면 mm²·mm³, project 이면 프로젝트 단위 설정(units.set)을 따른다. "
                                                                    "주면 이 설정이 프로젝트 단위보다 우선한다. 생략하면 프로젝트 단위를 설정했으면 project, 아니면 m")


TAKEOFF_COLS = ["category", "level", "material", "count", "area", "volume"]


TAKEOFF_UNIT_OF = {"area": "area", "volume": "vol"}


def takeoff_rows(ctx, a: TakeoffSpec, scope=None) -> list:
    """재료 물량 행(단위를 바꾼 값). project 모드는 반올림 전 값이다: 합계를 낸 뒤 takeoff_round 가 반올림한다.
    scope = option_scope 의 결과(생략하면 a 에서 푼다): 옵션·뷰가 숨기는 요소는 물량에서 뺀다(W2 예순다섯 번째 PR)."""
    hid, _info = scope if scope is not None else option_scope(ctx, a)
    rows = S.takeoff(ctx.g, tuple(dict.fromkeys(a.categories)), a.by_level, hid)
    mode, specs = resolve_units(ctx, a.units, "m")
    if mode == "project":
        return [S.convert_project(r, TAKEOFF_UNIT_OF, specs, "m") for r in rows]
    return [S.convert_units(r, mode, TAKEOFF_UNIT_OF) for r in rows]


def takeoff_round(ctx, a: TakeoffSpec, rows: list, total):
    """project 모드의 반올림: (행들, 합계). 다른 모드는 그대로."""
    mode, specs = resolve_units(ctx, a.units, "m")
    if mode != "project":
        return rows, total
    pl = S.project_places(TAKEOFF_UNIT_OF, specs)
    return [S.round_dict(r, pl) for r in rows], (total if not isinstance(total, dict) else S.round_dict(total, pl))


@command("schedule.takeoff", kind="query", risk="read", group="schedule", summary="재료 물량(범주·레벨·재료별 면적·부피)",
         args=TakeoffSpec, idempotent=True, since="0.9",
         examples=[{"categories": ["walls", "floors"], "by_level": True}, {"categories": ["walls"], "options": {"로비 배치": "B안"}},
                   {"categories": ["walls"], "view": F.V1}, {"categories": ["walls"], "phase": "철거", "phase_filter": "demolished", "units": "m"}])
def schedule_takeoff(ctx, a: TakeoffSpec):
    scope = option_scope(ctx, a)
    rows = takeoff_rows(ctx, a, scope)
    total = {"area": sum(r["area"] for r in rows if r["area"] is not None), "volume": sum(r["volume"] for r in rows)}
    rows, total = takeoff_round(ctx, a, rows, total)
    mode, specs = resolve_units(ctx, a.units, "m")
    extra = {"unit_of": unit_info(specs)} if mode == "project" else {}
    if scope[1] is not None:   # 옵션 세트가 있는 프로젝트(또는 view 를 준 호출)에만: 어느 옵션 기준의 물량인지(옵션을 쓰지 않은 프로젝트의 응답은 이전과 같다)
        extra["design_options"] = scope[1]
    items = [[r[c] for c in TAKEOFF_COLS] for r in rows]
    _clip_cells(ctx, items)
    fitted, cut = C._fit(items, base={"columns": TAKEOFF_COLS, "units": mode, "totals": total, **extra})
    return {"columns": TAKEOFF_COLS, "units": mode, **extra, "items": fitted, "totals": total, "page": C._page(None, len(items), cut)}


# ---------------------------------------------------------------- schedule.export
class ScheduleExport(A):
    path: str = Field(max_length=260, description="작업 폴더 안의 .csv(표 데이터, UTF-8 BOM·CRLF) 또는 .svg·.pdf·.png(일람표 시트) 경로")
    table: TableSpec | None = Field(None, description="내보낼 일람표(table·takeoff 중 하나만)")
    takeoff: TakeoffSpec | None = Field(None, description="내보낼 재료 물량(table·takeoff 중 하나만)")
    title: Text = Field("", description="표 제목(비우면 '<범주> 일람표' 또는 '재료 물량표')")
    paper: C.Paper = Field("A3", description="시트 용지 A0~A4(끝에 P 면 세로). 행이 많으면 큰 용지")
    project_name: Text = Field("", description="표제란 프로젝트명")
    sheet_number: Text = Field("A-600", description="표제란 도면번호")
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="작성일 YYYY-MM-DD(생략하면 오늘 날짜)")
    overwrite: bool = Field(False, description="거짓이면 이미 있는 파일을 덮어쓰지 않는다. 참이면 덮어쓰며 덮어쓰기 전에 자동 스냅숏을 남긴다(확인 토큰 필요)")
    max_px: C.PngMaxPx = 1600
    crop: C.PngCrop | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.table is None) == (self.takeoff is None):
            raise ValueError("table 과 takeoff 중 하나만 준다")
        return self


def _target(ctx, a: ScheduleExport):
    """.csv 는 여기서, 시트 형식은 view.export 와 같은 검사(작업 폴더·스냅숏 폴더·덮어쓰기 동의)."""
    from dobim_core.paths import resolve_in_workspace
    p = resolve_in_workspace(ctx.eng.workspace, a.path)
    ext = p.suffix.lower()
    if ext != ".csv":
        return C._view_export_target(ctx, a)
    if C.SNAP_DIR.lower() in [x.lower() for x in p.parts] or p.is_dir() or ":" in p.name:
        raise DobimError("PATH_DENIED", f"쓸 수 없는 경로다: {p.name}", path="/path")
    if p.exists() and not a.overwrite:
        raise DobimError("FILE_EXISTS", f"이미 있는 파일이다: {p.name}", path="/path", hint="overwrite=true 로 덮어쓰거나 다른 이름을 쓰세요")
    return p, ext


def _export_preview(ctx, a: ScheduleExport):
    p, ext = _target(ctx, a)
    C._snap_dir(p, ctx.eng.workspace)
    return {"will_write": p.name, "format": ext[1:], "overwrites": p.exists(), "snapshot_before_overwrite": p.exists()}


def _fmt_col(v, units, specs, col, unit_of, legacy) -> str:
    """시트 칸 문자. project 모드에서 단위를 설정한 측정 종류의 열은 프로젝트 형식(자릿수·기호), 그 밖은 이전 형식(legacy: 일람표 mm, 물량표 m)이다."""
    if units == "project":
        u = unit_of.get(col)
        sp = None if u is None or specs is None else specs.get(PU.FIELD_MEASURE[u])
        if sp is not None and isinstance(v, float):
            return PU.shown(PU.FIELD_MEASURE[u], sp, v)
        return _fmt(v, legacy)
    return _fmt(v, units)


def _fmt(v, units) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "예" if v else "아니오"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        s = f"{v:.3f}" if units == "m" else f"{v:.1f}"
        s = s.rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    return str(v)


def _col_width(head: str, cells: list) -> float:
    est = max([S_len(head)] + [S_len(c) for c in cells[:200]])
    return min(60.0, max(14.0, est * 2.6 + 3.0))


def S_len(s: str) -> float:
    return sum(1.0 if ord(c) >= 0x2E80 else 0.58 for c in s)


def build_schedule_sheet(spec: dict, title: str, header: list, lines: list):
    """일람표 시트: 표가 한 단에 안 들어가면 머리글을 반복해 오른쪽 단으로 나눈다(Revit 의 일람표 나누기). 용지를 넘으면 SheetError."""
    from dobim_core import sheet as SH
    from dobim_core import sheet_tables as ST
    sh = SH.Sheet(spec["paper"])
    sh.begin("sheet-border")
    sh.rect(SH.OUTER, SH.OUTER, sh.w - 2 * SH.OUTER, sh.h - 2 * SH.OUTER, 0.7)
    sh.end()
    ax0, ay0 = SH.OUTER + SH.PAD, SH.OUTER + SH.PAD
    ax1, ay1 = sh.w - SH.OUTER - SH.TB_W - SH.PAD, sh.h - SH.OUTER - SH.PAD
    cols = [(h, _col_width(h, [r[i] for r in lines])) for i, h in enumerate(header)]
    tw = sum(c[1] for c in cols)
    per = int((ay1 - ay0 - 12.0) // 5.6) - 1   # 한 단의 행 수(제목·머리글·아래 여유를 뺀다)
    if per < 1 or tw > ax1 - ax0:
        raise SH.SheetError(f"일람표가 {sh.paper} 용지에 들어가지 않는다(표 폭 {tw:.0f}mm). 열을 줄이거나 A1 을 쓰세요")
    chunks = [lines[i:i + per] for i in range(0, len(lines), per)] or [[]]
    x = ax0
    for k, ch in enumerate(chunks):
        if x + tw > ax1 + 1e-6:
            raise SH.SheetError(f"일람표 행 {len(lines)}줄이 {sh.paper} 용지 한 장에 다 들어가지 않는다. 필터·그룹으로 줄이거나 A1 을 쓰세요")
        ST.draw_table(sh, x, ay0, title if k == 0 else f"{title} (계속 {k + 1})", cols, ch, f"schedule-{k + 1}")
        x += tw + SH.GAP
    sh.begin("title-block")
    SH.title_block(sh, spec, [])
    sh.end()
    return sh, len(chunks)


@command("schedule.export", kind="session", risk="destructive", group="schedule",
         summary="일람표·재료 물량을 CSV·시트로 내보내기", args=ScheduleExport, since="0.9", preview=_export_preview,
         examples=[{"path": "schedule-walls.csv", "table": {"category": "walls", "group_by": ["level"]}, "overwrite": True},
                   {"path": "schedule-multi.csv", "table": {"category": "multi", "categories": ["walls", "doors"], "group_by": ["category"]}, "overwrite": True},
                   {"path": "schedule-takeoff.svg", "takeoff": {"categories": ["walls"]}, "project_name": "예시 프로젝트", "date": "2026-01-01", "overwrite": True}])
def schedule_export(ctx, a: ScheduleExport):
    import datetime

    from dobim_core import pdf_font as PF
    from dobim_core import sheet as SH
    p, ext = _target(ctx, a)
    if a.table is not None:
        scope = option_scope(ctx, a.table)
        cols, t = compute(ctx, a.table, scope)
        raw = display_lines(cols, t, a.table.itemize, list(a.table.group_by))
        header = cols
        units, specs = resolve_units(ctx, a.table.units, "mm")
        unit_of, legacy = S.FIELD_UNIT, "mm"
        title = a.title or ("다중 범주 일람표" if a.table.category == S.MULTI else f"{S.CATEGORIES[a.table.category]} 일람표")
        nrows = len(t["rows"])
        if "redundant" in t:   # 중복 실은 한 번만 센다(값 0): 내보낸 표에도 같다
            ctx.warn(f"같은 영역을 차지한 중복 실 {len(t['redundant'])}개는 면적·둘레·부피를 0 으로 세어 합계에 한 번만 든다(대표 실이 값을 가진다)")
    else:
        scope = option_scope(ctx, a.takeoff)
        rows = takeoff_rows(ctx, a.takeoff, scope)
        header = TAKEOFF_COLS
        units, specs = resolve_units(ctx, a.takeoff.units, "m")
        unit_of, legacy = TAKEOFF_UNIT_OF, "m"
        tot = {"area": sum(r["area"] for r in rows if r["area"] is not None), "volume": sum(r["volume"] for r in rows)}
        rows, tot = takeoff_round(ctx, a.takeoff, rows, tot)
        raw = [[r[c] for c in TAKEOFF_COLS] for r in rows]
        raw.append(["합계", None, None, sum(r["count"] for r in rows), tot["area"], tot["volume"]])
        title = a.title or "재료 물량표"
        nrows = len(rows)
    if scope[1] is not None and scope[1]["mode"] != "all" and not a.title:   # 옵션 기준을 제목에 밝힌다(어느 대안의 일람표인지 시트에서 알 수 있게). 옵션을 쓰지 않은 프로젝트의 제목은 그대로다
        title += " (" + ", ".join(f"{s}: {o}" for s, o in scope[1]["choice"].items()) + ")" if scope[1]["choice"] else ""
    if scope[1] is not None and scope[1]["mode"] != "view" and "phase" in scope[1] and not a.title:   # 위상 기준도 밝힌다(철거 물량표인지 신설 물량표인지 시트에서 알 수 있게)
        title += f" [위상 {scope[1]['phase']['phase']}: {SOP.SCHED_FILTER_LABEL[scope[1]['phase']['filter']]}]"
    out = {"path": p.name, "format": ext[1:], "rows": nrows, "columns": header}
    if scope[1] is not None:
        out["design_options"] = scope[1]
    px, font_name, dropped = None, None, False
    if ext == ".csv":
        blob = ("﻿" + S.csv_text(header, raw)).encode("utf-8")
    else:
        lines = [[_fmt_col(v, units, specs, header[i], unit_of, legacy) for i, v in enumerate(r)] for r in raw]
        spec = {"paper": a.paper, "project": a.project_name or "(프로젝트명 없음)", "title": title, "number": a.sheet_number,
                "date": a.date or datetime.date.today().isoformat(), "north_deg": 0.0}
        try:
            sh, nblocks = build_schedule_sheet(spec, title, header, lines)
        except SH.SheetError as ex:
            raise DobimError("CONSTRAINT", str(ex), path="/paper")
        out["blocks"] = nblocks
        if ext == ".svg":
            blob = SH.render_sheet_svg(sh, spec)
        elif ext == ".png":
            rr = C.png_of(ctx, sh, a)
            blob, px, font_name = rr["png"], [rr["width"], rr["height"]], rr["font"]
        else:
            font = PF.load_pdf_font()
            blob, dropped = SH.render_sheet_pdf(sh, spec, font)
            font_name = font.name if font else None
            if font is None:
                ctx.warn("한글 글꼴(Noto Sans KR·나눔고딕)을 찾지 못해 PDF 의 한글이 '?' 로 나왔다. 글꼴을 설치하거나 환경 변수 DOBIM_PDF_FONT 에 .ttf 경로를 주세요")
        out.update(paper=a.paper, font_embedded=font_name, non_ascii_dropped=dropped)
    snap = C._snapshot_existing(p, ctx.eng.workspace)
    try:
        C._replace(p, lambda tmp: tmp.write_bytes(blob))
    except BaseException:
        C._drop_snapshot(p, snap, ctx.eng.workspace)
        raise
    out.update(bytes=len(blob), rev=ctx.eng.rev, snapshot=snap)
    if px is not None:
        out["pixels"] = px
    return out


# ---------------------------------------------------------------- schedule.compare (W2 예순다섯 번째 PR): 대안별 물량 비교
COMPARE_GROUPS_MAX = 100   # 옵션마다 돌려주는 그룹 소계의 상한(그룹 필드가 id 처럼 잘게 나뉘면 응답이 커진다)


class ScheduleCompare(A):
    by: Literal["options", "phases"] = Field("options", description="비교 축(W2 예순여섯 번째 PR). options: 세트의 옵션마다 같은 표를 돌린다(기본). phases: 기준 위상에서 본 기존·철거·신설 상태마다(같은 위상에서 짓고 헐린 임시 요소가 있으면 임시도) 돌려 공사 전(기존+철거)·공사 후(기존+신설)·순증감을 낸다")
    set: Name | None = Field(None, description="by=options: 비교할 옵션 세트 이름(그 세트의 옵션마다 같은 일람표·물량표를 돌린다). 프로젝트에 세트가 하나뿐이면 생략할 수 있다. by=phases 에서는 주지 않는다(옵션은 주 모델 + 각 세트의 주 옵션)")
    phase: Name | None = Field(None, description="by=phases: 기준 위상 이름(생략하면 마지막 위상). by=options 에서는 주지 않는다(옵션별 표에 위상을 걸려면 table·takeoff 의 phase·phase_filter 를 쓴다)")
    table: TableSpec | None = Field(None, description="돌릴 일람표(table·takeoff 중 하나만). options·view 는 주지 않는다: 이 명령이 옵션을 정한다. by=phases 에서는 phase·phase_filter 도 주지 않는다")
    takeoff: TakeoffSpec | None = Field(None, description="돌릴 재료 물량(table·takeoff 중 하나만). options·view 는 주지 않는다. by=phases 에서는 phase·phase_filter 도 주지 않는다")

    @model_validator(mode="after")
    def _one(self):
        if (self.table is None) == (self.takeoff is None):
            raise ValueError("table 과 takeoff 중 하나만 준다")
        spec = self.table if self.table is not None else self.takeoff
        if spec.options is not None or spec.view is not None:
            raise ValueError("schedule.compare 는 옵션을 스스로 정한다: table·takeoff 에 options·view 를 주지 않는다")
        if self.by == "phases":
            if self.set is not None:
                raise ValueError("by=phases 에서는 set 을 주지 않는다")
            if spec.phase is not None or spec.phase_filter is not None:
                raise ValueError("by=phases 는 위상 상태를 스스로 정한다: table·takeoff 에 phase·phase_filter 를 주지 않는다(기준 위상은 이 명령의 phase)")
        elif self.phase is not None:
            raise ValueError("phase 는 by=phases 에서만 준다")
        return self


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _delta(cur: dict, base: dict) -> dict:
    """합계 사전의 차이(cur - base): 둘 다 수인 키만. 부동소수 잡음을 6자리로 정리한다."""
    out = {}
    for k, v in cur.items():
        if _num(v) and _num(base.get(k)):
            d = v - base[k]
            out[k] = (round(d, 6) + 0.0) if isinstance(d, float) else d
    return out


@command("schedule.compare", kind="query", risk="read", group="schedule", summary="옵션별 일람표·물량 비교(세트의 옵션마다 같은 표를 돌린 합계)",
         args=ScheduleCompare, idempotent=True, since="0.65",
         examples=[{"table": {"category": "walls", "fields": ["name", "length", "area"], "group_by": ["level"], "units": "m"}},
                   {"takeoff": {"categories": ["walls", "floors"], "units": "m"}},
                   {"by": "phases", "phase": "철거", "takeoff": {"categories": ["walls"], "units": "m"}},
                   {"by": "phases", "table": {"category": "walls", "fields": ["phase_status", "area"], "group_by": ["phase_status"], "itemize": False, "units": "m"}}])
def schedule_compare(ctx, a: ScheduleCompare):
    from dobim_core import dopts as DO
    from dobim_core import viewopt as OPV
    g = ctx.g
    if a.by == "phases":
        return _compare_phases(ctx, a)
    sets = g.q(OPV.option_sets)
    if not sets:
        raise DobimError("DOPT_UNKNOWN", "옵션 세트가 없어 비교할 대안이 없다", path="/set", hint="dopt.set.add 로 세트를 더하고 dopt.assign 으로 요소를 옵션에 넣으세요", details={"sets": []})
    if a.set is None and len(sets) > 1:
        raise DobimError("CONSTRAINT", "옵션 세트가 둘 이상이라 어느 세트를 비교할지 정해야 한다", path="/set", hint="set 에 세트 이름을 주세요(dopt.list 로 확인)",
                         details={"sets": [n for n, _o, _m in sets]})
    name = a.set if a.set is not None else sets[0][0]
    ent = next((s for s in sets if s[0] == name), None)
    if ent is None:
        raise DobimError("DOPT_UNKNOWN", f"옵션 세트가 없다: {name!r}", path="/set", hint="dopt.list 로 세트 이름을 확인하세요",
                         details={"set": name, "sets": [n for n, _o, _m in sets]})
    _n, opts, main = ent
    base = DO.choice_of(sets, None)   # 다른 세트는 주 옵션으로 고정한다(이 세트의 옵션만 바꿔 가며 센다)
    spec = a.table if a.table is not None else a.takeoff
    mode, specs = resolve_units(ctx, spec.units, "mm" if a.table is not None else "m")

    ph_hid = ph_info = None
    if spec.phase is not None or spec.phase_filter is not None:   # 옵션별 비교에 위상 필터를 함께 건다(예: 옵션마다 신설 물량)
        ph_hid, ph_info = SOP.phase_hidden(g, spec.phase, spec.phase_filter)

    def run(hid):
        hid = SOP.either(hid, ph_hid)
        if a.table is not None:
            _cols, t = compute(ctx, a.table, (hid, None))
            gs = [{"key": gr["key"], "totals": gr["totals"]} for gr in t["groups"]]
            r = {"matched": t["matched"], "totals": t["totals"], "groups": gs[:COMPARE_GROUPS_MAX]}
            if len(gs) > COMPARE_GROUPS_MAX:
                r["groups_truncated"] = True
            return r
        rows = takeoff_rows(ctx, a.takeoff, (hid, None))
        total = {"area": sum(r["area"] for r in rows if r["area"] is not None), "volume": sum(r["volume"] for r in rows)}
        rows, total = takeoff_round(ctx, a.takeoff, rows, total)
        return {"totals": total, "items": [[r[c] for c in TAKEOFF_COLS] for r in rows]}

    def pred(hidden):
        return hidden.__contains__ if hidden else None
    out_opts = []
    for o in opts:
        r = run(pred(SOP.option_hidden(g, {**base, name: o})))
        out_opts.append({"option": o, "is_main": o == main, **r})
    main_totals = next(x["totals"] for x in out_opts if x["is_main"])
    for x in out_opts:
        x["delta_vs_main"] = _delta(x["totals"], main_totals)
    in_set = frozenset(e for e, (s, o) in g.q(OPV.option_eff).items() if s == name and o in opts)   # 이 세트의 어느 옵션에 속한 요소(소속이 없는 문·창은 호스트 벽의 소속: W2 예순일곱 번째 PR)
    shared = run(pred(SOP.option_hidden(g, base) | in_set))   # 모든 옵션이 공통으로 갖는 요소(이 세트에 속하지 않고 다른 세트의 주 옵션 기준으로 보이는 것)
    out = {"set": name, "main": main, "kind": "table" if a.table is not None else "takeoff", "units": mode,
           "columns": columns_of(a.table) if a.table is not None else TAKEOFF_COLS, "shared": shared, "options": out_opts}
    if a.table is not None:
        out["category"] = a.table.category
    if mode == "project":
        out["unit_of"] = unit_info(specs)
    if ph_info is not None:
        out["phase"] = ph_info
    return out


# ---------------------------------------------------------------- schedule.compare by=phases (W2 예순여섯 번째 PR): 공사 전·후·순증감
PHASE_STATES = ("existing", "demolished", "new")   # 기준 위상에서 일람표가 세는 상태(미래·이전 철거는 그 위상에 없다)


def _has_temporary(g, phase) -> bool:
    """기준 위상에서 임시로 판정되는 요소가 프로젝트에 있는가. 위상 속성이 없는 요소는 첫 위상에서 짓고 철거 없음(기존 또는 신설)이라 임시일 수 없어 속성 표(문·창은 호스트 따르기 포함)만 훑는다."""
    from dobim_core import phases as PH
    from dobim_core import viewphase as PHV
    names, vi = SOP.phase_ref(g, phase)
    return any(PH.status(names, c, d, vi) == "temporary" for c, d in g.q(PHV.phase_eff).values())


def _compare_phases(ctx, a: ScheduleCompare):
    """기준 위상에서 본 기존·철거·신설 상태마다 같은 일람표·물량표를 돌린다. before = 기존 + 철거(공사 전), after = 기존 + 신설(공사 후), net_change = after - before.
    옵션은 주 모델 + 각 세트의 주 옵션으로 고정한다."""
    g = ctx.g
    opt_hid, _oinfo = SOP.option_filter(g, None)
    spec = a.table if a.table is not None else a.takeoff
    if a.table is not None and a.phase is not None:
        a = a.model_copy(update={"table": a.table.model_copy(update={"phase": a.phase})})   # phase_status 열의 기준 위상이 이 비교의 기준과 같게 한다
    mode, specs = resolve_units(ctx, spec.units, "mm" if a.table is not None else "m")

    def run(flt):
        hid, info = SOP.phase_hidden(g, a.phase, flt)
        hid = SOP.either(opt_hid, hid)
        if a.table is not None:
            _cols, t = compute(ctx, a.table, (hid, None))
            gs = [{"key": gr["key"], "totals": gr["totals"]} for gr in t["groups"]]
            r = {"matched": t["matched"], "totals": t["totals"], "groups": gs[:COMPARE_GROUPS_MAX]}
            if len(gs) > COMPARE_GROUPS_MAX:
                r["groups_truncated"] = True
            return r, info
        rows = takeoff_rows(ctx, a.takeoff, (hid, None))
        total = {"area": sum(r["area"] for r in rows if r["area"] is not None), "volume": sum(r["volume"] for r in rows)}
        rows, total = takeoff_round(ctx, a.takeoff, rows, total)
        return {"totals": total, "items": [[r[c] for c in TAKEOFF_COLS] for r in rows]}, info
    states, info = [], None
    for s in PHASE_STATES:
        r, info = run(s)
        states.append({"state": s, "label": SOP.STATUS_LABEL[s], **r})
    if _has_temporary(g, a.phase):   # 임시(같은 위상에서 짓고 헐린 요소)가 있을 때만 상태 항목을 더한다(W2 일흔두 번째 PR, baseline.md 131절): 없는 프로젝트의 응답은 이전과 같다. before·after 에는 들지 않는다
        r, info = run("temporary")
        states.append({"state": "temporary", "label": SOP.STATUS_LABEL["temporary"], **r})
    before, _i = run("demolition")
    after, _i = run("existing_new")
    out = {"by": "phases", "phase": info["phase"], "kind": "table" if a.table is not None else "takeoff", "units": mode,
           "columns": columns_of(a.table) if a.table is not None else TAKEOFF_COLS, "states": states,
           "before": before, "after": after, "net_change": _delta(after["totals"], before["totals"])}
    if a.table is not None:
        out["category"] = a.table.category
    if mode == "project":
        out["unit_of"] = unit_info(specs)
    return out
