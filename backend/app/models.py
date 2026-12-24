from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, false, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Office(Base):
    __tablename__ = "offices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description_template_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Existing databases require these two columns. They are unused by authentication.
    _legacy_username: Mapped[str] = mapped_column("username", String(120), unique=True, default=lambda: uuid4().hex)
    _legacy_password_hash: Mapped[str] = mapped_column("password_hash", Text, default="")
    admin_access: Mapped[list["OfficeAdminAccess"]] = relationship(
        cascade="all, delete-orphan", order_by="OfficeAdminAccess.phone",
    )

    @property
    def admin_phones(self) -> list[str]:
        return [access.phone for access in self.admin_access]


class OfficeAdminAccess(Base):
    __tablename__ = "office_admin_access"
    __table_args__ = (UniqueConstraint("office_id", "phone"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), nullable=False)
    phone: Mapped[str] = mapped_column(String(11), index=True, nullable=False)
    office: Mapped[Office] = relationship(viewonly=True)


class OfficeTelegramBot(Base):
    __tablename__ = "office_telegram_bots"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="stopped", nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class OfficeTelegramFilters(Base):
    __tablename__ = "office_telegram_filters"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    options: Mapped[dict] = mapped_column(JSON, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class TelegramAudienceMember(Base):
    __tablename__ = "telegram_audience"
    __table_args__ = (
        Index("ix_telegram_audience_bot_activity", "office_id", "bot_id", "last_seen_at", "telegram_user_id"),
    )

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    full_name: Mapped[str] = mapped_column(String(256), nullable=False)
    username: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TelegramAudienceMessage(Base):
    __tablename__ = "telegram_audience_messages"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    admin_access_id: Mapped[str] = mapped_column(String(32), nullable=False)
    bot_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    text_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TelegramBroadcast(Base):
    __tablename__ = "telegram_broadcasts"
    __table_args__ = (
        Index(
            "uq_telegram_broadcast_active_office", "office_id", unique=True,
            sqlite_where=text("status IN ('queued', 'running')"),
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_telegram_broadcast_ready", "status", "available_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), index=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    admin_access_id: Mapped[str] = mapped_column(String(32), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    text_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    sent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unknown: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TelegramBroadcastRecipient(Base):
    __tablename__ = "telegram_broadcast_recipients"
    __table_args__ = (Index("ix_telegram_broadcast_recipient_status", "broadcast_id", "status", "telegram_user_id"),)

    broadcast_id: Mapped[str] = mapped_column(ForeignKey("telegram_broadcasts.id", ondelete="CASCADE"), primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False)


class TelegramPhotoCache(Base):
    __tablename__ = "telegram_photo_cache"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    archive_file_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    file_id: Mapped[str] = mapped_column(String(256), nullable=False)


class SuperadminSession(Base):
    __tablename__ = "superadmin_sessions"

    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(120), nullable=False)
    credentials_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)


class SuperadminLoginState(Base):
    __tablename__ = "superadmin_login_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Keep defaults for the non-null columns in existing databases.
    _legacy_totp_secret_digest: Mapped[str] = mapped_column("totp_secret_digest", String(64), default="", nullable=False)
    _legacy_totp_step: Mapped[int] = mapped_column("last_totp_step", BigInteger, default=-1, nullable=False)
    failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    resets_at: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class SuperadminAuditEvent(Base):
    __tablename__ = "superadmin_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    office_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("office_id", "phone", name="uq_agents_office_phone"),)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), default=1, index=True, nullable=False)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(11), index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    listings: Mapped[list["Listing"]] = relationship(back_populates="agent")


class LoginChallengeFields:
    challenge_id: Mapped[str] = mapped_column(String(32), nullable=False)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempts_left: Mapped[int] = mapped_column(Integer, nullable=False)


class AgentLoginChallenge(LoginChallengeFields, Base):
    __tablename__ = "agent_login_challenges"

    phone: Mapped[str] = mapped_column(String(11), primary_key=True)
    # Preserve the digest binding of codes issued before phone-based challenges.
    subject: Mapped[str] = mapped_column(String(32), nullable=False)


class AdminLoginChallenge(LoginChallengeFields, Base):
    __tablename__ = "admin_login_challenges"

    phone: Mapped[str] = mapped_column(String(11), primary_key=True)


class OtpSendLimit(Base):
    __tablename__ = "agent_otp_limits"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    resets_at: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    next_allowed_at: Mapped[int] = mapped_column(BigInteger, nullable=False)


class Listing(Base):
    __tablename__ = "listings"
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), default=1, index=True, nullable=False)
    __table_args__ = (UniqueConstraint("office_id", "divar_token", name="uq_listings_divar_token"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="divar", server_default="divar", nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    source_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Legacy columns contain the source URL and a namespaced external identity for non-Divar listings.
    divar_url: Mapped[str] = mapped_column(String(500), nullable=False)
    divar_token: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    area: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    bedrooms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    building_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    deal_type: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    deposit: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deposit_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deposit_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent_convertible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    raw_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structured_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    unique_code: Mapped[str] = mapped_column(String(8), unique=True, index=True, nullable=False)
    image_file_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    image_urls: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    consultant_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    consultant_phone: Mapped[str] = mapped_column(String(11), default="", nullable=False)
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    agent: Mapped[Agent] = relationship(back_populates="listings")


class BuyerSession(Base):
    __tablename__ = "buyer_sessions"
    __table_args__ = (UniqueConstraint("office_id", "telegram_user_id", name="uq_buyer_sessions_office_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), nullable=False)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    step: Mapped[str] = mapped_column(String(20), default="idle", nullable=False)
    filter_menu: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    area: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    bedrooms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bedrooms_or_more: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bedrooms_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    area_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    area_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    area_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    price_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    price_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    price_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    age_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    age_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    age_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    category: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    deal_type: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    deposit_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deposit_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deposit_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rent_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rent_skipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class DescriptionTemplate(Base):
    __tablename__ = "description_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    llm_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)


class DivarConnection(Base):
    __tablename__ = "divar_connection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    posts_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    business_token: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(11), default="", nullable=False)
    cookies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    front_token: Mapped[str] = mapped_column(Text, default="", nullable=False)
    pending_phone: Mapped[str] = mapped_column(String(11), default="", nullable=False)
    pending_device_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    pending_pre_auth: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    pending_cookies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    pending_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_sync_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_sync_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_sync_listed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_sync_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class KashanoConnection(Base):
    __tablename__ = "kashano_connections"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id", ondelete="CASCADE"), primary_key=True)
    url: Mapped[str] = mapped_column(String(500), default="https://www.kashano.ir/", nullable=False)
    username: Mapped[str] = mapped_column(String(11), default="", nullable=False)
    encrypted_password: Mapped[str] = mapped_column(Text, default="", nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    consultant_id: Mapped[int | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    sync_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    lease_until: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    phase: Mapped[str] = mapped_column(String(24), default="idle", nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class DivarColleague(Base):
    __tablename__ = "divar_colleagues"
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), default=1, index=True, nullable=False)
    __table_args__ = (UniqueConstraint("office_id", "business_token", "relation_token", name="uq_divar_colleague"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_token: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    relation_token: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(11), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
