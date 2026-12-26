from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import StockEvent, StockEventGroup, User
from app.schemas import ConsumptionHistoryPage, ConsumptionHistoryRecord, StockEventItem
from app.services.stock import StockError, undo_stock

router = APIRouter(prefix="/api/consumption", tags=["consumption"])

CST = timezone(timedelta(hours=8))


def _contains(column, text: str):
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.like(f"%{escaped}%", escape="\\")


def _event_item(event: StockEvent) -> StockEventItem:
    return StockEventItem(
        id=event.id,
        item_id=event.item_id,
        item_name=event.item_name or "",
        item_mpn=event.item_mpn or "",
        item_lcsc_code=event.item_lcsc_code or "",
        quantity=-(event.quantity_delta or 0),
        note=event.note or "",
    )


@router.post("/{kind}/{record_id}/undo")
def undo_consumption(
    kind: Literal["group", "single"], record_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    try:
        undo_stock(db, user.id, record_id, single=kind == "single")
        db.commit()
    except StockError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return {"undone": True}


@router.get("", response_model=ConsumptionHistoryPage)
def list_consumption(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    start_date: date | None = None,
    end_date: date | None = None,
    q: str = "",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionHistoryPage:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")

    filters = [
        StockEvent.user_id == user.id,
        StockEvent.event_type.in_(["checkout", "checkout_void"]),
        StockEvent.quantity_delta < 0,
    ]
    # 搜索用于筛选记录；明细及撤销确认数量必须覆盖整组。
    detail_filters = filters.copy()
    if start_date:
        start_at = datetime.combine(start_date, time.min, tzinfo=CST).astimezone(timezone.utc)
        filters.append(StockEvent.created_at >= start_at)
    if end_date:
        end_at = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=CST).astimezone(timezone.utc)
        filters.append(StockEvent.created_at < end_at)
    keyword = q.strip()
    if keyword:
        filters.append(
            or_(
                _contains(StockEvent.item_name, keyword),
                _contains(StockEvent.item_mpn, keyword),
                _contains(StockEvent.item_lcsc_code, keyword),
                _contains(StockEvent.project_name, keyword),
                _contains(StockEvent.reason, keyword),
            )
        )

    # 以组为单位聚合：同一组折叠成一条记录；没有组的旧事件各自成一条。
    record_key = func.coalesce(StockEvent.group_id, -StockEvent.id)
    key_rows = list(
        db.execute(
            select(record_key.label("rk"), func.max(StockEvent.created_at).label("latest"))
            .where(*filters)
            .group_by(record_key)
            .order_by(func.max(StockEvent.created_at).desc(), func.max(StockEvent.id).desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    total = db.scalar(
        select(func.count(func.distinct(record_key))).select_from(StockEvent).where(*filters)
    ) or 0

    group_ids = [int(row.rk) for row in key_rows if row.rk is not None and row.rk > 0]
    groups = {
        group.id: group
        for group in db.scalars(select(StockEventGroup).where(
            StockEventGroup.id.in_(group_ids), StockEventGroup.user_id == user.id
        )).all()
    } if group_ids else {}

    events = list(
        db.scalars(
            select(StockEvent)
            .where(*detail_filters, record_key.in_([row.rk for row in key_rows]))
            .order_by(StockEvent.id)
        ).all()
    ) if key_rows else []
    by_key: dict[int, list[StockEvent]] = {}
    for event in events:
        key = event.group_id if event.group_id is not None else -event.id
        by_key.setdefault(key, []).append(event)

    records: list[ConsumptionHistoryRecord] = []
    for row in key_rows:
        key = int(row.rk)
        bucket = by_key.get(key, [])
        quantity = sum(-(event.quantity_delta or 0) for event in bucket)
        created_at = max((event.created_at for event in bucket), default=row.latest)
        group = groups.get(key) if key > 0 else None
        if group is not None:
            records.append(
                ConsumptionHistoryRecord(
                    undone=any(event.event_type == "checkout_void" for event in bucket),
                    kind="group",
                    group_id=group.id,
                    group_kind=group.kind,
                    reason=group.reason or "",
                    quantity=quantity,
                    item_count=len(bucket),
                    project_id=group.project_id,
                    project_name=group.project_name or "",
                    note=group.note or "",
                    created_at=created_at,
                    items=[_event_item(event) for event in bucket],
                )
            )
        else:
            event = bucket[0]
            records.append(
                ConsumptionHistoryRecord(
                    undone=event.event_type == "checkout_void",
                    kind="single",
                    group_id=None,
                    group_kind="",
                    reason=event.reason or "",
                    quantity=quantity,
                    item_count=1,
                    project_id=event.project_id,
                    project_name=event.project_name or "",
                    note=event.note or "",
                    created_at=created_at,
                    items=[_event_item(event)],
                )
            )
    return ConsumptionHistoryPage(total=total, page=page, page_size=page_size, records=records)
