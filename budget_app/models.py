"""데이터 모델과 입력값 파서.

이 모듈은 파일 I/O나 화면 출력에 의존하지 않는다. 모든 파서는 원시 문자열을 받아
검증된 값을 돌려주거나 ValidationError(원인 + 힌트)를 던진다.
"""

# 필드 이름(date, type)이 타입 이름을 가리므로 어노테이션을 문자열로 지연 평가한다 (Python 3.10/3.11 호환).
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any, Mapping

from .errors import ValidationError

ID_PREFIX = "TX-"
_ID_PATTERN = re.compile(r"^TX-(\d+)$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
_CATEGORY_PATTERN = re.compile(r"^[\w-]{1,30}$")
MAX_MEMO_LENGTH = 200


class TransactionType(str, Enum):
    INCOME = "income"
    EXPENSE = "expense"


@dataclass(frozen=True)
class YearMonth:
    year: int
    month: int

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def first_day(self) -> date:
        return date(self.year, self.month, 1)

    @property
    def last_day(self) -> date:
        return date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])


@dataclass(frozen=True)
class Transaction:
    id: str
    type: TransactionType
    date: date
    amount: int
    category: str
    memo: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """생성과 dataclasses.replace 모두 여기를 거치므로, 파서를 건너뛴 호출도 잘못된 거래를 만들 수 없다."""
        if not isinstance(self.id, str) or not _ID_PATTERN.match(self.id):
            raise ValidationError(f"id 형식이 올바르지 않습니다: {self.id!r}", "예: TX-000012")
        if not isinstance(self.type, TransactionType):
            raise ValidationError(f"타입은 TransactionType이어야 합니다: {self.type!r}", "parse_type()으로 변환하세요.")
        if not isinstance(self.date, date):
            raise ValidationError(f"날짜는 date 값이어야 합니다: {self.date!r}", "parse_date()로 변환하세요.")
        if isinstance(self.amount, bool) or not isinstance(self.amount, int):
            raise ValidationError(f"금액은 정수여야 합니다: {self.amount!r}", "예: 15000 (소수점/문자 없이 입력)")
        _ensure_positive(self.amount)
        if not isinstance(self.category, str) or parse_category_name(self.category) != self.category:
            raise ValidationError(f"카테고리명이 정규화되지 않았습니다: {self.category!r}", "소문자로, 앞뒤 공백 없이 입력하세요.")
        if not isinstance(self.memo, str):
            raise ValidationError(f"메모는 문자열이어야 합니다: {self.memo!r}")
        parse_memo(self.memo)
        if not isinstance(self.tags, tuple) or not all(isinstance(tag, str) for tag in self.tags):
            raise ValidationError(f"태그는 문자열 튜플이어야 합니다: {self.tags!r}", "parse_tags()로 변환하세요.")

    @property
    def sort_key(self) -> tuple[date, int]:
        """최신순 정렬 기준: 날짜 → 같은 날짜면 나중에 등록된 id."""
        return (self.date, id_number(self.id))

    @property
    def signed_amount(self) -> int:
        return self.amount if self.type is TransactionType.INCOME else -self.amount

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type.value,
            "date": self.date.isoformat(),
            "amount": self.amount,
            "category": self.category,
            "memo": self.memo,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Transaction":
        tx_id = data.get("id")
        if not isinstance(tx_id, str) or not tx_id:
            raise ValidationError("id 필드가 없거나 올바르지 않습니다.")
        amount = data.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValidationError(f"amount가 정수가 아닙니다: {amount!r}")
        tags = data.get("tags") or []
        if not isinstance(tags, list):
            raise ValidationError(f"tags가 목록이 아닙니다: {tags!r}")
        return cls(
            id=tx_id,
            type=parse_type(str(data.get("type", ""))),
            date=parse_date(str(data.get("date", ""))),
            amount=_ensure_positive(amount),
            category=parse_category_name(str(data.get("category", ""))),
            memo=str(data.get("memo") or ""),
            tags=tuple(str(tag) for tag in tags),
        )


@dataclass(frozen=True)
class Budget:
    month: YearMonth
    amount: int

    def to_dict(self) -> dict[str, Any]:
        return {"month": str(self.month), "amount": self.amount}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Budget":
        amount = data.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValidationError(f"amount가 정수가 아닙니다: {amount!r}")
        return cls(month=parse_month(str(data.get("month", ""))), amount=_ensure_positive(amount))


