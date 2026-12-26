from __future__ import annotations

from sqlalchemy import select

from app.database import ensure_sqlite_directory
from app.models import Base, User, new_session_token
from app.security import hash_password
ADMIN_ACCOUNT = "admin"
ADMIN_PASSWORD = "admin"


def _seed_admin(session_factory) -> None:
    """库里没有任何管理员时，创建 admin/admin，并要求首次登录后改密码。"""
    db = session_factory()
    try:
        if db.scalar(select(User.id).where(User.is_admin.is_(True)).limit(1)) is not None:
            return
        existing = db.scalar(select(User).where(User.email == ADMIN_ACCOUNT))
        if existing is not None:
            existing.is_admin = True
            db.commit()
            return
        user = User(
            email=ADMIN_ACCOUNT,
            password_hash=hash_password(ADMIN_PASSWORD),
            is_admin=True,
            must_change_password=True,
            session_token=new_session_token(),
        )
        db.add(user)
        db.flush()
        db.commit()
    finally:
        db.close()


def ensure_item_sync_columns(bind) -> None:
    """旧库没有立创更新状态列时补上。SQLite 的 create_all 不会改已有的表。"""
    if getattr(bind.dialect, "name", "") != "sqlite":
        return
    with bind.begin() as connection:
        rows = connection.exec_driver_sql("PRAGMA table_info(items)").fetchall()
        names = {row[1] for row in rows}
        if not names:
            return
        if "lcsc_sync_status" not in names:
            connection.exec_driver_sql(
                "ALTER TABLE items ADD COLUMN lcsc_sync_status VARCHAR(16) NOT NULL DEFAULT 'idle'"
            )
        if "lcsc_sync_error" not in names:
            connection.exec_driver_sql("ALTER TABLE items ADD COLUMN lcsc_sync_error TEXT NOT NULL DEFAULT ''")
        if "lcsc_sync_at" not in names:
            connection.exec_driver_sql("ALTER TABLE items ADD COLUMN lcsc_sync_at DATETIME")


def ensure_stock_event_columns(bind) -> None:
    """旧库的 stock_events 没有记录组和出库原因列时补上。"""
    if getattr(bind.dialect, "name", "") != "sqlite":
        return
    with bind.begin() as connection:
        rows = connection.exec_driver_sql("PRAGMA table_info(stock_events)").fetchall()
        names = {row[1] for row in rows}
        if not names:
            return
        if "group_id" not in names:
            connection.exec_driver_sql(
                "ALTER TABLE stock_events ADD COLUMN group_id INTEGER REFERENCES stock_event_groups(id) ON DELETE SET NULL"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_stock_events_group_id ON stock_events (group_id)"
            )
        if "reason" not in names:
            connection.exec_driver_sql("ALTER TABLE stock_events ADD COLUMN reason VARCHAR(255) NOT NULL DEFAULT ''")


def ensure_unassigned_locations(session_factory) -> None:
    """旧库中只有总库存、没有存放位置的数量，补记为未分配。"""
    from app.services.stock import adopt_all_unassigned

    db = session_factory()
    try:
        adopt_all_unassigned(db)
        db.commit()
    finally:
        db.close()


def prepare_connection(bind, session_factory, url: str) -> None:
    ensure_sqlite_directory(url)
    Base.metadata.create_all(bind)
    ensure_item_sync_columns(bind)
    ensure_stock_event_columns(bind)
    ensure_unassigned_locations(session_factory)
    _seed_admin(session_factory)
    from app.services.images import cache_remote_item_images
    from app.services.system_config import ensure_settings

    ensure_settings(session_factory, url)
    cache_remote_item_images(session_factory, url)


def prepare_database() -> None:
    import app.database as database

    prepare_connection(database.engine, database.SessionLocal, database.current_url)
