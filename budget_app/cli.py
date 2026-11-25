"""CLI 계층: 명령어 파싱, 대화형 입력, 화면 출력만 담당한다."""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Callable, NoReturn, Sequence, TypeVar

from .decorators import handle_errors, log_execution, report_error, timed
from .errors import ExitCode, InputAbortedError, ValidationError
from .models import (
    Transaction,
    TransactionChanges,
    TransactionFilter,
    parse_amount,
    parse_category_name,
    parse_date,
    parse_memo,
    parse_month,
    parse_tags,
    parse_tx_id,
    parse_type,
)
from .services import CSV_COLUMNS, InitReport, LedgerService

T = TypeVar("T")
Handler = Callable[[LedgerService, argparse.Namespace], int]

DEFAULT_DATA_DIR = "data"
DEFAULT_LIST_LIMIT = 10
DEFAULT_TOP = 3
LOG_FILE = "app.log"


# ---------------------------------------------------------------------------
# 출력/입력 도우미
# ---------------------------------------------------------------------------


def won(amount: int) -> str:
    return f"{amount:,}원"


def format_transaction(tx: Transaction) -> str:
    parts = [tx.id, tx.date.isoformat(), tx.type.value.ljust(7), tx.category, f"{tx.amount:,}", tx.memo]
    line = " | ".join(parts).rstrip()
    if tx.tags:
        line += "  " + " ".join(f"#{tag}" for tag in tx.tags)
    return line


def print_transactions(txs: Sequence[Transaction], empty_message: str) -> None:
    if not txs:
        print(empty_message)
        return
    for tx in txs:
        print(format_transaction(tx))


def ask(label: str, parse: Callable[[str], T]) -> T:
    """올바른 값이 들어올 때까지 반복해서 입력받는다."""
    while True:
        try:
            raw = input(f"{label}: ")
        except EOFError:
            raise InputAbortedError(
                "입력이 끝나 저장하지 않고 종료합니다.", "모든 항목을 입력해야 저장됩니다."
            ) from None
        try:
            return parse(raw)
        except ValidationError as exc:
            report_error(exc.message, exc.hint)


def optional(parse: Callable[[str], T]) -> Callable[[str | None], T | None]:
    """옵션 값이 주어졌을 때만 파싱한다."""
    return lambda raw: None if raw is None else parse(raw)


def build_filter(args: argparse.Namespace) -> TransactionFilter:
    return TransactionFilter(
        date_from=optional(parse_date)(args.date_from),
        date_to=optional(parse_date)(args.date_to),
        category=optional(parse_category_name)(getattr(args, "category", None)),
        type=optional(parse_type)(getattr(args, "type", None)),
        keyword=getattr(args, "q", None) or None,
        tag=(getattr(args, "tag", None) or "").strip() or None,
    )


# ---------------------------------------------------------------------------
# 명령 핸들러
# ---------------------------------------------------------------------------


@log_execution
@timed
def cmd_add(service: LedgerService, args: argparse.Namespace) -> int:
    print("새 거래를 입력하세요. (취소: Ctrl+C)")
    tx_date = ask("날짜(YYYY-MM-DD, 엔터=오늘)", lambda raw: parse_date(raw) if raw.strip() else date.today())
    tx_type = ask("타입(income/expense)", parse_type)
    category = ask("카테고리", service.require_category)
    amount = ask("금액(양수)", parse_amount)
    memo = ask("메모(선택)", parse_memo)
    tags = ask("태그(쉼표로 구분, 없으면 엔터)", parse_tags)
    tx = service.add_transaction(tx_date, tx_type, category, amount, memo, tags)
    print(f"[저장 완료] id={tx.id}")
    return ExitCode.OK


@log_execution
@timed
def cmd_list(service: LedgerService, args: argparse.Namespace) -> int:
    print_transactions(service.find(limit=args.limit), "[안내] 저장된 거래가 없습니다. 'add'로 거래를 추가하세요.")
    return ExitCode.OK


