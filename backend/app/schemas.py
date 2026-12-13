from datetime import datetime
from typing import Annotated, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


PhoneInput = Annotated[str, Field(min_length=1, max_length=32)]


class OfficeAdminPhones(BaseModel):
    admin_phones: list[PhoneInput] = Field(max_length=50)


class OfficeCreate(OfficeAdminPhones):
    name: str = Field(min_length=1, max_length=120)
    admin_phones: list[PhoneInput] = Field(min_length=1, max_length=50)
    description_template_enabled: bool = False
    telegram_bot_token: SecretStr = Field(min_length=1, max_length=160)


class OfficeUpdate(OfficeAdminPhones):
    name: str = Field(min_length=1, max_length=120)
    description_template_enabled: bool | None = None


class OfficeChoice(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class OfficeOut(OfficeChoice):
    admin_phones: list[str]
    description_template_enabled: bool


class OfficeTelegramUpdate(BaseModel):
    token: SecretStr | None = Field(default=None, max_length=160)
    enabled: bool


class OfficeTelegramSettings(BaseModel):
    enabled: bool = False
    name: str | None = None
    username: str | None = None
    status: str = "unconfigured"
    last_error: str | None = None


class SuperAdminLogin(BaseModel):
    password: str = Field(min_length=1, max_length=512)


class SuperadminSessionOut(BaseModel):
    username: str


class OtpRequest(BaseModel):
    phone: PhoneInput


class OtpOut(BaseModel):
    challenge_id: str
    expires_in: int
    resend_after: int


class OtpLogin(OtpRequest):
    challenge_id: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")
    code: str = Field(max_length=16)


class TokenOut(BaseModel):
    token: str
    role: str
    name: str


class SessionOut(TokenOut):
    office_name: str | None
    description_template_enabled: bool = False


class OfficeSelection(BaseModel):
    selection_token: str
    offices: list[OfficeChoice]


class OfficeSelectionRequest(BaseModel):
    selection_token: str = Field(min_length=1, max_length=2048)
    office_id: int = Field(gt=0)


class AgentCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    phone: str


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    phone: str | None = None
    is_active: bool | None = None


class AgentOut(BaseModel):
    id: int
    name: str
    phone: str
    is_active: bool
    listings_count: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DescriptionTemplateSettings(BaseModel):
    llm_enabled: bool
    system_prompt: str


class DescriptionTemplateUpdate(BaseModel):
    llm_enabled: bool | None = None
    system_prompt: str | None = None


MAX_TELEGRAM_FILTER_OPTIONS = 50
AreaValue = Annotated[int, Field(strict=True, gt=0, le=1_000_000)]
TomanValue = Annotated[int, Field(strict=True, gt=0, le=1_000_000_000_000_000)]


class TelegramAreaRange(BaseModel):
    minimum: AreaValue
    maximum: AreaValue

    @model_validator(mode="after")
    def check_range(self):
        if self.minimum >= self.maximum:
            raise ValueError("حداقل متراژ باید از حداکثر کمتر باشد.")
        return self


class TelegramFilterOptions(BaseModel):
    buy_area: list[TelegramAreaRange] = Field(min_length=1, max_length=MAX_TELEGRAM_FILTER_OPTIONS)
    rent_area: list[TelegramAreaRange] = Field(min_length=1, max_length=MAX_TELEGRAM_FILTER_OPTIONS)
    buy_prices: list[TomanValue] = Field(min_length=1, max_length=MAX_TELEGRAM_FILTER_OPTIONS)
    deposits: list[TomanValue] = Field(min_length=1, max_length=MAX_TELEGRAM_FILTER_OPTIONS)
    rents: list[TomanValue] = Field(min_length=1, max_length=MAX_TELEGRAM_FILTER_OPTIONS)

    @field_validator("buy_area", "rent_area")
    @classmethod
    def order_area_ranges(cls, ranges: list[TelegramAreaRange]) -> list[TelegramAreaRange]:
        ordered = sorted(ranges, key=lambda span: (span.minimum, span.maximum))
        if len({(span.minimum, span.maximum) for span in ordered}) != len(ordered):
            raise ValueError("بازهٔ متراژ تکراری است.")
        return ordered

    @field_validator("buy_prices", "deposits", "rents")
    @classmethod
    def order_money_limits(cls, amounts: list[int]) -> list[int]:
        if len(set(amounts)) != len(amounts):
            raise ValueError("سقف مبلغ تکراری است.")
        return sorted(amounts)


class TelegramFilterSettings(BaseModel):
    options: TelegramFilterOptions
    revision: int = Field(strict=True, ge=0, le=2_147_483_647)


TelegramIdentifier = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,15}$")]


