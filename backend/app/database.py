from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import MetaData, create_engine, inspect, select
from sqlalchemy.schema import CreateTable
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATA_DIR, settings

DATA_DIR.mkdir(parents=True, exist_ok=True)

db_url = settings.database_url
connect_args = {}
if db_url.startswith("sqlite"):
    db_url = "sqlite:///" + (DATA_DIR / "amlak.db").as_posix()
    connect_args["check_same_thread"] = False

engine = create_engine(db_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def office_id(db: Session) -> int:
    return db.info["office_id"]


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def write_transaction(db: Session):
    with db.begin():
        # SQLite has no SELECT FOR UPDATE. Lock writers before reading rows to update.
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield


def _ensure_column(connection, table: str, name: str, ddl: str) -> None:
    columns = [row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")]
    if name not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db() -> None:
    from app import models  # noqa: F401
    from app.security import local_secret

    if not settings.superadmin_password:
        local_secret("superadmin-password")

    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(bind=connection)
        _migrate_office_features(connection)
        _migrate_listing_sources(connection)
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            _ensure_column(connection, "buyer_sessions", "bedrooms_or_more", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "buyer_sessions", "bedrooms_skipped", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "buyer_sessions", "area_min", "FLOAT")
            _ensure_column(connection, "buyer_sessions", "area_max", "FLOAT")
            _ensure_column(connection, "buyer_sessions", "area_skipped", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "buyer_sessions", "price_min", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "price_max", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "price_skipped", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "buyer_sessions", "age_min", "INTEGER")
            _ensure_column(connection, "buyer_sessions", "age_max", "INTEGER")
            _ensure_column(connection, "buyer_sessions", "age_skipped", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "listings", "building_year", "INTEGER")
            _ensure_column(connection, "listings", "category", "VARCHAR(20) NOT NULL DEFAULT ''")
            _ensure_column(connection, "listings", "deal_type", "VARCHAR(20) NOT NULL DEFAULT ''")
            _ensure_column(connection, "listings", "deposit", "BIGINT")
            _ensure_column(connection, "listings", "rent", "BIGINT")
            _ensure_column(connection, "listings", "deposit_min", "BIGINT")
            _ensure_column(connection, "listings", "deposit_max", "BIGINT")
            _ensure_column(connection, "listings", "rent_min", "BIGINT")
            _ensure_column(connection, "listings", "rent_max", "BIGINT")
            _ensure_column(connection, "listings", "rent_convertible", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "listings", "consultant_name", "VARCHAR(120) NOT NULL DEFAULT ''")
            _ensure_column(connection, "listings", "consultant_phone", "VARCHAR(11) NOT NULL DEFAULT ''")
            _ensure_column(connection, "divar_connection", "posts_url", "VARCHAR(500) NOT NULL DEFAULT ''")
            _ensure_column(connection, "divar_connection", "last_sync_at", "DATETIME")
            _ensure_column(connection, "divar_connection", "last_sync_complete", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "divar_connection", "last_sync_done", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(connection, "divar_connection", "last_sync_total", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(connection, "divar_connection", "last_sync_listed", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "divar_connection", "last_sync_report", "TEXT")
            _ensure_column(connection, "buyer_sessions", "category", "VARCHAR(20) NOT NULL DEFAULT ''")
            _ensure_column(connection, "buyer_sessions", "deal_type", "VARCHAR(20) NOT NULL DEFAULT ''")
            _ensure_column(connection, "buyer_sessions", "deposit_min", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "deposit_max", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "deposit_skipped", "BOOLEAN NOT NULL DEFAULT 0")
            _ensure_column(connection, "buyer_sessions", "rent_min", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "rent_max", "BIGINT")
            _ensure_column(connection, "buyer_sessions", "rent_skipped", "BOOLEAN NOT NULL DEFAULT 0")
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        _initialize_offices(connection)
        _migrate_buyer_sessions(connection)
    _migrate_agent_memberships(engine)
    _backfill_building_years()


def _migrate_office_features(connection) -> None:
    columns = {column["name"] for column in inspect(connection).get_columns("offices")}
    if "description_template_enabled" not in columns:
        connection.exec_driver_sql("ALTER TABLE offices ADD COLUMN description_template_enabled BOOLEAN NOT NULL DEFAULT FALSE")
        # Offices created before this permission already had access to the settings.
        connection.exec_driver_sql("UPDATE offices SET description_template_enabled = TRUE")


def _migrate_listing_sources(connection) -> None:
    columns = {column["name"] for column in inspect(connection).get_columns("listings")}
    for name, ddl in (
        ("source", "VARCHAR(20) NOT NULL DEFAULT 'divar'"),
        ("source_code", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("source_date", "DATE"),
    ):
        if name not in columns:
            connection.exec_driver_sql(f"ALTER TABLE listings ADD COLUMN {name} {ddl}")


def _migrate_buyer_sessions(connection) -> None:
    from app.models import BuyerSession

    inspector = inspect(connection)
    columns = {column["name"] for column in inspector.get_columns("buyer_sessions")}
    if "filter_menu" not in columns:
        connection.exec_driver_sql("ALTER TABLE buyer_sessions ADD COLUMN filter_menu JSON")
    if "office_id" in columns:
        return
    table = BuyerSession.__table__
    if connection.dialect.name == "sqlite":
        _replace_sqlite_table(connection, table, {"office_id": "1"})
        return
    quote = connection.dialect.identifier_preparer.quote
    connection.exec_driver_sql("ALTER TABLE buyer_sessions ADD COLUMN office_id INTEGER NOT NULL DEFAULT 1 REFERENCES offices(id)")
    for constraint in inspector.get_unique_constraints(table.name):
        if constraint["column_names"] == ["telegram_user_id"]:
            connection.exec_driver_sql(f"ALTER TABLE buyer_sessions DROP CONSTRAINT {quote(constraint['name'])}")
    for index in inspector.get_indexes(table.name):
        if index["unique"] and index["column_names"] == ["telegram_user_id"] and not index.get("duplicates_constraint"):
            connection.exec_driver_sql(f"DROP INDEX {quote(index['name'])}")
    connection.exec_driver_sql("ALTER TABLE buyer_sessions ADD CONSTRAINT uq_buyer_sessions_office_user UNIQUE (office_id, telegram_user_id)")
    connection.exec_driver_sql("ALTER TABLE buyer_sessions ALTER COLUMN office_id DROP DEFAULT")


def _replace_sqlite_table(connection, table, expressions=None) -> None:
    metadata = MetaData()
    for foreign_key in table.foreign_keys:
        foreign_key.column.table.to_metadata(metadata)
    replacement = table.to_metadata(metadata, name=f"{table.name}_membership_migration")
    connection.execute(CreateTable(replacement))
    expressions = expressions or {}
    columns = ", ".join(column.name for column in table.columns)
    values = ", ".join(expressions.get(column.name, column.name) for column in table.columns)
    connection.exec_driver_sql(f"INSERT INTO {replacement.name} ({columns}) SELECT {values} FROM {table.name}")
    # Keep the original table name in foreign keys from listings and other tables.
    connection.exec_driver_sql(f"DROP TABLE {table.name}")
    connection.exec_driver_sql(f"ALTER TABLE {replacement.name} RENAME TO {table.name}")
    for index in table.indexes:
        index.create(connection)


def _migrate_agent_memberships(bind) -> None:
    from app.models import Agent, AgentLoginChallenge

    with bind.connect() as connection:
        sqlite = connection.dialect.name == "sqlite"
        foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar() if sqlite else None
        connection.commit()
        # SQLite table replacement must run with FK enforcement temporarily off.
        # Restore the connection setting after the atomic migration.
        if sqlite:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        try:
            with connection.begin():
                if sqlite:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                inspector = inspect(connection)
                constraints = inspector.get_unique_constraints("agents")
                indexes = inspector.get_indexes("agents")
                global_constraints = [item for item in constraints if item["column_names"] == ["phone"]]
                global_indexes = [item for item in indexes if item["unique"] and item["column_names"] == ["phone"]]
                global_phone_unique = bool(global_constraints or global_indexes)
                if sqlite:
                    # SQLite's automatic indexes may not appear in reflected indexes.
                    quote = connection.dialect.identifier_preparer.quote
                    for index in connection.exec_driver_sql("PRAGMA index_list(agents)").all():
                        if index[2]:
                            columns = [row[2] for row in connection.exec_driver_sql(f"PRAGMA index_info({quote(index[1])})")]
                            global_phone_unique |= columns == ["phone"]
                if global_phone_unique:
                    if sqlite:
                        _replace_sqlite_table(connection, Agent.__table__)
                    else:
                        quote = connection.dialect.identifier_preparer.quote
                        for item in global_constraints:
                            connection.exec_driver_sql(f'ALTER TABLE agents DROP CONSTRAINT {quote(item["name"])}')
                        for item in global_indexes:
                            if not item.get("duplicates_constraint"):
                                connection.exec_driver_sql(f'DROP INDEX {quote(item["name"])}')
                        connection.exec_driver_sql(
                            "ALTER TABLE agents ADD CONSTRAINT uq_agents_office_phone UNIQUE (office_id, phone)"
                        )
                        if "ix_agents_phone" not in {item["name"] for item in inspect(connection).get_indexes("agents")}:
                            connection.exec_driver_sql("CREATE INDEX ix_agents_phone ON agents (phone)")
                columns = {column["name"] for column in inspect(connection).get_columns("agent_login_challenges")}
                if "agent_id" in columns:
                    if sqlite:
                        _replace_sqlite_table(connection, AgentLoginChallenge.__table__, {
                            "subject": "CAST(agent_id AS VARCHAR(32))",
                        })
                    else:
                        connection.exec_driver_sql("ALTER TABLE agent_login_challenges ADD COLUMN subject VARCHAR(32)")
                        connection.exec_driver_sql("UPDATE agent_login_challenges SET subject = CAST(agent_id AS VARCHAR(32))")
                        connection.exec_driver_sql("ALTER TABLE agent_login_challenges ALTER COLUMN subject SET NOT NULL")
                        connection.exec_driver_sql("ALTER TABLE agent_login_challenges DROP COLUMN agent_id")
                        connection.exec_driver_sql("ALTER TABLE agent_login_challenges ADD PRIMARY KEY (phone)")
                if sqlite and connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                    raise RuntimeError("Agent membership migration failed foreign key validation")
        finally:
            if sqlite:
                connection.exec_driver_sql(f"PRAGMA foreign_keys={int(foreign_keys)}")
                connection.commit()


def _initialize_offices(connection) -> None:
    from app.models import Agent, DivarColleague, Listing, Office

    offices = Office.__table__
    if connection.execute(select(offices.c.id).where(offices.c.id == 1)).scalar_one_or_none() is None:
        connection.execute(offices.insert().values(name="املاک سعادت‌آباد"))
    for model in (Agent, Listing, DivarColleague):
        table = model.__table__
        if "office_id" in {column["name"] for column in inspect(connection).get_columns(table.name)}:
            continue
        if connection.dialect.name == "sqlite" and model is not Agent:
            # SQLite embeds the old global uniqueness constraints in the table definition.
            old = f"{table.name}_before_offices"
            connection.exec_driver_sql(f"ALTER TABLE {table.name} RENAME TO {old}")
            for index in inspect(connection).get_indexes(old):
                connection.exec_driver_sql(f'DROP INDEX "{index["name"]}"')
            table.create(connection)
            columns = ", ".join(column.name for column in table.columns if column.name != "office_id")
            connection.exec_driver_sql(
                f"INSERT INTO {table.name} (office_id, {columns}) SELECT 1, {columns} FROM {old}"
            )
            connection.exec_driver_sql(f"DROP TABLE {old}")
        else:
            connection.exec_driver_sql(f"ALTER TABLE {table.name} ADD COLUMN office_id INTEGER NOT NULL DEFAULT 1")
            connection.exec_driver_sql(f"CREATE INDEX ix_{table.name}_office_id ON {table.name} (office_id)")
            if model is not Agent:
                constraint = next(item for item in table.constraints if item.name and item.name.startswith("uq_"))
                columns = ", ".join(constraint.columns.keys())
                connection.exec_driver_sql(f"ALTER TABLE {table.name} DROP CONSTRAINT {constraint.name}")
                connection.exec_driver_sql(f"ALTER TABLE {table.name} ADD CONSTRAINT {constraint.name} UNIQUE ({columns})")


def _backfill_building_years() -> None:
    from app.models import Listing
    from app.utils import build_year_from_text

    db = SessionLocal()
    try:
        rows = db.query(Listing).filter(Listing.building_year.is_(None)).all()
        changed = False
        for row in rows:
            year = build_year_from_text(row.structured_text or "")
            if year is None:
                continue
            row.building_year = year
            changed = True
        if changed:
            db.commit()
    finally:
        db.close()
