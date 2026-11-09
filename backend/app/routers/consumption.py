from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import StockEvent, User
from app.schemas import ConsumptionPage, ConsumptionRecord

router = APIRouter(prefix="/api/consumption", tags=["consumption"])

CST = timezone(timedelta(hours=8))


def _contains(column, text: str):
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.like(f"%{escaped}%", escape="\\")


@router.get("", response_model=ConsumptionPage)
def list_consumption(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    start_date: date | None = None,
    end_date: date | None = None,
    q: str = "",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionPage:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")

    filters = [
        StockEvent.user_id == user.id,
        StockEvent.event_type == "checkout",
        StockEvent.quantity_delta < 0,
    ]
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
            )
        )

    total = db.scalar(select(func.count()).select_from(StockEvent).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(StockEvent)
            .where(*filters)
            .order_by(StockEvent.created_at.desc(), StockEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    records = [
        ConsumptionRecord(
            id=row.id,
            item_id=row.item_id,
            item_name=row.item_name or "",
            item_mpn=row.item_mpn or "",
            item_lcsc_code=row.item_lcsc_code or "",
            quantity=-(row.quantity_delta or 0),
            project_id=row.project_id,
            project_name=row.project_name or "",
            note=row.note or "",
            created_at=row.created_at,
        )
        for row in rows
    ]
    return ConsumptionPage(total=total, page=page, page_size=page_size, records=records)
