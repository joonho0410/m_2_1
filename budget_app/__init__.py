"""파일 기반 콘솔 가계부 패키지."""

import logging

# 로그 설정 전에 발생한 로그가 Python 기본 핸들러로 stderr에 출력(스택트레이스 포함)되지 않도록 한다.
logging.getLogger("budget_app").addHandler(logging.NullHandler())

__version__ = "1.0.0"
