"""애플리케이션 예외 정의.

모든 사용자 대상 오류는 AppError 계열로 표현하며, '원인(message)'과 '해결 힌트(hint)',
그리고 프로세스 종료 코드(exit_code)를 함께 가진다.
"""

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    VALIDATION = 1  # 입력값 검증 실패
    USAGE = 2  # 명령/옵션 사용법 오류 (argparse)
    NOT_FOUND = 3  # 대상 데이터(id, 파일 등) 없음
    STORAGE = 4  # 저장 파일 읽기/쓰기 실패, 파일 손상
    CONFLICT = 5  # 사용 중인 카테고리 삭제 등 상태 충돌
    UNEXPECTED = 70  # 예상하지 못한 내부 오류
    INTERRUPTED = 130  # Ctrl+C 등 사용자 중단


class AppError(Exception):
    exit_code: ExitCode = ExitCode.VALIDATION

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(AppError):
    exit_code = ExitCode.VALIDATION


class NotFoundError(AppError):
    exit_code = ExitCode.NOT_FOUND


class StorageError(AppError):
    exit_code = ExitCode.STORAGE


class ConflictError(AppError):
    exit_code = ExitCode.CONFLICT


class InputAbortedError(AppError):
    exit_code = ExitCode.INTERRUPTED
