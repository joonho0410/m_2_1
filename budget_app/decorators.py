"""공통 관심사(예외 처리 / 실행 로그 / 실행 시간 측정)를 비즈니스 로직에서 분리한 데코레이터."""

import functools
import logging
import sys
import time
from typing import Callable, ParamSpec, TypeVar

from .errors import AppError, ExitCode

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("budget_app")


def report_error(message: str, hint: str | None = None) -> None:
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 스택트레이스 대신 '원인 + 힌트'로 출력하고 0이 아닌 종료 코드로 바꾼다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except AppError as exc:
            logger.warning("%s: %s", type(exc).__name__, exc.message)
            report_error(exc.message, exc.hint)
            return int(exc.exit_code)
        except KeyboardInterrupt:
            print("\n[중단] 사용자가 실행을 취소했습니다. 저장되지 않은 입력은 버려졌습니다.", file=sys.stderr)
            return int(ExitCode.INTERRUPTED)
        except OSError as exc:
            logger.warning("OSError: %s", exc)
            target = f" ({exc.filename})" if exc.filename else ""
            report_error(
                f"파일을 처리하지 못했습니다{target}: {exc.strerror or exc}",
                "경로가 올바른지, 읽기/쓰기 권한이 있는지 확인하세요.",
            )
            return int(ExitCode.STORAGE)
        except Exception as exc:  # 마지막 방어선: 사용자에게는 원인만, 상세는 로그 파일로
            logger.exception("unexpected error")
            report_error(
                f"예상하지 못한 오류가 발생했습니다: {type(exc).__name__}: {exc}",
                "데이터 폴더의 app.log에서 상세 내용을 확인하세요.",
            )
            return int(ExitCode.UNEXPECTED)

    return wrapper


def log_execution(func: Callable[P, R]) -> Callable[P, R]:
    """명령 시작/종료(또는 실패)를 로그로 남긴다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        logger.info("start %s", func.__name__)
        try:
            result = func(*args, **kwargs)
        except BaseException as exc:
            logger.info("fail  %s (%s)", func.__name__, type(exc).__name__)
            raise
        logger.info("end   %s -> %s", func.__name__, result)
        return result

    return wrapper


def timed(func: Callable[P, R]) -> Callable[P, R]:
    """실행 시간을 측정해 로그로 남긴다. 예외가 나도 측정값은 기록된다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        started = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info("time  %s %.2fms", func.__name__, elapsed_ms)

    return wrapper
