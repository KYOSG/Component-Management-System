from __future__ import annotations

import json
import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator



class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _specs_dict(value) -> dict[str, str]:
    if value is None or value == "":
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    if not isinstance(value, dict):
        return {}
    output: dict[str, str] = {}
    for key, item in value.items():
        text = str(item or "").strip()
        if text:
            output[str(key)] = text
    return output


class AuthIn(BaseModel):
    email: str
    password: str


class UserOut(ORMModel):
    id: int
    email: str
    is_admin: bool
    must_change_password: bool = False
    created_at: datetime


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str


class AuthOptionsOut(BaseModel):
    allow_register: bool


class UserWrite(BaseModel):
    email: str
    password: str = ""
    is_admin: bool = False


class BoxIn(BaseModel):
    name: str
    box_type: str = "grid"
    rows: int = 0
    cols: int = 0
    slot_count: int = 0
    remark: str = ""

    @field_validator("box_type")
    @classmethod
    def box_type_name(cls, value: str) -> str:
        text = (value or "grid").strip()
        if text not in {"grid", "reel"}:
            raise ValueError("物料盒类型只能是 grid 或 reel")
        return text


class BoxOut(ORMModel):
    id: int
    name: str
    box_type: str = "grid"
    rows: int
    cols: int
    slot_count: int = 0
    remark: str
    created_at: datetime


