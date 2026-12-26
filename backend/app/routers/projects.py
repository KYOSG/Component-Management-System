from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import Item, Project, ProjectLine, User, utcnow
from app.schemas import AdoptOut, BulkAddOut, CheckoutOut, CheckoutReasonIn, LineOut, ProjectBrief, ProjectOut, ProjectUpdate, ReplaceIn, StockDeltaIn
from app.services.bom import BomError, ParsedLine, parse_upload
from app.services.lcsc import LcscError, fetch_lcsc
from app.services.deepseek import AiRun
from app.services.system_config import read_settings
from app.services.matching import apply_match, recommend_pending
from app.services.specs import dump_specs
from app.services.stock import change_quantity, create_group, finalize_group, place_snapshots

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["projects"])
CONFIRMED_STATUSES = ("matched", "insufficient")


def _place_text(place: dict) -> str:
    quantity = place.get("quantity", 0)
    if place.get("location_type") == "tape_reel" or place.get("reel_label"):
        box = place.get("box_name") or "料卷盒"
        label = place.get("reel_label") or "料卷"
        return f"{box} {label}（库存 {quantity}）"
    if place.get("box_name") and place.get("row") and place.get("col"):
        return f"{place['box_name']} {place['row']}-{place['col']}（库存 {quantity}）"
    return f"未入盒（库存 {quantity}）"


def _location(record: dict) -> str:
    places = record.get("places")
    if isinstance(places, list) and places:
        return "；".join(_place_text(place) for place in places if isinstance(place, dict))
    if record.get("box_name") and record.get("row") and record.get("col"):
        place = f"{record['box_name']} {record['row']}-{record['col']}"
    else:
        place = "未入盒"
    return f"{place}（库存 {record.get('quantity', 0)}）"


def _record_locations(record: dict) -> list[str]:
    places = record.get("places")
    if isinstance(places, list) and places:
        return [_place_text(place) for place in places if isinstance(place, dict)]
    return [_location(record)]


def line_out(line: ProjectLine, *, include_match: bool = True) -> LineOut:
    suggestions: dict = {}
    if include_match:
        try:
            suggestions = json.loads(line.suggestions_json or "{}")
        except json.JSONDecodeError:
            suggestions = {}
        if not isinstance(suggestions, dict):
            suggestions = {}
    records = suggestions.get("exact_hits") or []
    replacement = None
    if not records and line.matched_item_id:
        candidate = next((item for item in suggestions.get("candidates") or []
                          if isinstance(item, dict) and item.get("item_id") == line.matched_item_id), None)
        if candidate:
            records = [candidate]
            replacement = {
                "lcsc_code": candidate.get("lcsc_code") or "",
                "mpn": candidate.get("mpn") or "",
                "product_name": candidate.get("name") or "",
                "category": candidate.get("category") or "",
                "footprint": candidate.get("footprint") or "",
            }
    risks = suggestions.get("risks") or []
    if not isinstance(risks, list):
        risks = []
    stock = records[0].get("quantity") if records and isinstance(records[0], dict) else None
    return LineOut(
        replacement=replacement,
        id=line.id,
        line_no=line.line_no,
        designators=line.designators or "",
        quantity_per_board=line.quantity_per_board or 0,
        quantity_required=line.quantity_required or 0,
        lcsc_code=line.lcsc_code or "",
        mpn=line.mpn or "",
        brand=line.brand or "",
        footprint=line.footprint or "",
        params=line.params or "",
        category=line.category or "",
        product_name=line.product_name or "",
        match_status=(line.match_status or "") if include_match else "",
        matched_item_id=line.matched_item_id if include_match else None,
        reason="" if suggestions.get("reason") == "立创编号一致" else (suggestions.get("reason") or ""),
        risks=[risk for risk in risks if isinstance(risk, str)],
        locations=[text for record in records if isinstance(record, dict) for text in _record_locations(record)],
        stock=stock,
        matched_at=line.matched_at if include_match else None,
    )


