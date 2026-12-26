import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Item, Project, ProjectLine, User
from app.routers.projects import get_project, rematch, update_project
from app.schemas import ProjectUpdate


@pytest.fixture
def data():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        user = User(email='bom@example.org', password_hash='unused')
        db.add(user)
        db.flush()
        project = Project(user_id=user.id, name='旧项目', format='bom')
        item = Item(user_id=user.id, lcsc_code='C1', quantity=6)
        db.add_all([project, item])
        db.flush()
        a = ProjectLine(project_id=project.id, line_no=1, lcsc_code='C1', quantity_per_board=2, match_status='not_found')
        b = ProjectLine(project_id=project.id, line_no=2, lcsc_code='C2', quantity_per_board=1,
                        match_status='suggested', matched_item_id=item.id, suggestions_json=json.dumps({
                            'source': 'ai', 'reason': '封装相同', 'candidates': [{'item_id': item.id, 'quantity': 9}]}))
        db.add_all([a, b])
        db.commit()
        yield db, user, project, item, a, b


def test_open_finds_new_stock_without_changing_suggestion(data):
    db, user, p, item, a, b = data
    db.add(Item(user_id=user.id, lcsc_code='C2', quantity=10))
    db.commit()
    first, second = get_project(p.id, user, db).lines
    assert (first.match_status, first.stock) == ('matched', 6)
    assert (second.match_status, second.reason, second.stock) == ('suggested', '封装相同', 6)
    assert rematch(p.id, user, db).lines[1].matched_item_id != item.id


def test_refresh_keeps_accepted_replacement(data):
    db, user, p, item, a, b = data
    b.match_status = 'matched'
    db.commit()
    assert rematch(p.id, user, db).lines[1].matched_item_id == item.id


def test_edit_project_and_lines(data):
    db, user, p, item, a, b = data
    body = ProjectUpdate(purchase_sets=4, name='新版', order_no='N1', lines=[
        dict(id=b.id, lcsc_code='C2', quantity_per_board=3, designators='R1'),
        dict(lcsc_code='C1', quantity_per_board=2)])
    update_project(p.id, body, user, db)
    db.expire_all()
    result = get_project(p.id, user, db)
    assert (result.name, result.order_no) == ('新版', 'N1')
    first, second = result.lines
    assert (first.id, first.designators, first.quantity_required, first.match_status) == (b.id, 'R1', 12, 'suggested')
    assert second.quantity_required == 8 and second.match_status == 'insufficient'
    assert db.get(ProjectLine, a.id) is None and item.quantity == 6
    body.lines[0].lcsc_code = 'C1'
    assert update_project(p.id, body, user, db).lines[0].match_status == 'insufficient'


def test_foreign_line_rejected(data):
    db, user, p, *_ = data
    with pytest.raises(HTTPException):
        update_project(p.id, ProjectUpdate(purchase_sets=1, lines=[dict(id=999, mpn='AB', quantity_per_board=1)]), user, db)
