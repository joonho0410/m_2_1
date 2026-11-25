"""서비스 계층: 비즈니스 규칙(카테고리 검증, 요약 계산, 가져오기/내보내기)을 담당한다.

입력은 이미 파싱된 모델 값을 받고, 출력도 모델/결과 객체로 돌려준다.
화면 출력(print)과 argparse는 CLI 계층의 책임이다.
"""

import csv
import dataclasses
import heapq
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterator

from .errors import ConflictError, NotFoundError, StorageError, ValidationError
from .models import (
    Budget,
    Transaction,
    TransactionChanges,
    TransactionFilter,
    TransactionType,
    YearMonth,
    format_id,
    parse_amount,
    parse_category_name,
    parse_date,
    parse_memo,
    parse_tags,
    parse_type,
)
from .storage import (
    BUDGETS_FILE,
    CATEGORIES_FILE,
    TRANSACTIONS_FILE,
    BudgetStore,
    CategoryStore,
    TransactionRepository,
    atomic_write,
)

DEFAULT_CATEGORIES: tuple[str, ...] = ("food", "transport", "rent", "shopping", "salary", "etc")
CSV_COLUMNS: tuple[str, ...] = ("date", "type", "category", "amount", "memo", "tags")
CSV_REQUIRED: frozenset[str] = frozenset({"date", "type", "category", "amount"})


@dataclass(frozen=True)
class MonthlySummary:
    month: YearMonth
    count: int
    income: int
    expense: int
    top_expenses: list[tuple[str, int]]
    budget: int | None

    @property
    def balance(self) -> int:
        return self.income - self.expense

    @property
    def budget_usage(self) -> float | None:
        return None if self.budget is None else self.expense / self.budget * 100

    @property
    def over_budget(self) -> int:
        """예산 초과 금액. 초과하지 않았거나 예산이 없으면 0."""
        return 0 if self.budget is None else max(0, self.expense - self.budget)


@dataclass
class ImportResult:
    imported: int = 0
    skipped: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class InitReport:
    created_files: list[str]
    seeded_categories: tuple[str, ...]