def _refresh_matched_stock(db: Session, lines: list[ProjectLine]) -> None:
    """按当前库存刷新已匹配明细的库存快照，不重新匹配也不改动匹配结果。"""
    item_ids = {line.matched_item_id for line in lines if line.matched_item_id}
    if not item_ids:
        return
    items = {
        item.id: item
        for item in db.scalars(select(Item).where(Item.id.in_(item_ids))).all()
    }
    snapshots = place_snapshots(db, list(items))
    changed = False
    for line in lines:
        item = items.get(line.matched_item_id) if line.matched_item_id else None
        if item is None:
            continue
        if _sync_stock_snapshot(line, item, snapshots.get(item.id, [])):
            changed = True
    if changed:
        db.commit()


def _sync_stock_snapshot(line: ProjectLine, item: Item, places: list[dict]) -> bool:
    try:
        suggestions = json.loads(line.suggestions_json or "{}")
    except json.JSONDecodeError:
        suggestions = {}
    if not isinstance(suggestions, dict):
        suggestions = {}
    quantity = item.quantity or 0
    for key in ("exact_hits", "candidates"):
        records = suggestions.get(key) or []
        if not isinstance(records, list):
            continue
        for record in records:
            if isinstance(record, dict) and record.get("item_id") == item.id:
                record["quantity"] = quantity
                record["places"] = places
    new_json = json.dumps(suggestions, ensure_ascii=False)
    new_status = line.match_status
    if line.match_status in CONFIRMED_STATUSES:
        new_status = "insufficient" if quantity < (line.quantity_required or 0) else "matched"
    if new_json == (line.suggestions_json or "{}") and new_status == line.match_status:
        return False
    line.suggestions_json = new_json
    line.match_status = new_status
    return True


def project_out(db: Session, project: Project) -> ProjectOut:
    lines = db.scalars(
        select(ProjectLine).where(ProjectLine.project_id == project.id).order_by(ProjectLine.line_no, ProjectLine.id)
    ).all()
    _refresh_matched_stock(db, list(lines))
    ai_enabled = read_settings(db).ai_enabled
    return ProjectOut(
        id=project.id,
        name=project.name,
        source_filename=project.source_filename,
        format=project.format,
        purchase_sets=project.purchase_sets,
        order_no=project.order_no or "",
        imported_at=project.imported_at,
        line_count=len(lines),
        ai_enabled=ai_enabled,
        lines=[line_out(line) for line in lines],
    )


def _enrich_lines(lines: list[ParsedLine]) -> None:
    targets = [line for line in lines if line.needs_lcsc_enrich and line.lcsc_code]
    if not targets:
        return
    with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        futures = {pool.submit(fetch_lcsc, line.lcsc_code): line for line in targets}
        for future in as_completed(futures):
            line = futures[future]
            try:
                info = future.result()
            except Exception:
                logger.warning("立创编号 %s 查询失败，保留 BOM 原值", line.lcsc_code)
                continue
            line.mpn = info.get("mpn") or line.mpn
            line.brand = info.get("brand") or line.brand
            line.footprint = info.get("footprint") or line.footprint
            line.params = info.get("params") or line.params
            line.product_name = info.get("name") or line.product_name
            line.category = info.get("category") or line.category

def _find_lib_item(db: Session, user_id: int, line: ProjectLine) -> Item | None:
    code = (line.lcsc_code or "").strip().upper()
    if code:
        return db.scalar(select(Item).where(Item.user_id == user_id, Item.lcsc_code == code))
    if not line.mpn or not line.footprint:
        return None
    matches = db.scalars(select(Item).where(
        Item.user_id == user_id, Item.mpn == line.mpn, Item.footprint == line.footprint
    ).limit(2)).all()
    return matches[0] if len(matches) == 1 else None


def _library_suggestions(item: Item, places: list[dict]) -> dict:
    cell = next((place for place in places if place.get("location_type") == "box_cell"), None)
    record = {
        "item_id": item.id,
        "lcsc_code": item.lcsc_code or "",
        "mpn": item.mpn or "",
        "name": item.name or "",
        "footprint": item.footprint or "",
        "category": item.category or "",
        "quantity": item.quantity or 0,
        "box_name": (cell or {}).get("box_name") or "",
        "row": (cell or {}).get("row"),
        "col": (cell or {}).get("col"),
        "places": places,
        "suitable": True,
        "reason": "已在物料库",
        "risks": [],
    }
    return {"source": "library", "reason": "已在物料库", "risks": [], "exact_hits": [record], "candidates": []}


