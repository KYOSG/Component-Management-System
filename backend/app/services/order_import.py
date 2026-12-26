from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Item, StockEvent, StockEventGroup
from app.schemas import OrderLineIn
from app.services.bom import BomError, read_matrices
from app.services.stock import change_quantity, create_group, finalize_group

_ORDER_NO = re.compile(r"SO\d+", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_EMPTY_CODE = {"", "-", "—", "无", "NONE", "NULL"}
_WITHHOLD = {"是", "不发", "不发货", "y", "yes", "true"}
_SKIP_TOTALS = {"合计", "总计", "小计"}


class OrderError(Exception):
    pass


@dataclass
class OrderLine:
    line_no: int
    lcsc_code: str = ""
    mpn: str = ""
    name: str = ""
    brand: str = ""
    footprint: str = ""
    category: str = ""
    params: str = ""
    specs: dict[str, str] = field(default_factory=dict)
    ordered_qty: int = 0
    ship_qty: int = 0
    unit_price: float | None = None
    skip: bool = False
    skip_reason: str = ""


@dataclass
class ParsedOrder:
    order_no: str
    ordered_at: str
    lines: list[OrderLine]


@dataclass
class PreviewLine:
    line_no: int
    lcsc_code: str
    mpn: str
    name: str
    brand: str
    footprint: str
    category: str
    ordered_qty: int
    ship_qty: int
    unit_price: float | None
    skip: bool
    skip_reason: str
    action: str
    current_quantity: int


@dataclass
class OrderPreview:
    order_no: str
    ordered_at: str
    lines: list[PreviewLine]
    create_count: int
    stock_count: int
    skip_count: int
    ship_total: int


@dataclass
class ApplyResult:
    created: int
    stocked: int
    skipped: int
    ship_total: int


def order_note(order_no: str) -> str:
    text = (order_no or "").strip()
    if text:
        return f"订单入库 {text}"
    return "订单入库"


def parse_order(filename: str, data: bytes) -> ParsedOrder:
    try:
        matrices = read_matrices(filename, data)
    except BomError as exc:
        raise OrderError(str(exc)) from exc
    saw_header = False
    best: ParsedOrder | None = None
    for matrix in matrices:
        parsed = _parse_matrix(matrix, filename)
        if parsed is None:
            continue
        saw_header = True
        if best is None or len(parsed.lines) > len(best.lines):
            best = parsed
    if not saw_header or best is None:
        raise OrderError("无法识别订单文件，请上传立创商城订单详情")
    if not best.lines:
        raise OrderError("没有可入库的发货明细")
    return best


def build_preview(parsed: ParsedOrder, quantities: dict[str, int]) -> OrderPreview:
    running: dict[str, int] = {}
    lines: list[PreviewLine] = []
    create_count = 0
    stock_count = 0
    skip_count = 0
    ship_total = 0
    for line in parsed.lines:
        code = line.lcsc_code
        if line.skip or line.ship_qty <= 0:
            action = "skip"
            current = quantities.get(code, 0) if code else 0
            skip_count += 1
        elif code and (code in quantities or code in running):
            action = "stock"
            current = quantities.get(code, 0) + running.get(code, 0)
            stock_count += 1
            ship_total += line.ship_qty
        else:
            action = "create"
            current = 0
            create_count += 1
            ship_total += line.ship_qty
        if action != "skip" and code:
            running[code] = running.get(code, 0) + line.ship_qty
        lines.append(
            PreviewLine(
                line_no=line.line_no,
                lcsc_code=code,
                mpn=line.mpn,
                name=line.name,
                brand=line.brand,
                footprint=line.footprint,
                category=line.category,
                ordered_qty=line.ordered_qty,
                ship_qty=line.ship_qty,
                unit_price=line.unit_price,
                skip=action == "skip",
                skip_reason=line.skip_reason if action == "skip" else "",
                action=action,
                current_quantity=current,
            )
        )
    return OrderPreview(
        order_no=parsed.order_no,
        ordered_at=parsed.ordered_at,
        lines=lines,
        create_count=create_count,
        stock_count=stock_count,
        skip_count=skip_count,
        ship_total=ship_total,
    )


def apply_order(
    db: Session,
    user_id: int,
    order_no: str,
    lines: list[OrderLineIn],
) -> ApplyResult:
    created = 0
    stocked = 0
    skipped = 0
    ship_total = 0
    note = order_note(order_no)
    group = create_group(db, user_id, "order_import", note=note, order_no=(order_no or "").strip()[:128])
    for line in lines:
        if line.skip or line.ship_qty <= 0:
            skipped += 1
            continue
        code = _code(line.lcsc_code)
        name = _clip(line.name, 255)
        mpn = _clip(line.mpn, 255)
        brand = _clip(line.brand, 255)
        footprint = _clip(line.footprint, 255)
        if not any((code, mpn, name)):
            skipped += 1
            continue
        item = None
        if code:
            item = db.scalar(select(Item).where(Item.user_id == user_id, Item.lcsc_code == code))
        if item is None:
            item = Item(
                user_id=user_id,
                lcsc_code=code or None,
                mpn=mpn,
                name=name,
                brand=brand,
                footprint=footprint,
                unit_price=line.unit_price,
                quantity=0,
            )
            db.add(item)
            db.flush()
            created += 1
            item_is_new = True
        else:
            stocked += 1
            item_is_new = False
        change_quantity(
            db, user_id, item, line.ship_qty,
            positive="stock_in",
            note="新建物料" if item_is_new else "补充库存",
            group_id=group.id,
        )
        ship_total += line.ship_qty
    if created == 0 and stocked == 0:
        db.delete(group)
        db.flush()
        raise OrderError("没有可入库的发货明细")
    group.note = f"{note}（新建 {created} 个，补充 {stocked} 个，跳过 {skipped} 行，共入库 {ship_total} 个）"
    finalize_group(db, group)
    return ApplyResult(created=created, stocked=stocked, skipped=skipped, ship_total=ship_total)


def already_imported(db: Session, user_id: int, order_no: str) -> bool:
    text = (order_no or "").strip()[:128]
    if text:
        group = db.scalar(
            select(StockEventGroup.id).where(
                StockEventGroup.user_id == user_id,
                StockEventGroup.kind == "order_import",
                StockEventGroup.order_no == text,
            ).limit(1)
        )
        if group is not None:
            return True
    # 兼容旧数据：组表建立前的导入只在事件备注里留了订单号。
    found = db.scalar(
        select(StockEvent.id).where(
            StockEvent.user_id == user_id, StockEvent.group_id.is_(None), StockEvent.note == order_note(order_no)
        ).limit(1)
    )
    return found is not None


def _parse_matrix(matrix: list[list[str]], filename: str) -> ParsedOrder | None:
    header_index = _find_header(matrix)
    if header_index is None:
        return None
    columns = _headers(matrix[header_index])
    lines: list[OrderLine] = []
    for row in matrix[header_index + 1 :]:
        if not any(cell.strip() for cell in row):
            continue
        code = _code(_pick(row, columns, "商品编号"))
        mpn = _clip(_pick(row, columns, "厂家型号"), 255)
        name = _clip(_pick(row, columns, "商品名称"), 255)
        brand = _clip(_pick(row, columns, "品牌"), 255)
        footprint = _clip(_pick(row, columns, "封装"), 255)
        ordered = _count(_pick(row, columns, "订购数量（修改后）", "订购数量(修改后)", "订购数量"))
        ship = _count(_pick(row, columns, "发货数量"))
        price = _money(_pick(row, columns, "商品单价"))
        if code in _SKIP_TOTALS or (not code and name in _SKIP_TOTALS):
            continue
        if not any((code, mpn, name)):
            continue
        if _pick(row, columns, "是否不发此货").lower() in _WITHHOLD:
            skip, reason = True, "不发此货"
        elif ship <= 0:
            skip, reason = True, "发货数量为 0"
        else:
            skip = False
            reason = ""
        serial = _count(_pick(row, columns, "序号"))
        lines.append(
            OrderLine(
                line_no=serial or len(lines) + 1,
                lcsc_code=code,
                mpn=mpn,
                name=name,
                brand=brand,
                footprint=footprint,
                ordered_qty=ordered,
                ship_qty=ship,
                unit_price=price,
                skip=skip,
                skip_reason=reason,
            )
        )
    order_no = _labeled(matrix, header_index, "订单编号") or _order_from_name(filename)
    ordered_at = _labeled(matrix, header_index, "下单日期")
    return ParsedOrder(order_no=order_no, ordered_at=ordered_at, lines=lines)


def _find_header(matrix: list[list[str]]) -> int | None:
    required = {"商品编号", "发货数量"}
    for index, row in enumerate(matrix[:80]):
        if required <= set(_headers(row)):
            return index
    return None

def _headers(row: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for index, cell in enumerate(row):
        key = _key(cell)
        if key and key not in found:
            found[key] = index
    return found


def _pick(row: list[str], columns: dict[str, int], *names: str) -> str:
    for name in names:
        position = columns.get(_key(name))
        if position is not None and position < len(row):
            return row[position].strip()
    return ""


def _labeled(matrix: list[list[str]], header_index: int, label: str) -> str:
    for row in matrix[:header_index]:
        for index, cell in enumerate(row):
            text = cell.strip()
            for mark in ("：", ":"):
                prefix = f"{label}{mark}"
                if text.startswith(prefix) and text[len(prefix):].strip():
                    return text[len(prefix):].strip()
            if text in {label, f"{label}：", f"{label}:"}:
                return row[index + 1].strip() if index + 1 < len(row) else ""
    return ""


def _order_from_name(filename: str) -> str:
    found = _ORDER_NO.search(filename or "")
    return found.group(0).upper() if found else ""


def _key(value: str) -> str:
    return re.sub(r"\s+", "", value or "").lower()


def _code(value: str) -> str:
    text = (value or "").strip().upper()
    return "" if text in _EMPTY_CODE else text[:64]


def _clip(value: str, limit: int) -> str:
    return (value or "").strip()[:limit]


def _count(value: str) -> int:
    found = _NUMBER.search((value or "").replace(",", "").replace("，", ""))
    return int(round(float(found.group(0)))) if found else 0


def _money(value: str) -> float | None:
    found = _NUMBER.search((value or "").replace(",", "").replace("，", ""))
    return round(float(found.group(0)), 6) if found else None