class ItemIn(BaseModel):
    lcsc_code: str | None = None
    mpn: str = ""
    name: str = ""
    brand: str = ""
    footprint: str = ""
    category: str = ""
    params: str = ""
    specs: dict[str, str] = Field(default_factory=dict)
    quantity: int = 0
    min_stock: int = 0
    unit_price: float | None = None
    datasheet_url: str = ""
    image_url: str = ""
    remark: str = ""

    @field_validator("min_stock")
    @classmethod
    def min_stock_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("低库存阈值不能小于 0")
        return value

    @field_validator("quantity")
    @classmethod
    def quantity_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("库存不能为负数")
        return value

    @field_validator("unit_price")
    @classmethod
    def price_non_negative(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value < 0:
            raise ValueError("单价不能为负数")
        return value

    @field_validator("specs", mode="before")
    @classmethod
    def specs_as_dict(cls, value):
        return _specs_dict(value)


class LocationOut(BaseModel):
    id: int
    item_id: int
    location_type: str
    box_id: int | None = None
    box_name: str | None = None
    row: int | None = None
    col: int | None = None
    reel_label: str = ""
    slot_index: int | None = None
    quantity: int


class LocationIn(BaseModel):
    location_type: str
    box_id: int | None = None
    row: int | None = None
    col: int | None = None
    reel_label: str = ""
    slot_index: int | None = None
    quantity: int = 0

    @field_validator("quantity")
    @classmethod
    def quantity_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("数量不能为负数")
        return value


class LocationUpdate(BaseModel):
    quantity: int

    @field_validator("quantity")
    @classmethod
    def quantity_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("数量不能为负数")
        return value


class TransferIn(BaseModel):
    from_location_id: int
    to_type: str
    to_box_id: int | None = None
    to_row: int | None = None
    to_col: int | None = None
    to_reel_label: str = ""
    to_slot_index: int | None = None
    quantity: int

    @field_validator("quantity")
    @classmethod
    def quantity_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("流转数量需要大于 0")
        return value


def _checkout_reason(value: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError("请填写出库原因")
    if len(text) > 255:
        raise ValueError("出库原因过长")
    return text


class CheckoutReasonIn(BaseModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def reason_text(cls, value: str) -> str:
        return _checkout_reason(value)


class ItemCheckoutIn(BaseModel):
    location_id: int
    quantity: int
    reason: str

    @field_validator("quantity")
    @classmethod
    def quantity_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("出库数量需要大于 0")
        return value

    @field_validator("reason")
    @classmethod
    def reason_text(cls, value: str) -> str:
        return _checkout_reason(value)


class ItemOut(BaseModel):
    id: int
    lcsc_code: str | None = None
    mpn: str
    name: str
    brand: str
    footprint: str
    category: str
    params: str
    specs: dict[str, str] = Field(default_factory=dict)
    quantity: int
    min_stock: int = 0
    low_stock: bool = False
    unit_price: float | None = None
    total_value: float | None = None
    locations: list[LocationOut] = Field(default_factory=list)
    datasheet_url: str
    image_url: str
    remark: str
    lcsc_sync_status: str = "idle"
    lcsc_sync_error: str = ""
    created_at: datetime
    updated_at: datetime


class SearchHint(BaseModel):
    kind: str
    label: str


class ItemPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ItemOut]
    hints: list[SearchHint] = Field(default_factory=list)
    low_stock_count: int = 0


class CellOut(BaseModel):
    row: int
    col: int
    item: ItemOut | None = None
    location_id: int | None = None
    location_quantity: int = 0
    cell_value: float | None = None
    dimmed: bool = False


class ReelSlotOut(BaseModel):
    slot_index: int
    location_id: int | None = None
    reel_label: str = ""
    quantity: int = 0
    cell_value: float | None = None
    dimmed: bool = False
    item: ItemOut | None = None


class PlacedItemOut(ItemOut):
    location_id: int
    location_quantity: int
    cell_value: float | None = None
    reel_label: str = ""


class BoxMapOut(BaseModel):
    id: int
    name: str
    box_type: str = "grid"
    rows: int
    cols: int
    slot_count: int = 0
    remark: str
    cells: list[CellOut]
    reel_slots: list[ReelSlotOut] = Field(default_factory=list)
    invalid_items: list[ItemOut]


class MapStats(BaseModel):
    item_count: int
    box_count: int
    quantity_total: int
    total_value: float = 0
    low_stock_count: int = 0


class MapOut(BaseModel):
    stats: MapStats
    categories: list[str]
    boxes: list[BoxMapOut]
    unboxed: list[PlacedItemOut]
    highlights: dict[str, list[str]]


class StatPoint(BaseModel):
    date: str
    value: float


class StatSeries(BaseModel):
    start: str
    end: str
    points: list[StatPoint]


class StockEventItem(BaseModel):
    id: int
    item_id: int | None = None
    item_name: str = ""
    item_mpn: str = ""
    item_lcsc_code: str = ""
    quantity: int
    note: str = ""


class ConsumptionRecord(BaseModel):
    # kind=group 表示折叠的记录组，kind=single 表示没有组的旧事件。
    kind: str = "single"
    group_id: int | None = None
    group_kind: str = ""
    reason: str = ""
    quantity: int
    item_count: int = 1
    project_id: int | None = None
    project_name: str = ""
    note: str = ""
    created_at: datetime
    items: list[StockEventItem] = Field(default_factory=list)


class ConsumptionPage(BaseModel):
    total: int
    page: int
    page_size: int
    records: list[ConsumptionRecord]


class OrderLogRecord(BaseModel):
    group_id: int
    order_no: str = ""
    reason: str = ""
    note: str = ""
    item_count: int = 0
    quantity_total: int = 0
    created_at: datetime
    items: list[StockEventItem] = Field(default_factory=list)


class OrderLogPage(BaseModel):
    total: int
    page: int
    page_size: int
    records: list[OrderLogRecord]


class ProjectBrief(BaseModel):
    id: int
    name: str
    source_filename: str
    format: str
    purchase_sets: int
    order_no: str
    imported_at: datetime
    line_count: int


class ReplacementOut(BaseModel):
    lcsc_code: str
    mpn: str
    product_name: str
    category: str
    footprint: str


class LineOut(BaseModel):
    replacement: ReplacementOut | None = None
    id: int
    line_no: int
    designators: str
    quantity_per_board: int
    quantity_required: int
    lcsc_code: str
    mpn: str
    brand: str
    footprint: str
    params: str
    product_name: str
    category: str
    match_status: str
    matched_item_id: int | None = None
    reason: str = ""
    risks: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    stock: int | None = None
    matched_at: datetime | None = None


class ProjectLineEdit(BaseModel):
    id: int | None = None
    designators: str = ''
    quantity_per_board: int = Field(ge=0, le=2147483647)
    lcsc_code: str = Field('', max_length=64)
    mpn: str = Field('', max_length=255)
    brand: str = Field('', max_length=255)
    footprint: str = Field('', max_length=255)
    params: str = ''
    product_name: str = Field('', max_length=255)
    category: str = Field('', max_length=255)


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, max_length=255, pattern=r'\S')
    order_no: str | None = Field(None, max_length=128)
    lines: list[ProjectLineEdit] | None = Field(None, min_length=1)
    purchase_sets: int = Field(le=2147483647)

    @field_validator("purchase_sets")
    @classmethod
    def purchase_sets_at_least_one(cls, value: int) -> int:
        if value < 1:
            raise ValueError("采购套数至少为 1")
        return value


class ProjectOut(ProjectBrief):
    ai_enabled: bool
    lines: list[LineOut]


class SystemSettingsIn(BaseModel):
    database_location: str = ""
    database_name: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""
    deepseek_model: str = ""
    allow_register: bool | None = None


class SystemSettingsOut(BaseModel):
    database_location: str
    database_name: str
    deepseek_api_key: str
    deepseek_api_key_set: bool = False
    deepseek_base_url: str
    deepseek_model: str
    allow_register: bool = False
    database_switched: bool = False


class AiTestIn(BaseModel):
    prompt: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""
    deepseek_model: str = ""


class AiTestOut(BaseModel):
    output: str


class StockDeltaIn(BaseModel):
    delta: int


class ReplaceIn(BaseModel):
    item_id: int | None = None
    lcsc_code: str = ""


class LcscCreateIn(BaseModel):
    lcsc_code: str


class BulkAddOut(BaseModel):
    added: int
    incremented: int


class CheckoutOut(BaseModel):
    deducted: int
    skipped: int


class AdoptOut(BaseModel):
    lcsc_code: str | None = None
    mpn: str = ""
    name: str = ""
    brand: str = ""
    footprint: str = ""
    category: str = ""
    params: str = ""
    specs: dict[str, str] = Field(default_factory=dict)
    datasheet_url: str = ""
    image_url: str = ""
    quantity: int = 0
    unit_price: float | None = None
    remark: str = ""
    mall_stock: int | None = None
    mall_price: str = ""
    warning: str = ""


class OrderLineIn(BaseModel):
    lcsc_code: str = Field(default="", max_length=64)
    mpn: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=255)
    brand: str = Field(default="", max_length=255)
    footprint: str = Field(default="", max_length=255)
    ship_qty: int = Field(default=0, ge=0, le=10_000_000)
    unit_price: float | None = Field(default=None, ge=0, le=1_000_000)
    skip: bool = False

    @field_validator('lcsc_code', 'mpn', 'name', 'brand', 'footprint')
    @classmethod
    def strip_order_text(cls, value: str) -> str:
        return value.strip()

    @field_validator('unit_price')
    @classmethod
    def unit_price_range(cls, value):
        return None if value is None else round(value, 6)