def _link_line(db: Session, line: ProjectLine, item: Item) -> None:
    places = place_snapshots(db, [item.id]).get(item.id, [])
    line.matched_item_id = item.id
    line.match_status = "insufficient" if (item.quantity or 0) < (line.quantity_required or 0) else "matched"
    line.suggestions_json = json.dumps(_library_suggestions(item, places), ensure_ascii=False)
    line.matched_at = utcnow()


def _use_item_on_line(db: Session, line: ProjectLine, item: Item) -> None:
    before = item.quantity
    line.lcsc_code = item.lcsc_code or ""
    line.mpn = item.mpn or ""
    line.brand = item.brand or ""
    line.footprint = item.footprint or ""
    line.params = item.params or ""
    line.product_name = item.name or ""
    line.category = item.category or ""
    _link_line(db, line, item)
    item.quantity = before
    suggestions = json.loads(line.suggestions_json or "{}")
    suggestions["reason"] = ""
    for record in suggestions.get("exact_hits") or []:
        if isinstance(record, dict):
            record["reason"] = ""
    line.suggestions_json = json.dumps(suggestions, ensure_ascii=False)


def _patch_stock(line: ProjectLine, item: Item) -> None:
    try:
        suggestions = json.loads(line.suggestions_json or "{}")
    except json.JSONDecodeError:
        suggestions = {}
    if not isinstance(suggestions, dict):
        suggestions = {}
    for key in ("exact_hits", "candidates"):
        records = suggestions.get(key) or []
        if not isinstance(records, list):
            continue
        for record in records:
            if isinstance(record, dict) and record.get("item_id") == item.id:
                record["quantity"] = item.quantity or 0
    line.suggestions_json = json.dumps(suggestions, ensure_ascii=False)
    if line.match_status in ("matched", "insufficient"):
        line.match_status = "insufficient" if (item.quantity or 0) < (line.quantity_required or 0) else "matched"


def _own_line(db: Session, project: Project, line_id: int) -> ProjectLine:
    line = db.scalar(select(ProjectLine).where(ProjectLine.id == line_id, ProjectLine.project_id == project.id))
    if line is None:
        raise HTTPException(status_code=404, detail="明细不存在")
    return line


def _own_project(db: Session, user: User, project_id: int) -> Project:
    project = db.scalar(select(Project).where(Project.id == project_id, Project.user_id == user.id))
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@router.get("", response_model=list[ProjectBrief])
def list_projects(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ProjectBrief]:
    rows = db.execute(
        select(Project, func.count(ProjectLine.id))
        .outerjoin(ProjectLine, ProjectLine.project_id == Project.id)
        .where(Project.user_id == user.id)
        .group_by(Project.id)
        .order_by(Project.id.desc())
    ).all()
    return [
        ProjectBrief(
            id=project.id,
            name=project.name,
            source_filename=project.source_filename,
            format=project.format,
            purchase_sets=project.purchase_sets,
            order_no=project.order_no or "",
            imported_at=project.imported_at,
            line_count=count,
        )
        for project, count in rows
    ]


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ProjectOut:
    project = _own_project(db, user, project_id)
    apply_match(db, user.id, project, refresh_only=True)
    return project_out(db, project)


@router.delete("/{project_id}")
def delete_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    project = _own_project(db, user, project_id)
    db.execute(delete(ProjectLine).where(ProjectLine.project_id == project.id))
    db.delete(project)
    db.commit()
    return {"ok": True}


