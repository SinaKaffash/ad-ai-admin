"""Validated editorial content and exact money conversion."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContentData(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160)
    answer: str = Field(default="", max_length=2000)
    questions: list[str] = Field(default_factory=list, max_length=20)
    username: str = Field(default="", max_length=64, pattern=r"^@?[A-Za-z0-9_]*$")
    public_url: str = Field(default="", max_length=200)
    subject: str = Field(default="", max_length=160)
    audience: str = Field(default="", max_length=500)
    subscribers: int | None = Field(default=None, ge=0)
    observed_at: datetime | None = None

    @model_validator(mode="after")
    def validate_content(self):
        if any(not q.strip() or len(q) > 300 for q in self.questions):
            raise ValueError("عبارت‌های جستجو باید بین ۱ تا ۳۰۰ نویسه باشند.")
        if self.public_url and not re.fullmatch(r"https://t\.me/[A-Za-z0-9_]+", self.public_url):
            raise ValueError("پیوند عمومی باید به شکل https://t.me/channel باشد.")
        if self.subscribers is not None and self.observed_at is None:
            raise ValueError("تاریخ مشاهده تعداد اعضا الزامی است.")
        if self.observed_at is not None and self.observed_at.tzinfo is None:
            raise ValueError("تاریخ باید دارای منطقه زمانی باشد.")
        return self


class ContentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["PROFILE", "FAQ", "POLICY"]
    channel_id: UUID | None = None
    data: ContentData
    internal_notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def scope(self):
        if self.kind == "PROFILE" and self.channel_id is None:
            raise ValueError("پروفایل به کانال نیاز دارد.")
        if self.kind != "PROFILE" and not self.data.answer:
            raise ValueError("پاسخ تأییدشده را وارد کنید.")
        return self


class ContentEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    data: ContentData
    internal_notes: str = Field(default="", max_length=2000)


class PublishCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    preview_digest: str = Field(min_length=64, max_length=64)


def toman_to_rial(value: str) -> int:
    normalized = value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    if not re.fullmatch(r"[0-9]{1,18}", normalized):
        raise ValueError("مبلغ تومان باید عدد صحیح و بدون جداکننده باشد.")
    amount = int(normalized) * 10
    if amount > 2**63 - 1:
        raise ValueError("مبلغ بیش از حد مجاز است.")
    return amount


def normalize_query(value: str) -> str:
    return " ".join(
        re.sub(r"[^\w\s]", " ", value.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " "))
        .lower()
        .split()
    )
