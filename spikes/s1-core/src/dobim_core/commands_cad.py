# SPDX-License-Identifier: MPL-2.0
"""DXF 가져오기·링크 CAD 커맨드(W2 마흔일곱 번째 PR, IO-11). 읽기 규칙은 cadio.py, 링크 요소·그림 항목은 cadlink.py, 설계는 baseline.md 106절.

- cad.inspect  DXF(ASCII) 파일 또는 텍스트를 읽어 단위·범위·층·엔티티 종류별 수·못 읽는 엔티티(이유)를 돌려준다. 프로젝트는 바꾸지 않는다.
- cad.link     뷰에 DXF 를 밑그림으로 링크한다(뷰 전용 비 IFC 요소: 경로·해시·단위·정렬·보일 층). 선 데이터는 저장하지 않고 그릴 때 원본에서 읽는다.
- cad.reload   원본을 다시 읽어 해시를 갱신한다(경로를 옮겼으면 새 경로로). cad.set 은 단위·정렬·보일 층·이름을, cad.unlink 는 링크를 지운다(element.delete 도 된다).
- cad.list     링크 목록과 원본 상태(ok·missing·stale·error·denied).
- cad.explode  링크를 2D 작도 요소(선·폴리선·원·문자)로 풀어 뷰 안에서 고칠 수 있게 한다(한 번의 실행 취소 단위).
- cad.copy_to_view  링크를 다른 뷰로 복사한다(W2 쉰세 번째 PR). 배치(중심 맞춤·오프셋·회전)는 link·set 이 정하고 view.duplicate 의 with_links 가 상세 복제에서 링크를 복사한다(baseline.md 112절).
- 회전 기준점(W2 쉰일곱 번째 PR, baseline.md 116절): link·set 의 pivot(origin·center·[x, y] 원본 도면 좌표)이 회전의 중심을 고른다. 생략하면 이전과 같다(맞춰진 기준점).
- 종속 뷰(W2 쉰여섯 번째 PR, baseline.md 115절)는 부모 뷰의 링크를 배치 그대로 이어받아 자기 자르기 안만 선분 단위로 자른 선을 보여 준다(따로 링크하지 않는다). 링크의 clip 은 링크를 둔 뷰 자신의 자르기로 자르고, view.dependent.detach 가 이어받던 링크를 clip 링크로 복사한다. cad.list 는 inherited_by·inherited 로 상속 관계를 알린다.
- 직접 링크 중복 경고(W2 쉰여덟 번째 PR, baseline.md 117절): 종속 뷰에 부모에게서 이어받는 링크와 같은 그림(원본 해시·단위·맞춤·층·오프셋·회전·기준점이 같다)의 링크가 직접 있으면 같은 선이 두 번 그려진다. cad.list 는 duplicates_inherited·duplicated_by 와 경고로, cad.link·cad.set·cad.copy_to_view 는 경고(복사는 duplicates_inherited 도)로, 도면 내보내기는 경고로 알린다. 거절하지 않고 그림도 바꾸지 않는다.
- cad.dedupe  겹치는 직접 링크 정리(W2 예순 번째 PR, baseline.md 119절): 종속 뷰의 직접 링크 중 이어받는 링크와 같은 그림(위와 같은 판정 CL.same_drawing)인 것을 지운다. dry_run 기본 참(지울 것만 알린다).
모든 변경은 커맨드 로그에 남아 되돌리기·다시하기·병합·IFC 왕복(DoBIM_Defs)을 그대로 탄다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import cadio
from dobim_core import cadlink as CL
from dobim_core import coords as PC
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import limits
from dobim_core import viewdep as VDP
from dobim_core.commands import A, Id, Name, Point2, _delete_one, _dec_cursor, _enc_cursor, _fit, _fresh_id, _page, command, row
from dobim_core.errors import DobimError
from dobim_core.paths import resolve_in_workspace

LAYERS_SHOWN = 40         # 응답에 보이는 층 수(전체는 layers_total, 쪽 넘김)
TYPES_SHOWN = 24          # 응답에 보이는 엔티티 종류 수
UNSUP_SHOWN = 8           # 응답에 보이는 못 읽는 종류 수
REASON_MAX = 90           # 이유 문장 길이 상한(응답 크기)
TEXT_MAX = 256 * 1024     # cad.inspect 의 text 인자 상한(바이트에 가깝다)
EXPLODE_MAX = 2000        # 한 번에 푸는 2D 요소 수 상한
Unit = Literal["mm", "cm", "dm", "m", "km", "in", "ft", "yd"]
Align = Literal["internal", "shared", "center"]
Rotation = Annotated[float, Field(allow_inf_nan=False, ge=-360, le=360)]
PivotPoint = Annotated[list[Annotated[float, Field(allow_inf_nan=False, ge=-CL.PIVOT_MAX, le=CL.PIVOT_MAX)]], Field(min_length=2, max_length=2, description="[x, y] 원본 도면 좌표(파일 단위, 단위 환산 전)")]
Pivot = Literal["auto", "origin", "center"] | PivotPoint   # 회전 기준점(W2 쉰일곱 번째 PR): auto = 맞춤 기준점(기본, 이전 동작)
PIVOT_DESC = ("회전 기준점. auto(기본) = 맞춰진 기준점(internal·shared 는 도면 원점이 놓인 자리, center 는 범위 중심: 이전 동작), origin = 도면 원점, center = 원본 전체 범위의 중심, "
              "[x, y] = 원본 도면 좌표(파일 단위)의 한 점. 도면 위의 점이라 맞춤·단위·오프셋을 바꿔도 그 점에 붙어 있다. rotation 이 있을 때만 줄 수 있다(회전을 없애면 기준점도 없어진다)")
LayerList = Annotated[list[Annotated[str, Field(min_length=1, max_length=255)]], Field(max_length=CL.LAYERS_MAX)]
EXAMPLE_DXF = ("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nWALL\n10\n0\n20\n0\n11\n6000\n21\n0\n0\nENDSEC\n0\nEOF\n")   # 예시·시험용 최소 DXF(직접 만든 것: 층 WALL 의 선 하나, 단위 mm)


# ================================================================ 도움
def _cad_error(ex: cadio.CadError, path="/path") -> DobimError:
    hint = {"binary": "ASCII DXF 로 다시 저장하세요(바이너리 DXF 는 읽지 않는다)", "dwg": "DWG 는 비공개 형식이다. 원본 프로그램에서 ASCII DXF 로 저장하세요",
            "encoding": "UTF-8 이나 ANSI 인코딩의 ASCII DXF 로 저장하세요", "too_big": "원본을 나누거나 필요한 층만 남겨 다시 저장하세요"}.get(ex.code, "ASCII DXF 파일인지 확인하세요")
    return DobimError("CONSTRAINT", f"DXF 를 읽을 수 없다: {ex}", path=path, hint=hint, details={"reason": ex.code, **({"line": ex.line} if ex.line else {})})


def _load(workspace, rel: str, fresh=False) -> tuple[Path, cadio.Cad]:
    p = resolve_in_workspace(Path(workspace), rel, must_exist=True)
    if not p.is_file():
        raise DobimError("CONSTRAINT", "파일이 아니다", path="/path")
    try:
        return p, cadio.load(p, fresh=fresh)
    except cadio.CadError as ex:
        raise _cad_error(ex) from None
    except OSError as ex:
        raise DobimError("CONSTRAINT", f"파일을 열 수 없다: {type(ex).__name__}", path="/path") from None


def _rel_path(workspace, p: Path) -> str:
    return p.relative_to(Path(workspace).resolve()).as_posix() if p.is_absolute() else p.as_posix()


def _check(p: dict) -> dict:
    why = K.row_params_error("cadlink", p)
    if why:
        raise DobimError("CONSTRAINT", f"CAD 링크가 올바르지 않다: {why}", path="/path")
    return p


def _links(st) -> dict:
    return {i: st.el[i] for i in st.by_kind.get("cadlink", ())}


def _link(ctx, eid: str) -> dict:
    r = ctx.row(eid)
    if r["kind"] != "cadlink":
        raise DobimError("CONSTRAINT", f"CAD 링크가 아니다: {r['kind']}", path="/id")
    return r


def _eff(st) -> dict:
    return PC.effective((st.el.get(PC.ID) or {}).get("params"))


def _round(box, nd=3):
    return None if box is None else [round(v, nd) + 0.0 for v in box]


def _place(offset, rotation) -> tuple[list | None, float | None]:
    """배치 인자를 저장 형식으로: offset 은 소수 3자리 mm, rotation 은 [0, 360) 소수 4자리 도. 0(둘 다 0 인 offset·0 도)은 None = 키를 두지 않는다(정규형)."""
    off = None
    if offset is not None:
        off = [round(float(offset[0]), 3) + 0.0, round(float(offset[1]), 3) + 0.0]
        if not any(off):
            off = None
    rot = None
    if rotation is not None:
        rot = round(float(rotation) % 360.0, 4) + 0.0
        if not 0 < rot < 360:
            rot = None
    return off, rot


def _pivot_of(pivot) -> str | list | None:
    """회전 기준점 인자를 저장 형식으로: auto·생략은 None(키를 두지 않는다), origin·center 는 그대로, 점은 소수 6자리 [x, y]([0, 0] 은 origin: 정규형)."""
    if pivot is None or pivot == "auto":
        return None
    if isinstance(pivot, str):
        return pivot
    pt = [round(float(pivot[0]), 6) + 0.0, round(float(pivot[1]), 6) + 0.0]
    return pt if any(pt) else "origin"


def _pivot_need_rotation() -> DobimError:
    return DobimError("CONSTRAINT", "회전이 없는 링크에는 회전 기준점을 둘 수 없다(기준점은 회전의 중심이다)", path="/pivot",
                      hint="rotation 을 0 이 아닌 값으로 함께 주거나, 기준점이 필요 없으면 pivot 을 생략(auto)한다")


def _unit_for(cad: cadio.Cad, unit: str | None) -> tuple[str, str]:
    """(단위 이름, 출처). 명시 인자가 우선이고, 없으면 머리 $INSUNITS. 둘 다 못 정하면 CONSTRAINT."""
    name, src, _k = cadio.scale_of(cad, unit)
    if name is None:
        code = cad.insunits
        why = "머리에 $INSUNITS 가 없다" if code is None else (f"$INSUNITS 가 {code}(단위 없음)이다" if code == 0 else f"$INSUNITS {code} 는 mm 로 환산하지 않는다")
        raise DobimError("CONSTRAINT", f"도면 단위를 정할 수 없다: {why}", path="/unit",
                         hint=f"unit 을 명시하세요({', '.join(cadio.EXPLICIT_UNITS)}). 모르면 cad.inspect 의 extents 로 치수를 가늠해 보세요")
    return name, src


def _range_check(cad: cadio.Cad, p: dict, eff) -> list | None:
    """보일 항목의 뷰 좌표 범위(mm). 뷰 좌표 상한(±1e7 mm)을 넘으면 CONSTRAINT: 원점이 멀리 있는 도면은 shared 정렬을 쓰거나 원점 근처로 옮겨 다시 저장한다."""
    box = CL.extents_view(cad, p, eff)
    if box is not None and max(abs(v) for v in box) > CL.COORD_MAX:
        raise DobimError("CONSTRAINT", f"도면 좌표가 뷰 좌표 상한(±{CL.COORD_MAX:g} mm)을 넘는다(범위 {_round(box, 0)})", path="/pivot" if "pivot" in p else "/align",
                         hint="측량 좌표처럼 원점이 먼 도면은 align=shared(coords.set 으로 공유 좌표를 정해 둔다)로 링크하거나 CAD 에서 원점 근처로 옮겨 다시 저장하세요")
    return None if box is None else _round(box)


def _warn_dups(ctx, link_id: str) -> list:
    """방금 만들거나 고친 링크가 종속 뷰의 이어받는 링크와 같은 그림이면(원본 해시·단위·맞춤·층·오프셋·회전·기준점이 같다: CL.same_drawing) 경고하고 겹치는 상대 링크 id 목록을 돌려준다.
    링크가 종속 뷰의 직접 링크면 이어받는 부모 링크가, 부모 뷰의 링크면(종속 뷰에 같은 직접 링크가 있을 때) 그 직접 링크들이 상대다. 거절하지 않는다(의도한 겹침일 수 있다).
    그림은 바꾸지 않는다. 겹침이 없으면 아무것도 하지 않고 빈 목록(응답은 이전과 같다)."""
    dm = CL.duplicate_map(ctx.st)
    if not dm:
        return []
    if link_id in dm:
        ctx.warn(CL.duplicate_text(ctx.st, link_id, dm[link_id]))
        return list(dm[link_id])
    mine = sorted(own for own, hit in dm.items() if link_id in hit)
    for own in mine[:3]:
        ctx.warn(CL.duplicate_text(ctx.st, own, [link_id]))
    return mine


def _warn_cad_read(ctx, cad: cadio.Cad) -> None:
    if cad.rejected or cad.paper_space:
        top = ", ".join(f"{k} {u['count']}" for k, u in sorted(cad.unsupported.items(), key=lambda kv: (-kv[1]["count"], kv[0]))[:4])
        ctx.warn(f"DXF 에서 읽지 못한 모델 공간 엔티티 {cad.rejected}개({top or '값 오류'})·종이 공간 엔티티 {cad.paper_space}개는 그리지 않았다(cad.inspect 로 이유를 보세요)")


# ================================================================ cad.inspect
class CadInspect(A):
    path: str | None = Field(None, max_length=260, description="작업 폴더 안의 DXF(ASCII) 파일")
    text: Annotated[str, Field(max_length=TEXT_MAX)] | None = Field(None, description="DXF 텍스트를 직접 넘긴다(256KB 이하). path 와 함께 줄 수 없다")
    limit: int = Field(LAYERS_SHOWN, ge=1, le=500, description="한 번에 돌려줄 층 수 상한. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor(층 목록의 다음 쪽)")

    @model_validator(mode="after")
    def _one(self):
        if (self.path is None) == (self.text is None):
            raise ValueError("path(파일) 또는 text(DXF 텍스트) 중 하나만 준다")
        return self


@command("cad.inspect", kind="query", risk="read", group="cad",
         summary="DXF(ASCII)를 읽어 단위($INSUNITS)·범위·층·엔티티 종류별 수·못 읽는 엔티티(이유)를 돌려준다. 프로젝트는 바꾸지 않는다",
         args=CadInspect, needs_project=False, idempotent=True, since="0.47", examples=[{"text": EXAMPLE_DXF}])
def cad_inspect(env, a: CadInspect):
    """규칙:
    - 읽는 것은 2D 선(LINE·LWPOLYLINE·POLYLINE·CIRCLE·ARC·TEXT)과 BLOCK/INSERT 의 이동·회전·축척 전개다. 호(bulge·ARC)는 5도 간격 꺾은선으로 근사한다
    - 못 읽는 종류(HATCH·MTEXT·DIMENSION·SPLINE 등)는 종류별로 세고 이유를 적는다. 종이 공간 엔티티는 세기만 한다
    - 바이너리 DXF·DWG·UTF-16 은 거절(CONSTRAINT, details.reason). 상한: 파일 16MB·엔티티 100,000·전개 항목 300,000
    - units.unit 이 null 이면 도면 단위를 모른다(cad.link 에 unit 을 명시한다)"""
    if a.text is not None:
        try:
            cad = cadio.read(a.text.encode("utf-8"))
        except cadio.CadError as ex:
            raise _cad_error(ex, "/text") from None
        shown_path = None
    else:
        p, cad = _load(env.workspace, a.path, fresh=True)
        shown_path = _rel_path(env.workspace, p)
    name, src, k = cadio.scale_of(cad, None)
    layers = [{"name": limits.clip_chars(n, 60), "entities": v["entities"], "prims": v["prims"], **({"off": True} if v["off"] else {}), **({"frozen": True} if v["frozen"] else {})}
              for n, v in sorted(cad.layers.items())]
    unsup = sorted(cad.unsupported.items(), key=lambda kv: (-kv[1]["count"], kv[0]))
    base = {"path": shown_path, "bytes": cad.size, "sha256": cad.sha256, "encoding": cad.encoding, "version": cad.version,
            "units": {"insunits": cad.insunits, "unit": name, "mm_per_unit": k, "source": src, "measurement": cad.measurement},
            "extents": {"drawing": _round(cad.extents), "mm": None if (cad.extents is None or k is None) else _round([v * k for v in cad.extents])},
            "entities": dict(sorted(cad.counts.items())[:TYPES_SHOWN]), "entity_types": len(cad.counts),
            "counts": {"entities": sum(cad.counts.values()), "readable": cad.supported(), "rejected": cad.rejected, "paper_space": cad.paper_space, "prims": len(cad.prims),
                       "arcs_approximated": cad.approx, "blocks": cad.blocks, "inserts": cad.inserts},
            "unsupported": [{"type": t, "count": u["count"], "reason": limits.clip_chars(u["reasons"][0], REASON_MAX)} for t, u in unsup[:UNSUP_SHOWN]], "unsupported_types": len(unsup),
            "layers_total": len(layers)}
    if cad.notes:
        base["notes"] = [limits.clip_chars(x, 120) for x in cad.notes[:3]]
    start = _dec_cursor(a.cursor, "int") or 0
    window = layers[start:start + a.limit]
    shown, cut = _fit(window, base=base, cursor_of=lambda i: _enc_cursor(start + i + 1))
    more = start + len(shown) < len(layers)
    return {**base, "layers": shown, "page": _page(_enc_cursor(start + len(shown)) if more else None, len(layers), cut)}


# ================================================================ cad.link
class CadLink(A):
    id: Id | None = None
    view: Id = Field(description="링크를 둘 뷰(평면·단면·입면·배치도·제도·범례 뷰). align=shared 는 평면·배치도만")
    path: str = Field(min_length=1, max_length=260, description="작업 폴더 안의 DXF(ASCII) 파일. 링크는 이 파일을 참조한다(파일을 프로젝트에 넣지 않는다)")
    unit: Unit | None = Field(None, description="도면 단위. 생략하면 머리의 $INSUNITS(1 in·2 ft·4 mm·5 cm·6 m 등). 머리에 단위가 없으면(0·없음) 반드시 준다. 주면 머리보다 우선한다")
    align: Align = Field("internal", description="맞춤: internal = 도면 원점을 프로젝트 내부 원점에 놓는다. shared = 도면 좌표를 공유 좌표(동·북)로 보고 내부 좌표로 바꿔 놓는다(coords.set). center = 원본 전체 범위의 중심을 뷰 원점에 놓는다(보일 층과 무관)")
    layers: LayerList | None = Field(None, description="보일 층 이름 목록(파일의 층 이름 그대로). 생략하면 파일에서 꺼지거나 동결되지 않은 모든 층")
    name: Name | None = Field(None, description="링크 이름(생략하면 파일 이름). 층 스타일은 이름이 아니라 원본 층 이름으로 정한다(draft.layer.set CAD-<층>)")
    offset: Point2 | None = Field(None, description="오프셋 [x, y] mm(뷰 좌표). 맞춤·회전 뒤에 더한다. 생략하면 0")
    rotation: Rotation | None = Field(None, description="회전(도, 반시계). 기준점 둘레로 돌린다(기본은 맞춰진 기준점: internal·shared 는 도면 원점이 놓인 자리, center 는 범위 중심. pivot 으로 고른다). 생략하면 0")
    pivot: Pivot | None = Field(None, description=PIVOT_DESC)
    clip: bool = Field(False, description="참이면 이 링크를 속한 뷰의 자르기(crop) 사각형으로 선분 단위로 잘라 그린다(밖은 버리고 경계에서 자른다). 자르기가 없는 뷰에서는 영향이 없다. 기본은 자르지 않는다(이전 동작)")


def _check_layers(cad: cadio.Cad, layers) -> list:
    unknown = sorted(set(layers) - set(cad.layers))
    if unknown:
        raise DobimError("NOT_FOUND", f"파일에 없는 층이 있다: {', '.join(limits.clip_chars(x, 30) for x in unknown[:5])}", path="/layers",
                         hint="cad.inspect 의 layers 로 층 이름을 확인하세요", details={"missing": unknown[:10], "count": len(unknown)})
    return sorted(set(layers))


def _view_gate(ctx, vid: str, align: str) -> None:
    vt = ctx.row(vid, "view")["params"]["type"]
    if vt not in CL.VIEW_TYPES:
        raise DobimError("CONSTRAINT", f"{vt} 뷰에는 CAD 를 링크할 수 없다", path="/view", hint="평면·단면·입면·배치도·제도·범례 뷰에 링크합니다")
    if align == "shared" and vt not in CL.SHARED_VIEWS:
        raise DobimError("CONSTRAINT", "align=shared 는 평면·배치도 뷰에만 쓴다(단면·입면·제도·범례 뷰의 좌표는 공유 좌표와 뜻이 다르다)", path="/align")


@command("cad.link", kind="mutation", risk="write", group="cad",
         summary="뷰에 DXF(ASCII)를 밑그림으로 링크한다(뷰 전용 비 IFC 요소: 경로·해시·단위·정렬·보일 층). 선 데이터는 저장하지 않고 그릴 때 원본에서 읽는다",
         args=CadLink, since="0.47", examples=[{"view": F.V1, "path": "cad-example.dxf"}, {"view": F.V1, "path": "cad-example.dxf", "align": "center", "offset": [1000, 500], "rotation": 90},
                                               {"view": F.V1, "path": "cad-example.dxf", "rotation": 30, "pivot": [3000, 0]}])
def cad_link(ctx, a: CadLink):
    """규칙:
    - 도면 단위는 unit 인자 > 머리 $INSUNITS 순이다. 둘 다 없으면 거절(CONSTRAINT)하고 unit 을 요구한다. 내부 mm 로 환산해 그린다
    - align=internal 은 도면 원점 = 내부 원점, shared 는 도면 좌표를 공유 좌표(coords.set)로 보고 내부 좌표로 바꾼다(평면·배치도만), center 는 원본 전체 범위의 중심을 뷰 원점에 놓는다
    - 배치 순서는 원본 -> 맞춤 -> 회전(rotation, 기준점 둘레) -> 오프셋(offset, 뷰 좌표 mm)이다. 모두 생략한 링크는 이전과 같다(저장 행에 키가 없다)
    - 회전 기준점 pivot(W2 쉰일곱 번째 PR): 생략·auto 는 맞춰진 기준점, origin 은 도면 원점, center 는 원본 범위의 중심, [x, y] 는 원본 도면 좌표(파일 단위) 한 점. 회전(rotation)이 있어야 줄 수 있다
    - 종속 뷰는 부모 뷰의 링크를 배치 그대로 이어받아 자기 자르기 안만 보인다(링크를 따로 둘 필요가 없다). clip=true 는 링크를 둔 뷰 자신의 자르기로 자른다
    - 뷰 좌표가 ±1e7 mm 를 넘는 도면은 거절한다. 읽지 못한 엔티티가 있으면 경고한다(cad.inspect 로 이유 확인)
    - 그릴 때 원본이 없거나(missing)·바뀌었거나(stale: cad.reload 로 맞춘다)·못 읽으면(error) 그 링크를 그리지 않고 도면 내보내기가 경고한다"""
    links = _links(ctx.st)
    if len(links) >= CL.LINKS_MAX or sum(1 for r in links.values() if r["params"]["view"] == a.view) >= CL.LINKS_PER_VIEW:
        raise DobimError("CONSTRAINT", f"CAD 링크는 프로젝트 {CL.LINKS_MAX}개·뷰마다 {CL.LINKS_PER_VIEW}개까지다", path="/view")
    _view_gate(ctx, a.view, a.align)
    ws = ctx.eng.workspace
    path, cad = _load(ws, a.path, fresh=True)
    unit, src = _unit_for(cad, a.unit)
    hdr = cad.unit_name()
    if src == "explicit" and hdr is not None and cadio.UNIT_MM[hdr] != cadio.UNIT_MM[unit]:
        ctx.warn(f"unit={unit} 이 파일 머리의 $INSUNITS({hdr})와 다르다: unit 이 우선한다")
    layers = _check_layers(cad, a.layers) if a.layers is not None else None
    rel = _rel_path(ws, path)
    p = {"name": a.name or (Path(rel).stem[:64] or "CAD"), "view": a.view, "path": rel, "sha256": cad.sha256, "bytes": cad.size, "unit": unit, "align": a.align, "rev": 1}
    if layers is not None:
        p["layers"] = layers
    off, rot = _place(a.offset, a.rotation)
    if off is not None:
        p["offset"] = off
    if rot is not None:
        p["rotation"] = rot
    piv = _pivot_of(a.pivot)
    if piv is not None:
        if rot is None:
            raise _pivot_need_rotation()
        p["pivot"] = piv
    if a.clip:
        p["clip"] = True
    _check(p)
    box = _range_check(cad, p, _eff(ctx.st))
    _fresh_id(ctx, a, "cadlink")
    ctx.put_el(a.id, row("cadlink", "", "cad.link", p))
    ctx.rel("annot_of", a.id, a.view, True)
    _warn_cad_read(ctx, cad)
    _warn_dups(ctx, a.id)   # 종속 뷰에 부모가 이어받는 링크와 같은 링크를 직접 두면 같은 선이 두 번 그려진다(W2 쉰여덟 번째 PR)
    vis = sum(1 for pr in cad.prims if CL.layer_visible(cad, p, pr[1]))
    if not vis:
        ctx.warn("보일 항목이 없다(층이 모두 꺼져 있거나 고른 층에 읽을 수 있는 엔티티가 없다)")
    return {"id": a.id, "name": p["name"], "view": a.view, "path": rel, "unit": unit, "unit_source": src, "align": a.align, "sha256": cad.sha256,
            "layers": {"visible": len({pr[1] for pr in cad.prims if CL.layer_visible(cad, p, pr[1])}), "total": len(cad.layers)}, "prims": vis, "extents_mm": box,
            **({"offset": off} if off is not None else {}), **({"rotation": rot} if rot is not None else {}), **({"pivot": piv} if piv is not None else {}), **({"clip": True} if a.clip else {})}


# ================================================================ cad.reload
class CadReload(A):
    id: Id
    path: str | None = Field(None, min_length=1, max_length=260, description="원본을 옮겼으면 새 경로(작업 폴더 안). 생략하면 링크가 가진 경로를 다시 읽는다")


@command("cad.reload", kind="mutation", risk="write", group="cad",
         summary="링크의 원본 DXF 를 다시 읽어 해시를 갱신한다(경로를 옮겼으면 path). 해시가 같아도 파일 상태를 다시 본다. 원본이 없으면 거절하고 링크는 그대로 둔다",
         args=CadReload, since="0.47", examples=[{"id": F.CL1}])
def cad_reload(ctx, a: CadReload):
    """규칙:
    - 원본을 못 읽으면(없음·DXF 아님) 링크를 바꾸지 않고 거절한다. 읽으면 해시·바이트·rev 를 갱신한다(rev 는 늘 1 오른다)
    - 고른 층이 새 파일에 없으면 그 층만 빼고 경고한다. 단위·정렬은 그대로다(새 파일 머리의 단위가 다르면 경고)"""
    r = _link(ctx, a.id)
    p = dict(r["params"])
    ws = ctx.eng.workspace
    path, cad = _load(ws, a.path or p["path"], fresh=True)
    rel = _rel_path(ws, path)
    prev = p["sha256"]
    hdr = cad.unit_name()
    if hdr is not None and cadio.UNIT_MM[hdr] != cadio.UNIT_MM[p["unit"]]:
        ctx.warn(f"새 파일 머리의 $INSUNITS({hdr})가 링크의 unit({p['unit']})과 다르다: 필요하면 cad.set 으로 단위를 바꾸세요")
    dropped = []
    if "layers" in p:
        keep = [x for x in p["layers"] if x in cad.layers]
        dropped = [x for x in p["layers"] if x not in cad.layers]
        if dropped:
            ctx.warn(f"새 파일에 없는 층 {len(dropped)}개를 보일 층에서 뺐다: {', '.join(limits.clip_chars(x, 30) for x in dropped[:5])}")
        p["layers"] = keep
    p.update(path=rel, sha256=cad.sha256, bytes=cad.size, rev=p["rev"] + 1)
    _check(p)
    box = _range_check(cad, p, _eff(ctx.st))
    ctx.put_el(a.id, dict(r, params=p))
    _warn_cad_read(ctx, cad)
    return {"id": a.id, "changed": cad.sha256 != prev, "path": rel, "sha256": cad.sha256, "previous_sha256": prev, "rev": p["rev"],
            "prims": sum(1 for pr in cad.prims if CL.layer_visible(cad, p, pr[1])), "layers_dropped": dropped[:10], "extents_mm": box}


# ================================================================ cad.set
class CadSet(A):
    forbid_null = True
    id: Id
    unit: Unit | None = Field(None, description="새 도면 단위")
    align: Align | None = Field(None, description="새 맞춤(shared 는 평면·배치도만, center 는 원본 전체 범위의 중심을 뷰 원점에)")
    layers: LayerList | None = Field(None, description="보일 층 이름 목록(파일의 층 이름 그대로, 빈 목록이면 모두 숨김). all_layers 와 함께 줄 수 없다")
    all_layers: bool = Field(False, description="참이면 층 고르기를 풀어 파일에서 켜진 모든 층을 보인다")
    name: Name | None = Field(None, description="새 링크 이름")
    offset: Point2 | None = Field(None, description="새 오프셋 [x, y] mm(뷰 좌표). [0, 0] 이면 오프셋을 없앤다")
    rotation: Rotation | None = Field(None, description="새 회전(도, 반시계, 기준점 둘레). 0 이면 회전을 없앤다(회전 기준점도 함께 없어진다)")
    pivot: Pivot | None = Field(None, description=PIVOT_DESC + ". 주지 않으면 그대로, auto 를 주면 맞춤 기준점으로 되돌린다")
    clip: bool | None = Field(None, description="true 면 링크를 속한 뷰의 자르기 사각형으로 선분 단위로 잘라 그린다, false 면 자르지 않는다(키를 없앤다). 생략하면 그대로")

    @model_validator(mode="after")
    def _any(self):
        if len(self.model_fields_set - {"id"}) == 0 or (self.layers is not None and self.all_layers):
            raise ValueError("바꿀 필드가 없거나 layers 와 all_layers 를 함께 줬다")
        return self


@command("cad.set", kind="mutation", risk="write", group="cad",
         summary="CAD 링크의 도면 단위·맞춤(internal·shared·center)·오프셋·회전과 회전 기준점(pivot: origin·center·[x, y])·보일 층(레이어 보이기)·자르기(clip)·이름을 바꾼다. 층 이름은 원본 파일에 있어야 한다",
         args=CadSet, since="0.47", examples=[{"id": F.CL1, "layers": ["WALL"]}, {"id": F.CL1, "align": "center", "offset": [1000, 0], "rotation": 30}, {"id": F.CL1, "clip": True},
                                              {"id": F.CL1, "rotation": 45, "pivot": "center"}])
def cad_set(ctx, a: CadSet):
    r = _link(ctx, a.id)
    p = dict(r["params"])
    if a.unit is not None:
        p["unit"] = a.unit
    if a.align is not None:
        _view_gate(ctx, p["view"], a.align)
        p["align"] = a.align
    if a.name is not None:
        p["name"] = a.name
    if a.clip is not None:   # 정규형: 참일 때만 키를 둔다
        p.pop("clip", None)
        if a.clip:
            p["clip"] = True
    if a.offset is not None or a.rotation is not None:   # 배치: 주지 않은 쪽은 그대로, 0 을 주면 키를 지운다(정규형)
        off, rot = _place(a.offset, a.rotation)
        if a.offset is not None:
            p.pop("offset", None)
            if off is not None:
                p["offset"] = off
        if a.rotation is not None:
            p.pop("rotation", None)
            if rot is not None:
                p["rotation"] = rot
    if a.pivot is not None or a.rotation is not None:   # 회전 기준점: 주지 않으면 그대로, auto 는 키를 지운다, 회전이 없으면 기준점도 없다(정규형)
        piv = _pivot_of(a.pivot)
        if a.pivot is not None:
            p.pop("pivot", None)
            if piv is not None:
                p["pivot"] = piv
        if "pivot" in p and "rotation" not in p:
            if piv is not None:
                raise _pivot_need_rotation()
            p.pop("pivot")   # 회전을 없애면 기준점도 함께 없앤다
    cad = None
    if a.layers is not None or a.align is not None or a.unit is not None or a.offset is not None or a.rotation is not None or a.pivot is not None:
        st, why, cad = CL.file_state(ctx.eng.workspace, p)
        if cad is None and a.layers is not None:
            raise DobimError("CONSTRAINT", f"원본을 읽을 수 없어 층 이름을 확인할 수 없다: {why}", path="/layers", hint="cad.reload 로 원본을 먼저 맞추세요")
    if a.layers is not None:
        p["layers"] = _check_layers(cad, a.layers)
    if a.all_layers:
        p.pop("layers", None)
    _check(p)
    box = _range_check(cad, p, _eff(ctx.st)) if cad is not None else None
    ctx.put_el(a.id, dict(r, params=p))
    _warn_dups(ctx, a.id)   # 고친 링크가 이어받는 링크(또는 종속 뷰의 직접 링크)와 같아지면 알린다(W2 쉰여덟 번째 PR)
    return {"id": a.id, "name": p["name"], "unit": p["unit"], "align": p["align"], "layers": p.get("layers"), "extents_mm": box,
            **({"offset": p["offset"]} if "offset" in p else {}), **({"rotation": p["rotation"]} if "rotation" in p else {}), **({"pivot": p["pivot"]} if "pivot" in p else {}),
            **({"clip": True} if "clip" in p else {})}


# ================================================================ cad.unlink
class CadUnlink(A):
    id: Id


@command("cad.unlink", kind="mutation", risk="write", group="cad",
         summary="CAD 링크를 지운다(원본 파일은 건드리지 않는다). element.delete 도 같다",
         args=CadUnlink, since="0.47", examples=[{"id": F.CL1}])
def cad_unlink(ctx, a: CadUnlink):
    _link(ctx, a.id)
    _delete_one(ctx, a.id)
    return {"deleted": [a.id]}


# ================================================================ cad.dedupe
class CadDedupe(A):
    view: Id | None = Field(None, description="이 종속 뷰의 직접 링크만 본다(종속 뷰가 아니면 오류). 생략하면 모든 종속 뷰")
    dry_run: bool = Field(True, description="참(기본)이면 지울 링크만 알려 주고 아무것도 바꾸지 않는다. 거짓이면 그 직접 링크들을 지운다(cad.unlink 와 같다: 실행 취소로 되돌린다). "
                                           "이 인자는 봉투의 dry_run(트랜잭션을 되돌리는 시험 실행)과 별개다")


@command("cad.dedupe", kind="mutation", risk="write", group="cad",
         summary="종속 뷰에 직접 둔 CAD 링크 중 부모 뷰에서 이어받는 링크와 같은 그림(원본 해시·단위·맞춤·층·오프셋·회전·회전 기준점이 같다: cad.list 의 duplicates_inherited)인 것을 지운다. "
                 "부모 뷰의 링크는 건드리지 않는다. 기본(dry_run 참)은 지울 링크만 알려 준다",
         args=CadDedupe, since="0.60", examples=[{}, {"view": F.VX1, "dry_run": False}])
def cad_dedupe(ctx, a: CadDedupe):
    if a.view is not None and "dependent_of" not in ctx.row(a.view, "view")["params"]:
        raise DobimError("CONSTRAINT", "종속 뷰가 아니다: 이어받는 링크가 없어 겹칠 수 없다", path="/view", hint="view.duplicate 로 만든 종속 뷰의 id 를 주세요")
    dm = CL.duplicate_map(ctx.st)   # 종속 뷰의 직접 링크 -> 같은 그림인 이어받는 부모 링크(115·117절의 같은 링크 판정 CL.same_drawing). 겹침이 없으면 빈 dict
    ids = sorted(i for i in dm if a.view is None or ctx.st.el[i]["params"]["view"] == a.view)
    items = [{"id": i, "name": ctx.st.el[i]["params"]["name"], "view": ctx.st.el[i]["params"]["view"], "duplicates_inherited": dm[i]} for i in ids]
    if not a.dry_run:
        for i in ids:
            _delete_one(ctx, i)
    return {"dry_run": a.dry_run, "count": len(ids), "items": items, "deleted": [] if a.dry_run else ids}


# ================================================================ cad.list
class CadList(A):
    view: Id | None = Field(None, description="이 뷰의 링크만")
    limit: int = Field(50, ge=1, le=500, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("cad.list", kind="query", risk="read", group="cad",
         summary="CAD 링크 목록(뷰·경로·단위·정렬·보일 층)과 원본 상태(ok·missing·stale·error·denied). 종속 뷰에 부모가 이어받는 링크와 같은 링크가 직접 있으면(같은 선이 두 번 그려진다) duplicates_inherited·duplicated_by 로 알리고 경고한다",
         args=CadList, idempotent=True, since="0.47", examples=[{}, {"view": F.V1}, {"view": F.VX1}])
def cad_list(ctx, a: CadList):
    ids = sorted(i for i, r in _links(ctx.st).items() if a.view is None or r["params"]["view"] == a.view)
    heirs = VDP.dependents_map(ctx.st) if ctx.st.by_kind.get("cadlink") else {}   # 부모 뷰 -> 종속 뷰들: 종속 뷰가 이어받는 링크는 inherited_by 로 알린다(종속 뷰가 없으면 응답은 이전과 같다)
    inherited = []
    if a.view is not None and a.view in ctx.st.el and ctx.st.el[a.view]["kind"] == "view" and "dependent_of" in ctx.st.el[a.view]["params"]:
        inherited = sorted(i for i, r in _links(ctx.st).items() if r["params"]["view"] == ctx.st.el[a.view]["params"]["dependent_of"])   # 이 종속 뷰가 부모에게서 이어받는 링크
    dm = CL.duplicate_map(ctx.st)   # 종속 뷰에 직접 둔 링크 -> 같은 그림인 이어받는 부모 링크(W2 쉰여덟 번째 PR): 겹침이 없으면 빈 dict 라 응답은 이전과 같다
    dup_by: dict = {}
    for own, hit in dm.items():
        for h in hit:
            dup_by.setdefault(h, []).append(own)
    related = sorted({i for i in ids if i in dm} | {o for i in ids for o in dup_by.get(i, ())})
    if related:
        ctx.warn(f"종속 뷰의 CAD 링크 {len(related)}개가 부모 뷰에서 이어받는 링크와 같은 원본·배치라 같은 선이 두 번 그려진다: {', '.join(related[:5])}"
                 f"{' 외' if len(related) > 5 else ''}(항목의 duplicates_inherited·duplicated_by 로 짝을 본다. 의도한 겹침이 아니면 cad.unlink 로 하나를 지우세요)")
    after = _dec_cursor(a.cursor, "id")
    start = 0 if after is None else next((k for k, e in enumerate(ids) if e == after), -1) + 1
    rows = []
    for i in ids[start:start + a.limit]:
        p = ctx.st.el[i]["params"]
        st, why, cad = CL.file_state(ctx.eng.workspace, p)
        item = {"id": i, "name": limits.clip_chars(p["name"], 40), "view": p["view"], "path": limits.clip_chars(p["path"], 80), "unit": p["unit"], "align": p["align"],
                "layers": p.get("layers", "all") if len(p.get("layers", ())) <= 6 else {"count": len(p["layers"])}, "rev": p["rev"], "status": st}
        if why:
            item["reason"] = limits.clip_chars(why, 100)
        placed = p["align"] == "center" or "offset" in p or "rotation" in p   # 배치를 바꾼 링크만 배치 값과 변환된 뷰 좌표 범위를 낸다(없으면 응답은 이전과 같다)
        if "offset" in p:
            item["offset"] = p["offset"]
        if "rotation" in p:
            item["rotation"] = p["rotation"]
        if "pivot" in p:
            item["pivot"] = p["pivot"]
        if "clip" in p:
            item["clip"] = True
        if p["view"] in heirs:
            item["inherited_by"] = len(heirs[p["view"]])
        if i in dm:   # 이 링크는 종속 뷰가 부모에게서 이어받는 링크와 같은 그림이다(같은 선이 두 번 그려진다)
            item["duplicates_inherited"] = dm[i][:8]
        if i in dup_by:   # 이 링크와 같은 그림의 직접 링크가 종속 뷰에 있다
            item["duplicated_by"] = dup_by[i][:8]
        if cad is not None and st == "ok":
            item["prims"] = sum(1 for pr in cad.prims if CL.layer_visible(cad, p, pr[1]))
            if placed:
                item["extents_mm"] = _round(CL.extents_view(cad, p, _eff(ctx.st)))
            if "pivot" in p:   # 회전 기준점이 뷰에서 놓인 자리(mm, 오프셋 포함): 회전해도 움직이지 않는 점
                f, _rot = CL.mapper(p, _eff(ctx.st) if p["align"] == "shared" else None, cad)
                item["pivot_view"] = _round(list(f(*CL.pivot_point(p, cad))))
        rows.append(item)
    shown, cut = _fit(rows, base={"total": len(ids), **({"inherited": inherited} if inherited else {})}, cursor_of=lambda k: _enc_cursor(ids[start + k]))
    more = start + len(shown) < len(ids)
    return {"items": shown, **({"inherited": inherited} if inherited else {}), "page": _page(_enc_cursor(ids[start + len(shown) - 1]) if more and shown else None, len(ids), cut)}


# ================================================================ cad.explode
class CadExplode(A):
    id: Id
    keep: bool = Field(False, description="참이면 링크를 남긴다(같은 선이 겹쳐 그려진다). 기본은 풀면서 링크를 지운다")


def _chunks(pts: list, closed: bool) -> list[list]:
    """꺾은선 점 목록을 2D 작도 폴리선 상한(256점)에 맞게 나눈다. 닫힌 꺾은선은 첫 점을 끝에 되풀이해 열린 조각으로 낸다. 같은 점이 이어지면 줄인다."""
    q = [pts[0]]
    for x in pts[1:] + ([pts[0]] if closed else []):
        if x != q[-1]:
            q.append(x)
    out, step = [], K.DRAFT_PTS_MAX - 1
    for i in range(0, len(q) - 1, step):
        out.append(q[i:i + K.DRAFT_PTS_MAX])
    return [c for c in out if len(c) >= 2]


@command("cad.explode", kind="mutation", risk="write", group="cad",
         summary="CAD 링크를 2D 작도 요소(선·폴리선·원·문자, 층 CAD-<원본 층>)로 풀어 뷰 안에서 고칠 수 있게 한다. 기본은 링크를 지운다. 한 번의 실행 취소 단위",
         args=CadExplode, since="0.47", examples=[{"id": F.CL1}])
def cad_explode(ctx, a: CadExplode):
    """규칙:
    - 원본이 ok 일 때만 푼다. 요소 수 상한 2,000(넘으면 cad.set 의 layers 로 줄인다). 호는 5도 간격 꺾은선으로, 닫힌 꺾은선은 닫힘으로 푼다(256점을 넘으면 조각으로 나눈다)
    - 글은 글 높이(용지 mm, 0.5~100 으로 맞춤)·회전·정렬을 옮긴다. 층 스타일·색·굵기는 draft.layer.set(CAD-<층>)이 정한다"""
    r = _link(ctx, a.id)
    p = r["params"]
    vr = ctx.row(p["view"], "view")
    st, why, cad = CL.file_state(ctx.eng.workspace, p)
    if st != "ok":
        raise DobimError("CONSTRAINT", f"원본이 {st} 라 풀 수 없다: {why}", path="/id", hint="cad.reload 로 원본을 맞춘 뒤 다시 하세요")
    eff = _eff(ctx.st) if p["align"] == "shared" else None
    shapes, dropped = CL.shapes(p, cad, float(vr["params"]["scale"]), eff)
    planned = []
    for lay, kind, d in shapes:
        if kind == "poly":
            for c in _chunks(d["pts"], d["closed"]):
                planned.append((lay, {"shape": "line" if len(c) == 2 else "polyline", "pts": [list(x) for x in c], "closed": False}))
        elif kind == "circle":
            planned.append((lay, {"shape": "circle", "pts": [list(d["c"])], "r": d["r"]}))
        else:
            planned.append((lay, {"shape": "text", "pts": [list(d["at"])], "text": d["text"], "size": min(100.0, max(0.5, d["size"])), "a0": d["ang"], "align": d["anchor"]}))
    if len(planned) > EXPLODE_MAX:
        raise DobimError("CONSTRAINT", f"풀 요소가 {len(planned)}개다(상한 {EXPLODE_MAX})", path="/id", hint="cad.set 의 layers 로 보일 층을 줄이고 다시 하세요")
    base = {"closed": False, "r": 0.0, "a0": 0.0, "a1": 0.0, "text": "", "size": 2.5, "off": 0.0, "fill": "none", "align": "start", "weight": None, "linetype": None, "color": None, "group": None}
    made = []
    for lay, d in planned:
        nid = ctx.new_id("draft")
        q = {**base, **d, "name": f"DR-{nid[-6:]}", "view": p["view"], "layer": lay}
        err = K.row_params_error("draft", q)
        if err is not None:
            raise DobimError("CONSTRAINT", f"2D 작도 요소로 옮길 수 없는 항목이 있다: {err}", path="/id")
        ctx.put_el(nid, row("draft", "", "draft.basic", q))
        ctx.rel("annot_of", nid, p["view"], True)
        made.append(nid)
    if dropped:
        ctx.warn(f"뷰 좌표 상한을 넘는 항목 {dropped}개는 풀지 않았다")
    deleted = []
    if not a.keep:
        _delete_one(ctx, a.id)
        deleted = [a.id]
    return {"created": len(made), "first": made[:5], "deleted": deleted, "view": p["view"]}

# ================================================================ cad.copy_to_view
class CadCopyToView(A):
    id: Id = Field(description="복사할 CAD 링크 id")
    view: Id = Field(description="링크를 복사해 둘 뷰(다른 뷰). 종속 뷰도 되지만 종속 뷰는 부모의 링크를 이미 이어받아 보여 주므로 같은 링크를 복사하면 두 번 그려진다")
    new_id: Id | None = Field(None, description="새 링크 id (생략하면 결정적으로 만든다)")


@command("cad.copy_to_view", kind="mutation", risk="write", group="cad",
         summary="CAD 링크를 다른 뷰로 복사한다(경로·해시·단위·맞춤·오프셋·회전·보일 층은 그대로, 새 id). 원본 링크는 그대로 둔다",
         args=CadCopyToView, since="0.53", examples=[{"id": F.CL1, "view": F.V2}])
def cad_copy_to_view(ctx, a: CadCopyToView):
    """규칙:
    - 같은 뷰로는 복사하지 않는다(같은 파일을 한 뷰에 두 번 놓으려면 cad.link 를 다시 부른다). 복사본은 원본과 따로 고친다
    - align=shared 링크는 평면·배치도 뷰로만 복사한다. 프로젝트 256개·뷰마다 32개 상한
    - 원본 파일이 ok 가 아니어도 링크 기록은 복사하고 경고한다(복사본도 그리지 않는다. cad.reload 로 맞춘다)
    - 종속 뷰는 부모 뷰의 링크를 이미 이어받는다. 이어받는 링크와 같은 그림(원본 해시·단위·맞춤·층·오프셋·회전·기준점이 같다)이면 거절하지 않고 경고하며
      응답에 duplicates_inherited(겹치는 부모 링크 id)를 싣는다(의도한 이중 배치일 수 있다. 그림은 바꾸지 않는다)"""
    r = _link(ctx, a.id)
    p = r["params"]
    if a.view == p["view"]:
        raise DobimError("CONSTRAINT", "원본 링크가 이미 그 뷰에 있다", path="/view", hint="같은 파일을 한 뷰에 또 놓으려면 cad.link 를 다시 부릅니다")
    _view_gate(ctx, a.view, p["align"])
    if len(_links(ctx.st)) >= CL.LINKS_MAX or sum(1 for q in _links(ctx.st).values() if q["params"]["view"] == a.view) >= CL.LINKS_PER_VIEW:
        raise DobimError("CONSTRAINT", f"CAD 링크는 프로젝트 {CL.LINKS_MAX}개·뷰마다 {CL.LINKS_PER_VIEW}개까지다", path="/view")
    h = SimpleNamespace(id=a.new_id)
    _fresh_id(ctx, h, "cadlink")
    a.new_id = h.id   # 로그에 새 id 를 적어 재생이 같은 id 를 만들게 한다
    q = {**p, "view": a.view}
    _check(q)
    ctx.put_el(h.id, dict(r, params=q))
    ctx.rel("annot_of", h.id, a.view, True)
    st, why, _cad = CL.file_state(ctx.eng.workspace, p)
    if st != "ok":
        ctx.warn(f"원본이 {st} 이라 복사본도 그리지 않는다: {limits.clip_chars(why, 100)}")
    dup = _warn_dups(ctx, h.id)   # 종속 뷰는 부모의 링크를 이미 이어받는다: 같은 링크의 복사본이면 같은 선이 두 번 그려진다. 거절하지 않고 경고와 duplicates_inherited 로 알린다
    return {"id": h.id, "source": a.id, "view": a.view, "name": q["name"], **({"duplicates_inherited": dup} if dup else {})}