class LedgerService:
    def __init__(
        self, transactions: TransactionRepository, categories: CategoryStore, budgets: BudgetStore
    ) -> None:
        self._transactions = transactions
        self._categories = categories
        self._budgets = budgets

    @classmethod
    def open(cls, data_dir: Path) -> tuple["LedgerService", InitReport]:
        """데이터 폴더/파일을 준비한다. 카테고리 파일이 비어 있으면 기본 카테고리를 만든다(안 A)."""
        if data_dir.exists() and not data_dir.is_dir():
            raise StorageError(
                f"데이터 경로가 폴더가 아닙니다: {data_dir}", "--data-dir로 폴더 경로를 지정하세요."
            )
        data_dir.mkdir(parents=True, exist_ok=True)
        service = cls(
            TransactionRepository(data_dir / TRANSACTIONS_FILE),
            CategoryStore(data_dir / CATEGORIES_FILE),
            BudgetStore(data_dir / BUDGETS_FILE),
        )
        stores = {
            TRANSACTIONS_FILE: service._transactions,
            CATEGORIES_FILE: service._categories,
            BUDGETS_FILE: service._budgets,
        }
        created = [name for name, store in stores.items() if store.ensure_exists()]
        seeded: tuple[str, ...] = ()
        if service._categories.is_empty():
            service._categories.add_many(DEFAULT_CATEGORIES)
            seeded = DEFAULT_CATEGORIES
        return service, InitReport(created, seeded)

    # ------------------------------------------------------------------ 거래

    def add_transaction(
        self,
        tx_date: date,
        tx_type: TransactionType,
        category: str,
        amount: int,
        memo: str = "",
        tags: tuple[str, ...] = (),
    ) -> Transaction:
        category = self.require_category(category)
        tx = Transaction(
            id=self._transactions.new_id(),
            type=tx_type,
            date=tx_date,
            amount=amount,
            category=category,
            memo=memo,
            tags=tags,
        )
        self._transactions.add(tx)
        return tx

    def get_transaction(self, tx_id: str) -> Transaction:
        tx = self._transactions.get(tx_id)
        if tx is None:
            raise NotFoundError(
                f"id={tx_id} 거래를 찾을 수 없습니다 (없는 데이터).",
                "list 또는 search 명령으로 존재하는 id를 확인하세요.",
            )
        return tx

    def update_transaction(self, tx_id: str, changes: TransactionChanges) -> tuple[Transaction, Transaction]:
        """(수정 전, 수정 후)를 돌려준다."""
        if changes.is_empty():
            raise ValidationError(
                "수정할 필드가 지정되지 않았습니다.",
                "--date/--type/--category/--amount/--memo/--tags 중 하나 이상을 지정하세요.",
            )
        before = self.get_transaction(tx_id)
        updates = {name: value for name, value in vars(changes).items() if value is not None}
        if changes.category is not None:
            updates["category"] = self.require_category(changes.category)
        after = dataclasses.replace(before, **updates)
        self._transactions.replace(after)
        return before, after

    def delete_transaction(self, tx_id: str) -> Transaction:
        target = self.get_transaction(tx_id)
        self._transactions.delete(tx_id)
        return target

    def find(self, criteria: TransactionFilter | None = None, limit: int | None = None) -> list[Transaction]:
        """조건에 맞는 거래를 최신순으로 돌려준다.

        파일은 제너레이터로 한 줄씩 흘려보내며 필터링한다. limit가 있으면 heapq.nlargest가
        상위 N개만 유지하므로 메모리 사용량이 파일 크기가 아닌 N에 비례한다.
        """
        stream = self._filtered(criteria)
        if limit is None:
            return sorted(stream, key=lambda tx: tx.sort_key, reverse=True)
        return heapq.nlargest(limit, stream, key=lambda tx: tx.sort_key)

    def _filtered(self, criteria: TransactionFilter | None) -> Iterator[Transaction]:
        stream = self._transactions.stream()
        if criteria is None:
            return stream
        return (tx for tx in stream if criteria.matches(tx))

    # ------------------------------------------------------------------ 요약/예산

    def monthly_summary(self, month: YearMonth, top: int) -> MonthlySummary:
        income = expense = count = 0
        by_category: Counter[str] = Counter()
        for tx in self._filtered(TransactionFilter.for_month(month)):
            count += 1
            if tx.type is TransactionType.INCOME:
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] += tx.amount
        budget = self._budgets.get(month)
        return MonthlySummary(
            month=month,
            count=count,
            income=income,
            expense=expense,
            top_expenses=by_category.most_common(top),
            budget=budget.amount if budget else None,
        )

    def set_budget(self, month: YearMonth, amount: int) -> Budget:
        budget = Budget(month, amount)
        self._budgets.save(budget)
        return budget

    def get_budget(self, month: YearMonth) -> Budget | None:
        return self._budgets.get(month)

    def list_budgets(self) -> list[Budget]:
        return self._budgets.list_budgets()

    # ------------------------------------------------------------------ 카테고리

    def list_categories(self) -> list[str]:
        return self._categories.list_names()

    def require_category(self, raw: str) -> str:
        """등록된 카테고리인지 확인하고 정규화된 이름을 돌려준다."""
        name = parse_category_name(raw)
        if not self._categories.exists(name):
            registered = ", ".join(self.list_categories()) or "(없음)"
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {name}",
                f"등록된 카테고리: {registered} / 새 카테고리는 'category add --name {name}'로 등록하세요.",
            )
        return name

    def add_category(self, raw: str) -> str:
        name = parse_category_name(raw)
        if self._categories.exists(name):
            raise ConflictError(f"이미 등록된 카테고리입니다: {name}", "category list로 목록을 확인하세요.")
        self._categories.add_many([name])
        return name

    def remove_category(self, raw: str, replace_with: str | None = None) -> int:
        """카테고리를 삭제한다. 사용 중이면 replace_with가 있어야 하며, 옮겨진 거래 수를 돌려준다."""
        name = self.require_category(raw)
        in_use = self._transactions.count_category(name)
        moved = 0
        if in_use:
            if replace_with is None:
                raise ConflictError(
                    f"카테고리 '{name}'를 사용하는 거래가 {in_use}건 있어 삭제할 수 없습니다.",
                    f"대체 카테고리를 지정하세요. 예: category remove --name {name} --replace etc",
                )
            target = self.require_category(replace_with)
            if target == name:
                raise ValidationError("대체 카테고리가 삭제할 카테고리와 같습니다.", "다른 카테고리를 지정하세요.")
            # 거래를 먼저 옮긴 뒤 카테고리를 지운다: 중간에 실패해도 '없는 카테고리를 쓰는 거래'가 생기지 않는다.
            moved = self._transactions.reassign_category(name, target)
        self._categories.remove(name)
        return moved

    # ------------------------------------------------------------------ CSV 가져오기/내보내기

    def import_csv(self, path: Path) -> ImportResult:
        if not path.is_file():
            raise NotFoundError(f"가져올 파일이 없습니다: {path}", "--from에 CSV 파일 경로를 정확히 지정하세요.")
        result = ImportResult()
        valid: list[Transaction] = []
        next_number = self._transactions.next_number()
        categories = set(self.list_categories())
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                header = [name.strip().lower() for name in reader.fieldnames or []]
                missing = CSV_REQUIRED - set(header)
                if missing:
                    raise ValidationError(
                        f"CSV 헤더에 필수 컬럼이 없습니다: {', '.join(sorted(missing))}",
                        f"첫 줄은 헤더여야 합니다. 예: {','.join(CSV_COLUMNS)}",
                    )
                reader.fieldnames = header
                for row_no, row in enumerate(reader, start=2):
                    try:
                        tx = self._row_to_transaction(row, format_id(next_number), categories)
                    except ValidationError as exc:
                        result.skipped.append(f"{row_no}행: {exc.message}")
                        continue
                    valid.append(tx)
                    next_number += 1
        except UnicodeDecodeError:
            raise ValidationError(
                f"UTF-8로 읽을 수 없는 파일입니다: {path}", "CSV를 UTF-8 인코딩으로 다시 저장하세요."
            ) from None
        except csv.Error as exc:
            raise ValidationError(f"CSV 형식 오류: {exc}", "따옴표/구분자가 올바른지 확인하세요.") from None
        # 모든 행을 검증한 뒤 한 번에 추가한다: 파일을 읽다가 실패하면 아무것도 반영되지 않는다.
        result.imported = self._transactions.add_many(valid)
        return result

    @staticmethod
    def _row_to_transaction(row: dict[str, str | None], tx_id: str, categories: set[str]) -> Transaction:
        def cell(name: str) -> str:
            value = row.get(name)
            return value.strip() if isinstance(value, str) else ""

        for name in CSV_REQUIRED:
            if not cell(name):
                raise ValidationError(f"필수 값 '{name}'이(가) 비어 있습니다.")
        category = parse_category_name(cell("category"))
        if category not in categories:
            raise ValidationError(f"등록되지 않은 카테고리입니다: {category}")
        return Transaction(
            id=tx_id,
            type=parse_type(cell("type")),
            date=parse_date(cell("date")),
            amount=parse_amount(cell("amount")),
            category=category,
            memo=parse_memo(cell("memo")),
            tags=parse_tags(cell("tags")),
        )

    def export_csv(self, path: Path, criteria: TransactionFilter) -> int:
        if not path.parent.is_dir():
            raise NotFoundError(f"저장할 폴더가 없습니다: {path.parent}", "폴더를 먼저 만들거나 --out 경로를 확인하세요.")
        if path.is_dir():
            raise ValidationError(f"--out 경로가 폴더입니다: {path}", "파일 이름까지 지정하세요. 예: --out export.csv")
        # 내보내기는 다시 가져오기 쉽도록 오래된 순(날짜 오름차순)으로 쓴다.
        rows = sorted(self._filtered(criteria), key=lambda tx: tx.sort_key)
        with atomic_write(path) as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            for tx in rows:
                writer.writerow(
                    [tx.date.isoformat(), tx.type.value, tx.category, tx.amount, tx.memo, ",".join(tx.tags)]
                )
        return len(rows)