class TelegramAudienceUser(BaseModel):
    telegram_user_id: str
    full_name: str | None
    username: str | None
    last_seen: str | None
    verified_for_bot: bool


class TelegramAudiencePage(BaseModel):
    total: int
    reachable_total: int
    page: int
    page_size: int
    bot_id: str | None
    bot_username: str | None
    bot_enabled: bool
    users: list[TelegramAudienceUser]


class TelegramAudienceMessageIn(BaseModel):
    request_id: UUID4
    bot_id: TelegramIdentifier
    text: str = Field(max_length=4096)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("متن پیام را وارد کنید.")
        if len(text.encode("utf-16-le")) // 2 > 4096:
            raise ValueError("متن پیام طولانی است.")
        return text


class TelegramAudienceMessageOut(BaseModel):
    status: Literal["sending", "sent", "failed", "unknown"]
    detail: str | None = None


class TelegramBroadcastIn(TelegramAudienceMessageIn):
    recipient_count: int = Field(strict=True, gt=0)


class TelegramBroadcastOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: Literal["queued", "running", "completed", "stopped"]
    total: int
    sent: int
    failed: int
    unknown: int
    detail: str | None


class ListingCreate(BaseModel):
    divar_url: str = Field(min_length=8, max_length=500)


class ListingOut(BaseModel):
    id: int
    title: str
    divar_url: str
    divar_token: str
    area: float | None
    price: int | None
    bedrooms: int | None
    category: str
    deal_type: str
    deposit: int | None = None
    rent: int | None = None
    deposit_min: int | None = None
    deposit_max: int | None = None
    rent_min: int | None = None
    rent_max: int | None = None
    rent_convertible: bool = False
    structured_text: str
    unique_code: str
    llm_used: bool
    searchable: bool
    image_count: int
    archived: bool
    created_at_jalali: str
    warnings: list[str] = []


class DivarLinkIn(BaseModel):
    url: str = Field(min_length=8, max_length=500)


class DivarColleagueOut(BaseModel):
    id: int
    name: str
    phone: str


class DivarSyncChangeOut(BaseModel):
    label: str
    old: str = ""
    new: str = ""


class DivarSyncAdOut(BaseModel):
    title: str = ""
    consultant: str = ""


class DivarSyncPhoneOut(BaseModel):
    name: str = ""
    old_phone: str = ""
    new_phone: str = ""


class DivarSyncRenameOut(BaseModel):
    old_name: str = ""
    new_name: str = ""


class DivarSyncConsultantOut(BaseModel):
    title: str = ""
    old_name: str = ""
    new_name: str = ""


class DivarSyncSpecOut(BaseModel):
    title: str = ""
    consultant: str = ""
    changes: list[DivarSyncChangeOut] = []


class DivarSyncErrorOut(BaseModel):
    title: str = ""
    reason: str = ""


class DivarSyncReportOut(BaseModel):
    colleagues_added: list[str] = []
    colleagues_removed: list[str] = []
    colleague_phones: list[DivarSyncPhoneOut] = []
    colleague_renames: list[DivarSyncRenameOut] = []
    ads_added: list[DivarSyncAdOut] = []
    ads_removed: list[DivarSyncAdOut] = []
    unchanged: int = 0
    consultant_changes: list[DivarSyncConsultantOut] = []
    spec_changes: list[DivarSyncSpecOut] = []
    errors: list[DivarSyncErrorOut] = []
    deletions_applied: bool = False
    list_ready: bool = False


class DivarColleaguesOut(BaseModel):
    url: str
    posts_url: str = ""
    items: list[DivarColleagueOut]
    last_sync_at: str = ""
    last_sync_note: str = ""
    last_sync_report: DivarSyncReportOut | None = None


class DivarSyncOut(BaseModel):
    running: bool
    needs_login: bool = False
    colleagues_ready: bool = False
    total: int = 0
    completed: int = 0
    sent: int = 0
    skipped: int = 0
    removed: int = 0
    errors: list[str] = []
    message: str = ""
    phase: str = "idle"
    current_index: int = 0
    current_title: str = ""
    current_author: str = ""
    paused: bool = False


class DivarRefreshOut(BaseModel):
    needs_login: bool = False
    added: int = 0
    removed: int = 0
    updated: int = 0
    url: str = ""
    items: list[DivarColleagueOut] = []


class DivarPhoneIn(BaseModel):
    phone: str


class DivarCodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=12)


class HealthOut(BaseModel):
    ok: bool
    bot_configured: bool
    archive_configured: bool