@router.post("/import", response_model=ProjectOut)
def import_project(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectOut:
    filename = Path(file.filename or "").name
    data = file.file.read()
    if not data:
        raise HTTPException(status_code=400, detail="请上传文件")
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件不能超过 10MB")
    try:
        parsed = parse_upload(filename, data)
    except BomError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _enrich_lines(parsed.lines)
    project = Project(
        user_id=user.id,
        name=parsed.name,
        source_filename=filename,
        format=parsed.format,
        purchase_sets=parsed.purchase_sets,
        order_no=parsed.order_no,
    )
    db.add(project)
    db.flush()
    for line in parsed.lines:
        db.add(
            ProjectLine(
                project_id=project.id,
                line_no=line.line_no,
                designators=line.designators,
                quantity_per_board=line.quantity_per_board,
                quantity_required=line.quantity_required,
                lcsc_code=line.lcsc_code,
                mpn=line.mpn,
                brand=line.brand,
                footprint=line.footprint,
                params=line.params,
                product_name=line.product_name,
                category=line.category,
            )
        )
    db.flush()
    apply_match(db, user.id, project)
    db.commit()
    db.refresh(project)
    return project_out(db, project)

@router.put("/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: int,
    body: ProjectUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectOut:
    project = _own_project(db, user, project_id)
    if body.lines is not None:
        existing = {line.id: line for line in project.lines}
        ids = [row.id for row in body.lines if row.id is not None]
        if len(ids) != len(set(ids)) or not set(ids).issubset(existing):
            raise HTTPException(status_code=409, detail='BOM 明细重复或已变更，请刷新后重试')
        for number, row in enumerate(body.lines, 1):
            if row.id is None:
                if not any(value.strip() for value in (row.lcsc_code, row.mpn, row.product_name, row.params)):
                    raise HTTPException(status_code=400, detail=f'第 {number} 行缺少物料信息')
                line = ProjectLine(project_id=project.id)
                db.add(line)
            else:
                line = existing.pop(row.id)
            line.line_no = number
            for field, value in row.model_dump(exclude={'id'}).items():
                if field not in ('designators', 'quantity_per_board') and getattr(line, field) != value:
                    line.matched_item_id = None
                    line.match_status = ''
                    line.suggestions_json = ''
                setattr(line, field, value)
        for line in existing.values():
            db.delete(line)
        db.flush()
        db.expire(project, ['lines'])
    if body.name is not None:
        project.name = body.name.strip()
    if body.order_no is not None:
        project.order_no = body.order_no.strip()
    project.purchase_sets = body.purchase_sets
    apply_match(db, user.id, project, refresh_only=True)
    return project_out(db, project)


@router.get("/{project_id}/recommend")
async def recommend(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _own_project(db, user, project_id)
    db.commit()
    updates: queue.Queue = queue.Queue()
    run = AiRun()

    def emit(line: ProjectLine) -> None:
        updates.put(line_out(line).model_dump(mode="json"))

    def worker() -> None:
        try:
            recommend_pending(project_id, user.id, run, emit)
        finally:
            updates.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def events():
        try:
            while True:
                if await request.is_disconnected():
                    run.stop()
                    break
                try:
                    item = updates.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.2)
                    continue
                if item is None:
                    yield "event: done\ndata: {}\n\n"
                    break
                yield "event: line\ndata: " + json.dumps(item, ensure_ascii=False) + "\n\n"
        finally:
            run.stop()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{project_id}/match", response_model=ProjectOut)
def rematch(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ProjectOut:
    project = _own_project(db, user, project_id)
    apply_match(db, user.id, project)
    db.commit()
    return project_out(db, project)


@router.post("/{project_id}/add-all", response_model=BulkAddOut)
def add_all(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> BulkAddOut:
    project = _own_project(db, user, project_id)
    lines = db.scalars(select(ProjectLine).where(ProjectLine.project_id == project.id).order_by(ProjectLine.id)).all()
    added = 0
    incremented = 0
    for line in lines:
        item = _find_lib_item(db, user.id, line)
        amount = line.quantity_required or 0
        if item is None:
            code = (line.lcsc_code or "").strip().upper() or None
            item = Item(
                user_id=user.id,
                lcsc_code=code,
                mpn=line.mpn or "",
                name=line.product_name or "",
                brand=line.brand or "",
                footprint=line.footprint or "",
                category=line.category or "",
                params=line.params or "",
                specs="{}",
                quantity=0,
            )
            db.add(item)
            db.flush()
            added += 1
        else:
            incremented += 1
        if amount:
            change_quantity(db, user.id, item, amount, positive="stock_in", note="BOM 入库")
        line.matched_item_id = item.id
    for line in lines:
        item = db.get(Item, line.matched_item_id) if line.matched_item_id else None
        if item is not None:
            _link_line(db, line, item)
    db.commit()
    return BulkAddOut(added=added, incremented=incremented)


@router.post("/{project_id}/checkout", response_model=CheckoutOut)
def checkout(
    project_id: int,
    body: CheckoutReasonIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CheckoutOut:
    project = _own_project(db, user, project_id)
    lines = db.scalars(select(ProjectLine).where(ProjectLine.project_id == project.id)).all()
    totals: dict[int, int] = {}
    linked: list[ProjectLine] = []
    skipped = 0
    for line in lines:
        if not line.matched_item_id or line.match_status not in CONFIRMED_STATUSES:
            skipped += 1
            continue
        linked.append(line)
        totals[line.matched_item_id] = totals.get(line.matched_item_id, 0) + (line.quantity_required or 0)
    items = {
        item.id: item
        for item in db.scalars(select(Item).where(Item.user_id == user.id, Item.id.in_(totals))).all()
    } if totals else {}
    deducted = 0
    for line in linked:
        item = items.get(line.matched_item_id)
        if item is None:
            skipped += 1
            continue
        deducted += 1
    group = None
    for item_id, amount in totals.items():
        item = items.get(item_id)
        if item is None or not amount:
            continue
        if group is None:
            group = create_group(
                db, user.id, "checkout_batch", reason=body.reason, note="一键出库",
                project_id=project.id, project_name=project.name,
            )
        change_quantity(
            db, user.id, item, -amount, negative="checkout", project_id=project.id, project_name=project.name,
            note="一键出库", reason=body.reason, group_id=group.id,
        )
    if group is not None:
        finalize_group(db, group)
    for line in linked:
        item = items.get(line.matched_item_id)
        if item is not None:
            _patch_stock(line, item)
    db.commit()
    return CheckoutOut(deducted=deducted, skipped=skipped)


@router.post("/{project_id}/lines/{line_id}/checkout", response_model=LineOut)
def checkout_line(
    project_id: int,
    line_id: int,
    body: CheckoutReasonIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LineOut:
    project = _own_project(db, user, project_id)
    line = _own_line(db, project, line_id)
    if not line.matched_item_id:
        raise HTTPException(status_code=400, detail="这条明细还没有对应的库存物料")
    if line.match_status not in CONFIRMED_STATUSES:
        raise HTTPException(status_code=400, detail="替换建议尚未确认，请先点击“使用”后再出库")
    item = db.scalar(select(Item).where(Item.id == line.matched_item_id, Item.user_id == user.id))
    if item is None:
        raise HTTPException(status_code=400, detail="库存物料不存在")
    amount = line.quantity_required or 0
    if amount:
        group = create_group(
            db, user.id, "checkout_line", reason=body.reason, note="单行出库",
            project_id=project.id, project_name=project.name,
        )
        change_quantity(
            db, user.id, item, -amount, negative="checkout", project_id=project.id, project_name=project.name,
            note="单行出库", reason=body.reason, group_id=group.id,
        )
        finalize_group(db, group)
    _patch_stock(line, item)
    db.commit()
    return line_out(line)


@router.post("/{project_id}/lines/{line_id}/replace", response_model=LineOut)
def replace_line(
    project_id: int,
    line_id: int,
    body: ReplaceIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LineOut:
    project = _own_project(db, user, project_id)
    line = _own_line(db, project, line_id)
    item = None
    if body.item_id is not None:
        item = db.scalar(select(Item).where(Item.id == body.item_id, Item.user_id == user.id))
        if item is None:
            raise HTTPException(status_code=404, detail="库存物料不存在")
    else:
        code = (body.lcsc_code or "").strip().upper()
        if not code:
            raise HTTPException(status_code=400, detail="请选择库中物料或填写立创编号")
        item = db.scalar(select(Item).where(Item.user_id == user.id, Item.lcsc_code == code))
        if item is None:
            try:
                info = fetch_lcsc(code)
            except LcscError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            item = Item(
                user_id=user.id,
                lcsc_code=(info.get("lcsc_code") or code).strip().upper() or None,
                mpn=info.get("mpn") or "",
                name=info.get("name") or "",
                brand=info.get("brand") or "",
                footprint=info.get("footprint") or "",
                category=info.get("category") or "",
                params=info.get("params") or "",
                specs=dump_specs(info.get("specs") or {}),
                datasheet_url=info.get("datasheet_url") or "",
                unit_price=info.get("unit_price"),
                quantity=0,
            )
            db.add(item)
            db.flush()
    quantity_before = item.quantity
    _use_item_on_line(db, line, item)
    item.quantity = quantity_before
    db.commit()
    return line_out(line)

@router.post("/{project_id}/lines/{line_id}/accept", response_model=LineOut)
def accept_line(
    project_id: int,
    line_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LineOut:
    project = _own_project(db, user, project_id)
    line = _own_line(db, project, line_id)
    if line.match_status != "suggested" or not line.matched_item_id:
        raise HTTPException(status_code=400, detail="这条明细没有可使用的替换器件")
    item = db.scalar(select(Item).where(Item.id == line.matched_item_id, Item.user_id == user.id))
    if item is None:
        raise HTTPException(status_code=400, detail="替换器件不在物料库中")
    line.match_status = "insufficient" if (item.quantity or 0) < (line.quantity_required or 0) else "matched"
    line.matched_at = utcnow()
    db.commit()
    return line_out(line)


@router.post("/{project_id}/lines/{line_id}/stock-delta", response_model=LineOut)
def stock_delta(
    project_id: int,
    line_id: int,
    body: StockDeltaIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LineOut:
    project = _own_project(db, user, project_id)
    line = _own_line(db, project, line_id)
    if not line.matched_item_id:
        raise HTTPException(status_code=400, detail="这条明细还没有对应的库存物料")
    if line.match_status not in CONFIRMED_STATUSES:
        raise HTTPException(status_code=400, detail="替换建议尚未确认，请先点击“使用”后再调整库存")
    item = db.scalar(select(Item).where(Item.id == line.matched_item_id, Item.user_id == user.id))
    if item is None:
        raise HTTPException(status_code=400, detail="库存物料不存在")
    change_quantity(db, user.id, item, body.delta, positive="stock_in", negative="adjust", note="BOM 调整库存")
    _patch_stock(line, item)
    db.commit()
    return line_out(line)


@router.post("/{project_id}/lines/{line_id}/adopt", response_model=AdoptOut)
def adopt_line(
    project_id: int,
    line_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AdoptOut:
    project = _own_project(db, user, project_id)
    line = db.scalar(select(ProjectLine).where(ProjectLine.id == line_id, ProjectLine.project_id == project.id))
    if line is None:
        raise HTTPException(status_code=404, detail="明细不存在")
    if not (line.lcsc_code or "").strip():
        raise HTTPException(status_code=400, detail="该明细没有立创编号")
    warning = ""
    try:
        info = fetch_lcsc(line.lcsc_code, user_id=user.id)
    except LcscError:
        info = {
            "lcsc_code": line.lcsc_code,
            "mpn": line.mpn,
            "name": line.product_name,
            "brand": line.brand,
            "footprint": line.footprint,
            "category": line.category,
            "params": line.params,
            "specs": {},
            "datasheet_url": "",
            "image_url": "",
            "mall_price": "",
        }
        warning = "立创查询失败，已用 BOM 中的字段预填，请核对后手填"
    return AdoptOut(
        lcsc_code=(info.get("lcsc_code") or line.lcsc_code or "").strip().upper() or None,
        mpn=info.get("mpn") or "",
        name=info.get("name") or "",
        brand=info.get("brand") or "",
        footprint=info.get("footprint") or "",
        category=info.get("category") or "",
        params=info.get("params") or "",
        datasheet_url=info.get("datasheet_url") or "",
        specs=info.get("specs") or {},
        image_url=info.get("image_url") or "",
        quantity=0,
        unit_price=info.get("unit_price"),
        mall_stock=info.get("mall_stock"),
        mall_price=info.get("mall_price") or "",
        warning=warning,
    )
