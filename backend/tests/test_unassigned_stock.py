"""有库存但没有对应存放位置的旧数据：任何库存操作都不能丢掉这部分数量。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.bootstrap import prepare_connection
from app.database import make_engine
from app.models import Base, Box, Item, ItemLocation, StockEvent, User
from app.services import stock


@pytest.fixture
def db(tmp_path):
    engine = make_engine('sqlite:///' + (tmp_path / 'legacy.sqlite').as_posix())
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def make_item(db, *, quantity=10, boxed=0):
    user = User(email='owner@example.org', password_hash='unused')
    db.add(user)
    db.flush()
    item = Item(user_id=user.id, name='R1', quantity=quantity)
    box = Box(user_id=user.id, name='A', box_type='grid', rows=2, cols=2)
    db.add_all([item, box])
    db.flush()
    loc = None
    if boxed:
        loc = ItemLocation(
            item_id=item.id, user_id=user.id, location_type='box_cell', box_id=box.id, row=1, col=1, quantity=boxed
        )
        db.add(loc)
    db.commit()
    return user, item, box, loc


def places(db, item):
    db.flush()
    db.expire_all()
    result = {}
    for loc in stock.locations_of(db, item):
        result[loc.location_type] = result.get(loc.location_type, 0) + loc.quantity
    assert item.quantity == sum(result.values())
    return result


@pytest.mark.parametrize('boxed', [0, 3])
def test_checkout_and_undo_keep_unassigned_stock(db, boxed):
    user, item, _, _ = make_item(db, boxed=boxed)
    group = stock.create_group(db, user.id, 'checkout_batch')
    stock.change_quantity(db, user.id, item, -4, negative='checkout', group_id=group.id)
    stock.finalize_group(db, group)
    db.commit()
    assert item.quantity == 6
    stock.undo_stock(db, user.id, group.id)
    db.commit()
    assert item.quantity == 10
    assert places(db, item) == ({'unboxed': 7, 'box_cell': 3} if boxed else {'unboxed': 10})


def test_import_undo_counts_unassigned_stock(db):
    user, item, _, _ = make_item(db)
    group = stock.create_group(db, user.id, 'order_import')
    stock.record_event(db, user.id, item, 'stock_in', 4, group_id=group.id)
    stock.finalize_group(db, group)
    db.commit()
    stock.undo_stock(db, user.id, group.id, order=True)
    assert places(db, item) == {'unboxed': 6}


@pytest.mark.parametrize(('target', 'delta'), [(12, 2), (3, -7), (10, None)])
def test_edit_total_records_real_difference(db, target, delta):
    user, item, _, _ = make_item(db, boxed=3)
    stock.set_total_quantity(db, user.id, item, target)
    assert sum(places(db, item).values()) == target
    event = db.query(StockEvent).one_or_none()
    assert (event.quantity_delta if event else None) == delta


def test_edit_total_to_zero_without_location(db):
    user, item, _, _ = make_item(db)
    stock.set_total_quantity(db, user.id, item, 0)
    assert item.quantity == 0
    assert places(db, item) == {}


@pytest.mark.parametrize(('action', 'expected'), [
    ('checkout_cell', {'unboxed': 7, 'box_cell': 1}),
    ('unbox', {'unboxed': 10}),
    ('release', {'unboxed': 10}),
    ('add', {'unboxed': 7, 'box_cell': 5}),
    ('update', {'unboxed': 7, 'box_cell': 5}),
    ('transfer', {'unboxed': 8, 'box_cell': 2}),
])
def test_location_operations_keep_unassigned_stock(db, action, expected):
    user, item, box, loc = make_item(db, boxed=3)
    if action == 'checkout_cell':
        stock.checkout_location(db, user.id, item, loc, 2)
    elif action == 'unbox':
        stock.unbox_item(db, item)
    elif action == 'release':
        stock.release_box(db, box)
    elif action == 'add':
        stock.add_location(
            db, user.id, item, location_type='box_cell', box_id=box.id, row=1, col=2,
            reel_label='', slot_index=None, quantity=2,
        )
    elif action == 'update':
        stock.update_location_quantity(db, user.id, loc, 5)
    else:
        stock.transfer(
            db, user.id, from_location_id=loc.id, to_type='unboxed', to_box_id=None,
            to_row=None, to_col=None, to_slot_index=None, quantity=1,
        )
    assert places(db, item) == expected


def test_delete_empty_location_keeps_unassigned_stock(db):
    user, item, _, loc = make_item(db, boxed=3)
    loc.quantity = 0
    db.commit()
    stock.delete_location(db, user.id, loc)
    assert places(db, item) == {'unboxed': 10}


def test_consecutive_changes_before_commit_adopt_only_once(db):
    user, item, _, _ = make_item(db)
    stock.change_quantity(db, user.id, item, -4)
    stock.change_quantity(db, user.id, item, -1)
    assert places(db, item) == {'unboxed': 5}


def test_startup_backfills_once_and_leaves_other_items_alone(tmp_path, monkeypatch):
    monkeypatch.setattr('app.services.images.cache_remote_item_images', lambda *args: None)
    url = 'sqlite:///' + (tmp_path / 'legacy.sqlite').as_posix()
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        user, item, _, _ = make_item(db, boxed=3)
        damaged = Item(user_id=user.id, name='damaged', quantity=-4)
        empty = Item(user_id=user.id, name='empty', quantity=0)
        db.add_all([damaged, empty])
        db.flush()
        db.add(ItemLocation(item_id=damaged.id, user_id=user.id, location_type='unboxed', quantity=-4))
        db.commit()
        for _ in range(2):
            prepare_connection(engine, factory, url)
            db.rollback()
            assert places(db, item) == {'unboxed': 7, 'box_cell': 3}
            assert places(db, damaged) == {'unboxed': -4}
            assert places(db, empty) == {}
        assert db.query(StockEvent).count() == 0
    engine.dispose()
