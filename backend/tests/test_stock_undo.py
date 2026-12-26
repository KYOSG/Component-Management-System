from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, make_engine
from app.deps import get_current_user
from app.models import Base, Item, StockEvent, StockEventGroup, User
from app.routers import consumption, items
from app.services.order_import import already_imported
from app.services.stock import change_quantity, create_group, finalize_group, locations_of


@pytest.fixture
def api(tmp_path):
    engine = make_engine('sqlite:///' + (tmp_path / 'undo.sqlite').as_posix())
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(items.router)
    app.include_router(consumption.router)

    def session():
        with Session(engine, autoflush=False, expire_on_commit=False) as current:
            yield current

    app.dependency_overrides[get_db] = session
    with Session(engine, autoflush=False, expire_on_commit=False) as db, TestClient(app) as client:
        owner = User(email='owner@example.org', password_hash='unused')
        other = User(email='other@example.org', password_hash='unused')
        db.add_all([owner, other])
        db.commit()
        app.dependency_overrides[get_current_user] = lambda: owner
        yield client, db, owner, other
    engine.dispose()


def import_order(client):
    result = client.post('/api/items/order-commit', json={'order_no': 'X', 'lines': [
        {'lcsc_code': 'C1', 'ship_qty': 4}, {'lcsc_code': 'C2', 'ship_qty': 3},
        {'lcsc_code': 'C2', 'ship_qty': 2}, {'lcsc_code': 'C1', 'ship_qty': 7, 'skip': True},
    ]})
    assert result.status_code == 200
    row = client.get('/api/items/order-logs').json()['records'][0]
    return f"/api/items/order-logs/{row['group_id']}/undo"


def quantities(db):
    db.expire_all()
    rows = db.scalars(select(Item).order_by(Item.id)).all()
    assert all(item.quantity == sum(loc.quantity for loc in locations_of(db, item)) for item in rows)
    return [item.quantity for item in rows]


def test_import_retains_items_and_releases_order_number(api):
    client, db, owner, other = api
    url = import_order(client)
    assert quantities(db) == [4, 5]
    client.app.dependency_overrides[get_current_user] = lambda: other
    assert client.post(url).status_code == 404
    client.app.dependency_overrides[get_current_user] = lambda: owner
    assert client.post(url).status_code == 200
    assert client.post(url).status_code == 409
    assert quantities(db) == [0, 0]
    assert not already_imported(db, owner.id, 'X')
    row = client.get('/api/items/order-logs').json()['records'][0]
    assert row['undone'] and row['quantity_total'] == 9


def test_shortage_on_repeated_item_rejects_whole_import(api):
    client, db, owner, _ = api
    url = import_order(client)
    item = db.scalar(select(Item).where(Item.lcsc_code == 'C2'))
    change_quantity(db, owner.id, item, -1)
    db.commit()
    assert client.post(url).status_code == 409
    assert quantities(db) == [4, 4]
    assert already_imported(db, owner.id, 'X')
    change_quantity(db, owner.id, item, 1)
    db.commit()
    assert client.post(url).status_code == 200


@pytest.mark.parametrize('kind', ['checkout_batch', 'checkout_line', 'checkout_cell', None])
def test_checkout_undo_uses_actual_events_once(api, kind):
    client, db, owner, other = api
    import_order(client)
    group = create_group(db, owner.id, kind, project_name='test') if kind else None
    for item in db.scalars(select(Item).order_by(Item.id)):
        change_quantity(db, owner.id, item, -2, negative='checkout', group_id=group.id if group else None)
        if kind != 'checkout_batch':
            break
    if group:
        finalize_group(db, group)
    db.commit()
    row = client.get('/api/consumption?q=C1').json()['records'][0]
    event_url = f"/api/consumption/single/{row['items'][0]['id']}/undo"
    url = f'/api/consumption/group/{group.id}/undo' if group else event_url
    if group:
        assert client.post(event_url).status_code == 404
    client.app.dependency_overrides[get_current_user] = lambda: other
    assert client.post(url).status_code == 404
    client.app.dependency_overrides[get_current_user] = lambda: owner
    assert client.post(url).status_code == 200
    assert client.post(url).status_code == 409
    assert quantities(db) == [4, 5]
    assert row['quantity'] == (4 if kind == 'checkout_batch' else 2)
    assert client.get('/api/consumption').json()['records'][0]['undone']


def test_concurrent_undo_with_legacy_summary(api):
    client, db, _, _ = api
    url = import_order(client)
    group = db.scalar(select(StockEventGroup))
    group.item_count, group.quantity_total = 2, 7
    db.commit()
    assert client.get('/api/items/order-logs').json()['records'][0]['quantity_total'] == 9
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(client.post, [url, url]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert quantities(db) == [0, 0]


def test_deleted_item_rejects_entire_batch(api):
    client, db, owner, _ = api
    url = import_order(client)
    db.delete(db.scalar(select(Item).where(Item.lcsc_code == 'C2')))
    db.commit()
    assert client.post(url).status_code == 409
    assert quantities(db) == [4]
    assert db.scalar(select(StockEvent.event_type)) == 'stock_in'