def _codes(values: list[str]) -> list[str]:
    return list(dict.fromkeys(code.strip().upper()[:64] for code in values if code.strip()))


class OrderCommitIn(BaseModel):
    order_no: str = ''
    lines: list[OrderLineIn] = Field(default_factory=list, max_length=2000)
    refresh_codes: list[str] = Field(default_factory=list, max_length=2000)

    @field_validator('order_no')
    @classmethod
    def order_no_text(cls, value: str) -> str:
        return value.strip()[:128]

    refresh_codes_text = field_validator('refresh_codes')(_codes)


class OrderLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_no: int
    lcsc_code: str
    mpn: str
    name: str
    brand: str
    footprint: str
    category: str
    ordered_qty: int
    ship_qty: int
    unit_price: float | None = None
    skip: bool
    skip_reason: str = ''
    action: str
    current_quantity: int = 0


class OrderPreviewOut(BaseModel):
    order_no: str
    ordered_at: str
    lines: list[OrderLineOut]
    create_count: int
    stock_count: int
    skip_count: int
    ship_total: int
    already_imported: bool = False


class OrderCommitOut(BaseModel):
    created: int
    stocked: int
    skipped: int
    ship_total: int
    refresh_queued: int = 0


class LcscRefreshIn(BaseModel):
    item_ids: list[int] = Field(default_factory=list, max_length=20000)
    lcsc_codes: list[str] = Field(default_factory=list, max_length=2000)
    all: bool = False

    codes_text = field_validator('lcsc_codes')(_codes)

    @model_validator(mode='after')
    def one_target(self):
        if sum(map(bool, (self.item_ids, self.lcsc_codes, self.all))) != 1:
            raise ValueError('请指定要更新的物料')
        return self


class LcscRefreshOut(BaseModel):
    queued: int
    skipped_busy: int = 0
    skipped_no_code: int = 0
    pending_codes: list[str] = Field(default_factory=list)
    queued_codes: list[str] = Field(default_factory=list)


class LcscRefreshStatusOut(BaseModel):
    queued: int = 0
    running: int = 0
    failed: int = 0


class OrderHistoryRecord(OrderLogRecord):
    undone: bool


class OrderHistoryPage(OrderLogPage):
    records: list[OrderHistoryRecord]


class ConsumptionHistoryRecord(ConsumptionRecord):
    undone: bool


class ConsumptionHistoryPage(ConsumptionPage):
    records: list[ConsumptionHistoryRecord]
