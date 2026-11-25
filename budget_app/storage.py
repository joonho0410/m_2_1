"""저장소 계층: JSONL 파일 I/O만 책임진다.

- 읽기는 항상 제너레이터로 한 줄씩 스트리밍한다(파일 전체를 메모리에 올리지 않음).
- 추가는 append, 수정/삭제는 임시 파일에 전체를 다시 쓴 뒤 os.replace로 원자적 교체한다.
"""

import dataclasses
import json
import os
import shutil
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from typing import IO, Any, Callable, Generic, Iterable, Iterator, TypeVar

from .errors import AppError, StorageError
from .models import Budget, Transaction, YearMonth, format_id, id_number, parse_category_name

T = TypeVar("T")

TRANSACTIONS_FILE = "transactions.jsonl"
CATEGORIES_FILE = "categories.jsonl"
BUDGETS_FILE = "budgets.jsonl"


@contextmanager
def atomic_write(path: Path) -> Iterator[IO[str]]:
    """같은 폴더의 임시 파일에 쓰고, 성공했을 때만 대상 파일과 교체한다.

    중간에 예외가 나면 임시 파일만 지워지고 원본은 그대로 남는다.
    """
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        if path.exists():
            shutil.copymode(path, tmp_name)  # mkstemp은 0600으로 만들므로 원본 권한을 유지한다.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