@log_execution
@timed
def cmd_search(service: LedgerService, args: argparse.Namespace) -> int:
    txs = service.find(build_filter(args), limit=args.limit)
    print_transactions(txs, "[안내] 조건에 맞는 거래가 없습니다.")
    if txs:
        print(f"-- {len(txs)}건")
    return ExitCode.OK


@log_execution
@timed
def cmd_summary(service: LedgerService, args: argparse.Namespace) -> int:
    month = parse_month(args.month)
    summary = service.monthly_summary(month, args.top)
    print(f"[{month} 월별 요약]")
    if summary.count == 0:
        print("데이터 없음 (해당 월에 등록된 거래가 없습니다)")
    else:
        print(f"총 수입: {won(summary.income)}")
        print(f"총 지출: {won(summary.expense)}")
        print(f"잔액: {won(summary.balance)}")

    if summary.budget is None:
        print(f"예산: 미설정 (설정: budget set --month {month} --amount <금액>)")
    else:
        print(f"예산: {won(summary.budget)} (사용률 {summary.budget_usage:.1f}%)")
        if summary.over_budget:
            print(f"[경고] 예산을 {won(summary.over_budget)} 초과했습니다!")

    if summary.count:
        print()
        print(f"지출 TOP {args.top}")
        if not summary.top_expenses:
            print("(지출 내역 없음)")
        for rank, (category, amount) in enumerate(summary.top_expenses, start=1):
            print(f"{rank}) {category} {won(amount)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_budget_set(service: LedgerService, args: argparse.Namespace) -> int:
    budget = service.set_budget(parse_month(args.month), parse_amount(args.amount))
    print(f"[저장 완료] {budget.month} 예산 {won(budget.amount)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_budget_show(service: LedgerService, args: argparse.Namespace) -> int:
    if args.month:
        month = parse_month(args.month)
        budget = service.get_budget(month)
        if budget is None:
            print(f"[안내] {month} 예산이 설정되어 있지 않습니다.")
        else:
            print(f"{budget.month} 예산 {won(budget.amount)}")
        return ExitCode.OK
    budgets = service.list_budgets()
    if not budgets:
        print("[안내] 설정된 예산이 없습니다. 'budget set --month YYYY-MM --amount 금액'으로 설정하세요.")
    for budget in budgets:
        print(f"- {budget.month}: {won(budget.amount)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_category_add(service: LedgerService, args: argparse.Namespace) -> int:
    name = service.add_category(args.name) if args.name else ask("카테고리명", service.add_category)
    print(f"[저장 완료] category={name}")
    return ExitCode.OK


@log_execution
@timed
def cmd_category_list(service: LedgerService, args: argparse.Namespace) -> int:
    names = service.list_categories()
    if not names:
        print("[안내] 등록된 카테고리가 없습니다. 'category add'로 추가하세요.")
    for name in names:
        print(f"- {name}")
    return ExitCode.OK


@log_execution
@timed
def cmd_category_remove(service: LedgerService, args: argparse.Namespace) -> int:
    name = parse_category_name(args.name) if args.name else ask("삭제할 카테고리명", parse_category_name)
    moved = service.remove_category(name, args.replace)
    if moved:
        print(f"[이동 완료] {moved}건의 거래를 '{parse_category_name(args.replace)}'(으)로 옮겼습니다.")
    print(f"[삭제 완료] category={name}")
    return ExitCode.OK


@log_execution
@timed
def cmd_update(service: LedgerService, args: argparse.Namespace) -> int:
    changes = TransactionChanges(
        date=optional(parse_date)(args.date),
        type=optional(parse_type)(args.type),
        category=optional(parse_category_name)(args.category),
        amount=optional(parse_amount)(args.amount),
        memo=optional(parse_memo)(args.memo),
        tags=optional(parse_tags)(args.tags),
    )
    before, after = service.update_transaction(parse_tx_id(args.id), changes)
    print(f"[수정 완료] id={after.id}")
    print(f"  이전: {format_transaction(before)}")
    print(f"  이후: {format_transaction(after)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_delete(service: LedgerService, args: argparse.Namespace) -> int:
    removed = service.delete_transaction(parse_tx_id(args.id))
    print(f"[삭제 완료] {format_transaction(removed)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_import(service: LedgerService, args: argparse.Namespace) -> int:
    result = service.import_csv(Path(args.source))
    for reason in result.skipped:
        print(f"  [건너뜀] {reason}")
    print(f"[완료] imported={result.imported}, skipped={len(result.skipped)}")
    return ExitCode.OK


@log_execution
@timed
def cmd_export(service: LedgerService, args: argparse.Namespace) -> int:
    if args.month and (args.date_from or args.date_to):
        raise ValidationError("--month와 --from/--to는 함께 쓸 수 없습니다.", "둘 중 한 가지 방식만 지정하세요.")
    if args.month:
        criteria = TransactionFilter.for_month(parse_month(args.month))
    elif args.date_from or args.date_to:
        criteria = build_filter(args)
    else:
        raise ValidationError(
            "내보낼 기간 조건이 없습니다.",
            "--month YYYY-MM 또는 --from YYYY-MM-DD --to YYYY-MM-DD 중 하나 이상을 지정하세요.",
        )
    out = Path(args.out)
    count = service.export_csv(out, criteria)
    print(f"[완료] {out} ({count} records)")
    return ExitCode.OK


# ---------------------------------------------------------------------------
# 파서 구성
# ---------------------------------------------------------------------------


class AppArgumentParser(argparse.ArgumentParser):
    """argparse 오류도 '[오류] 원인 + [힌트]' 형식으로 출력한다 (종료 코드 2)."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        report_error(message, f"'{self.prog} --help'로 사용법을 확인하세요.")
        raise SystemExit(ExitCode.USAGE)


def positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"정수가 아닙니다: {raw!r}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"1 이상이어야 합니다: {value}")
    return value


def add_period_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="시작일(포함)")
    parser.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="종료일(포함)")


def build_parser() -> argparse.ArgumentParser:
    # 공통 옵션은 하위 명령 뒤에서도 쓸 수 있게 한다. SUPPRESS: 지정하지 않으면 최상위 값을 덮어쓰지 않음.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=argparse.SUPPRESS, help=f"데이터 폴더 (기본: ./{DEFAULT_DATA_DIR})")
    common.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS, help="실행 로그/시간을 화면에도 출력")

    parser = AppArgumentParser(
        prog="python -m budget_app",
        description="파일 기반 콘솔 가계부",
        epilog="각 명령의 자세한 사용법: python -m budget_app <command> --help",
    )
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help=f"데이터 폴더 (기본: ./{DEFAULT_DATA_DIR})")
    parser.add_argument("--verbose", action="store_true", help="실행 로그/시간을 화면에도 출력")
    commands = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    def command(
        subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
        name: str,
        handler: Handler | None,
        help_text: str,
    ) -> argparse.ArgumentParser:
        sub = subparsers.add_parser(name, parents=[common], help=help_text, description=help_text)
        if handler is not None:
            sub.set_defaults(handler=handler)
        return sub

    command(commands, "add", cmd_add, "거래 추가 (대화형 입력)")

    p = command(commands, "list", cmd_list, "거래 목록 (최신순)")
    p.add_argument("--limit", type=positive_int, default=DEFAULT_LIST_LIMIT, help=f"출력 건수 (기본: {DEFAULT_LIST_LIMIT})")

    p = command(commands, "search", cmd_search, "조건 검색 (최신순, 조건은 AND로 결합)")
    add_period_options(p)
    p.add_argument("--category", help="카테고리")
    p.add_argument("--type", help="income 또는 expense")
    p.add_argument("--q", help="메모 키워드 (대소문자 무시, 부분 일치)")
    p.add_argument("--tag", help="태그 (대소문자 무시, 정확히 일치)")
    p.add_argument("--limit", type=positive_int, help="최대 출력 건수 (기본: 전체)")

    p = command(commands, "summary", cmd_summary, "월별 요약 (수입/지출/잔액, 지출 TOP N, 예산 사용률)")
    p.add_argument("--month", required=True, metavar="YYYY-MM", help="요약할 월")
    p.add_argument("--top", type=positive_int, default=DEFAULT_TOP, help=f"지출 상위 카테고리 수 (기본: {DEFAULT_TOP})")

    p = command(commands, "budget", None, "월 예산 설정/조회")
    budget_cmds = p.add_subparsers(dest="budget_command", metavar="<set|show>", required=True)
    p = command(budget_cmds, "set", cmd_budget_set, "월 예산 설정 (같은 월은 덮어씀)")
    p.add_argument("--month", required=True, metavar="YYYY-MM")
    p.add_argument("--amount", required=True, help="양의 정수 금액")
    p = command(budget_cmds, "show", cmd_budget_show, "월 예산 조회 (--month 없으면 전체)")
    p.add_argument("--month", metavar="YYYY-MM")

    p = command(commands, "category", None, "카테고리 관리")
    category_cmds = p.add_subparsers(dest="category_command", metavar="<add|list|remove>", required=True)
    p = command(category_cmds, "add", cmd_category_add, "카테고리 추가 (--name 없으면 대화형 입력)")
    p.add_argument("--name", help="카테고리명")
    command(category_cmds, "list", cmd_category_list, "카테고리 목록")
    p = command(
        category_cmds, "remove", cmd_category_remove,
        "카테고리 삭제 (사용 중이면 --replace로 대체 카테고리를 지정해야 함)",
    )
    p.add_argument("--name", help="삭제할 카테고리명 (없으면 대화형 입력)")
    p.add_argument("--replace", metavar="CATEGORY", help="사용 중인 거래를 옮길 대체 카테고리")

    p = command(commands, "update", cmd_update, "거래 수정 (옵션 방식: 지정한 필드만 변경)")
    p.add_argument("--id", required=True, help="수정할 거래 id (예: TX-000012)")
    p.add_argument("--date", metavar="YYYY-MM-DD")
    p.add_argument("--type", help="income 또는 expense")
    p.add_argument("--category")
    p.add_argument("--amount", help="양의 정수 금액")
    p.add_argument("--memo", help='메모 ("" 지정 시 비움)')
    p.add_argument("--tags", help='쉼표 구분 태그 ("" 지정 시 비움)')

    p = command(commands, "delete", cmd_delete, "거래 삭제")
    p.add_argument("--id", required=True, help="삭제할 거래 id (예: TX-000012)")

    p = command(commands, "import", cmd_import, f"CSV 가져오기 (헤더: {','.join(CSV_COLUMNS)})")
    p.add_argument("--from", dest="source", required=True, metavar="CSV", help="가져올 CSV 파일 (UTF-8, 헤더 포함)")

    p = command(commands, "export", cmd_export, "CSV 내보내기 (--month 또는 --from/--to 필수)")
    p.add_argument("--out", required=True, metavar="CSV", help="저장할 CSV 파일 경로")
    p.add_argument("--month", metavar="YYYY-MM")
    add_period_options(p)

    return parser


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def configure_logging(data_dir: Path, verbose: bool) -> None:
    logger = logging.getLogger("budget_app")
    logger.setLevel(logging.INFO)
    file_handler = logging.FileHandler(data_dir / LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(file_handler)
    if verbose:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(logging.Formatter("[로그] %(message)s"))
        logger.addHandler(stream_handler)


def print_init_report(report: InitReport, data_dir: Path) -> None:
    if report.created_files:
        print(f"[초기화] 데이터 파일을 생성했습니다: {data_dir}/ ({', '.join(report.created_files)})")
    if report.seeded_categories:
        print(f"[초기화] 카테고리가 비어 있어 기본 카테고리를 등록했습니다: {', '.join(report.seeded_categories)}")


@handle_errors
def run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    service, report = LedgerService.open(data_dir)
    configure_logging(data_dir, args.verbose)
    print_init_report(report, data_dir)
    handler: Handler = args.handler
    return handler(service, args)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run(args)