@dataclass(frozen=True)
class TransactionFilter:
    """search/export에서 쓰는 조건. None인 조건은 검사하지 않는다."""

    date_from: date | None = None
    date_to: date | None = None
    category: str | None = None
    type: TransactionType | None = None
    keyword: str | None = None
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValidationError(
                f"시작일({self.date_from})이 종료일({self.date_to})보다 늦습니다.",
                "--from 값이 --to 값보다 같거나 이전 날짜여야 합니다.",
            )

    @classmethod
    def for_month(cls, month: YearMonth) -> "TransactionFilter":
        return cls(date_from=month.first_day, date_to=month.last_day)

    def matches(self, tx: Transaction) -> bool:
        if self.date_from and tx.date < self.date_from:
            return False
        if self.date_to and tx.date > self.date_to:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.type and tx.type is not self.type:
            return False
        if self.keyword and self.keyword.lower() not in tx.memo.lower():
            return False
        if self.tag and self.tag.lower() not in (t.lower() for t in tx.tags):
            return False
        return True


@dataclass(frozen=True)
class TransactionChanges:
    """update 명령에서 바꿀 필드만 채운 값. None이면 기존 값을 유지한다."""

    date: date | None = None
    type: TransactionType | None = None
    category: str | None = None
    amount: int | None = None
    memo: str | None = None
    tags: tuple[str, ...] | None = None

    def is_empty(self) -> bool:
        return all(value is None for value in vars(self).values())


# ---------------------------------------------------------------------------
# 파서: 원시 문자열 -> 검증된 값
# ---------------------------------------------------------------------------


def parse_date(raw: str) -> date:
    text = raw.strip()
    try:
        if not _DATE_PATTERN.match(text):
            raise ValueError
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(
            f"날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): {text!r}", "예: 2024-01-15"
        ) from None


def parse_month(raw: str) -> YearMonth:
    text = raw.strip()
    if _MONTH_PATTERN.match(text):
        year, month = int(text[:4]), int(text[5:])
        if 1 <= month <= 12 and year >= 1:
            return YearMonth(year, month)
    raise ValidationError(f"월 형식이 올바르지 않습니다 (YYYY-MM): {text!r}", "예: 2024-01")


def parse_type(raw: str) -> TransactionType:
    text = raw.strip().lower()
    try:
        return TransactionType(text)
    except ValueError:
        raise ValidationError(
            f"허용되지 않은 타입입니다: {raw.strip()!r}", "income 또는 expense 중 하나를 입력하세요."
        ) from None


def parse_amount(raw: str) -> int:
    text = raw.strip().replace(",", "")
    if text.endswith("원"):
        text = text[:-1]
    try:
        value = int(text)
    except ValueError:
        raise ValidationError(
            f"금액은 정수여야 합니다: {raw.strip()!r}", "예: 15000 (소수점/문자 없이 입력)"
        ) from None
    return _ensure_positive(value)


def parse_category_name(raw: str) -> str:
    text = raw.strip().lower()
    if not _CATEGORY_PATTERN.match(text):
        raise ValidationError(
            f"카테고리명이 올바르지 않습니다: {raw.strip()!r}",
            "1~30자의 한글/영문/숫자/밑줄(_)/하이픈(-)만 사용할 수 있습니다.",
        )
    return text


def parse_memo(raw: str) -> str:
    text = raw.strip()
    if len(text) > MAX_MEMO_LENGTH:
        raise ValidationError(
            f"메모가 너무 깁니다 ({len(text)}자).", f"{MAX_MEMO_LENGTH}자 이하로 입력하세요."
        )
    return text


def parse_tags(raw: str) -> tuple[str, ...]:
    """'a, b,,a' -> ('a', 'b'): 공백 제거, 빈 값 제거, 순서 유지 중복 제거."""
    seen: dict[str, None] = {}
    for part in raw.split(","):
        tag = part.strip()
        if tag:
            seen.setdefault(tag, None)
    return tuple(seen)


def parse_tx_id(raw: str) -> str:
    """'TX-000012', 'tx-12', '12' 모두 'TX-000012'로 정규화한다."""
    text = raw.strip().upper()
    if text.isdigit():
        return format_id(int(text))
    match = _ID_PATTERN.match(text)
    if not match:
        raise ValidationError(f"id 형식이 올바르지 않습니다: {raw.strip()!r}", "예: TX-000012 또는 12")
    return format_id(int(match.group(1)))


def format_id(number: int) -> str:
    return f"{ID_PREFIX}{number:06d}"


def id_number(tx_id: str) -> int:
    match = _ID_PATTERN.match(tx_id)
    return int(match.group(1)) if match else 0


def _ensure_positive(value: int) -> int:
    if value <= 0:
        raise ValidationError(f"금액은 0보다 커야 합니다: {value}", "양수 금액을 입력하세요. 예: 15000")
    return value