class JsonlFile(Generic[T]):
    """한 줄에 JSON 객체 하나를 저장하는 파일. encode/decode로 도메인 객체와 변환한다."""

    def __init__(
        self,
        path: Path,
        decode: Callable[[dict[str, Any]], T],
        encode: Callable[[T], dict[str, Any]],
    ) -> None:
        self.path = path
        self._decode = decode
        self._encode = encode

    def ensure_exists(self) -> bool:
        """파일이 없으면 빈 파일을 만든다. 새로 만들었으면 True."""
        if self.path.exists():
            if not self.path.is_file():
                raise StorageError(
                    f"저장 경로가 파일이 아닙니다: {self.path}", "--data-dir로 다른 폴더를 지정하세요."
                )
            return False
        self.path.touch()
        return True

    def is_empty(self) -> bool:
        with closing(self.stream()) as stream:
            return next(stream, None) is None

    def stream(self) -> Iterator[T]:
        """레코드를 한 줄씩 읽어 yield 한다. 손상된 줄은 줄 번호와 함께 보고한다.

        끝까지 소비하지 않고 중간에 멈추면 yield에서 정지한 채 파일이 열려 있으므로,
        next()/any()처럼 일찍 빠져나오는 쪽은 closing()으로 감싸 즉시 닫아야 한다.
        """
        with self.path.open("r", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                if line.strip():
                    yield self._decode_line(line, line_no)

    def _decode_line(self, line: str, line_no: int) -> T:
        try:
            data = json.loads(line)
            if not isinstance(data, dict):
                raise ValueError("JSON 객체가 아닙니다.")
            return self._decode(data)
        except (ValueError, KeyError, TypeError, AppError) as exc:
            reason = exc.message if isinstance(exc, AppError) else str(exc)
            raise StorageError(
                f"{self.path.name} {line_no}번째 줄을 읽을 수 없습니다: {reason}",
                "파일을 직접 수정했다면 해당 줄을 고치거나 삭제하세요.",
            ) from None

    def append(self, items: Iterable[T]) -> int:
        count = 0
        with self.path.open("a", encoding="utf-8") as handle:
            for item in items:
                handle.write(self._dumps(item))
                count += 1
        return count

    def rewrite(self, items: Iterable[T]) -> int:
        """items로 파일 전체를 원자적으로 교체한다.

        items는 self.stream()에서 파생된 제너레이터여도 된다: 원본을 끝까지 읽은 뒤에
        교체가 일어나므로 읽는 도중 원본이 바뀌지 않는다.
        """
        count = 0
        with atomic_write(self.path) as handle:
            for item in items:
                handle.write(self._dumps(item))
                count += 1
        return count

    def _dumps(self, item: T) -> str:
        return json.dumps(self._encode(item), ensure_ascii=False) + "\n"


class TransactionRepository:
    def __init__(self, path: Path) -> None:
        self._file: JsonlFile[Transaction] = JsonlFile(path, Transaction.from_dict, Transaction.to_dict)

    def ensure_exists(self) -> bool:
        return self._file.ensure_exists()

    def stream(self) -> Iterator[Transaction]:
        return self._file.stream()

    def get(self, tx_id: str) -> Transaction | None:
        with closing(self.stream()) as stream:
            return next((tx for tx in stream if tx.id == tx_id), None)

    def next_number(self) -> int:
        return max((id_number(tx.id) for tx in self.stream()), default=0) + 1

    def add(self, tx: Transaction) -> None:
        self._file.append([tx])

    def add_many(self, txs: Iterable[Transaction]) -> int:
        return self._file.append(txs)

    def new_id(self) -> str:
        return format_id(self.next_number())

    def replace(self, updated: Transaction) -> bool:
        found = False

        def patched() -> Iterator[Transaction]:
            nonlocal found
            for tx in self.stream():
                if tx.id == updated.id:
                    found = True
                    yield updated
                else:
                    yield tx

        self._file.rewrite(patched())
        return found

    def delete(self, tx_id: str) -> bool:
        found = False

        def remaining() -> Iterator[Transaction]:
            nonlocal found
            for tx in self.stream():
                if tx.id == tx_id:
                    found = True
                    continue
                yield tx

        self._file.rewrite(remaining())
        return found

    def count_category(self, name: str) -> int:
        return sum(1 for tx in self.stream() if tx.category == name)

    def reassign_category(self, old: str, new: str) -> int:
        changed = 0

        def reassigned() -> Iterator[Transaction]:
            nonlocal changed
            for tx in self.stream():
                if tx.category == old:
                    changed += 1
                    yield dataclasses.replace(tx, category=new)
                else:
                    yield tx

        self._file.rewrite(reassigned())
        return changed


class CategoryStore:
    def __init__(self, path: Path) -> None:
        self._file: JsonlFile[str] = JsonlFile(
            path, lambda d: parse_category_name(str(d.get("name", ""))), lambda n: {"name": n}
        )

    def ensure_exists(self) -> bool:
        return self._file.ensure_exists()

    def is_empty(self) -> bool:
        return self._file.is_empty()

    def list_names(self) -> list[str]:
        return sorted(set(self._file.stream()))

    def exists(self, name: str) -> bool:
        with closing(self._file.stream()) as stream:
            return any(existing == name for existing in stream)

    def add_many(self, names: Iterable[str]) -> int:
        return self._file.append(names)

    def remove(self, name: str) -> bool:
        found = False

        def remaining() -> Iterator[str]:
            nonlocal found
            for existing in self._file.stream():
                if existing == name:
                    found = True
                    continue
                yield existing

        self._file.rewrite(remaining())
        return found


class BudgetStore:
    def __init__(self, path: Path) -> None:
        self._file: JsonlFile[Budget] = JsonlFile(path, Budget.from_dict, Budget.to_dict)

    def ensure_exists(self) -> bool:
        return self._file.ensure_exists()

    def get(self, month: YearMonth) -> Budget | None:
        with closing(self._file.stream()) as stream:
            return next((b for b in stream if b.month == month), None)

    def list_budgets(self) -> list[Budget]:
        return sorted(self._file.stream(), key=lambda b: (b.month.year, b.month.month))

    def save(self, budget: Budget) -> None:
        """같은 월의 예산이 있으면 덮어쓰고, 없으면 추가한다."""

        def merged() -> Iterator[Budget]:
            for existing in self._file.stream():
                if existing.month != budget.month:
                    yield existing
            yield budget

        self._file.rewrite(merged())
