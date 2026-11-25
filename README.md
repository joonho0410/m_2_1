# 콘솔 가계부 (budget_app)

파일(JSONL) 기반 콘솔 가계부입니다. 거래 추가/조회/검색/수정/삭제, 월별 요약, 예산 경고, 카테고리 관리, CSV 가져오기/내보내기를 지원합니다.
표준 라이브러리만 사용하며 Python 3.10 이상에서 동작합니다.

## 실행 방법

```bash
# 프로젝트 루트(budget_app 폴더가 있는 위치)에서 실행
python -m budget_app <command> [options]

python -m budget_app --help            # 전체 명령 목록
python -m budget_app summary --help    # 명령별 사용법 (모든 명령/하위 명령에서 지원)
```

공통 옵션 (명령 앞/뒤 어디에 써도 됨)

| 옵션 | 설명 |
| --- | --- |
| `--data-dir <폴더>` | 데이터 폴더 지정 (기본: `./data`) |
| `--verbose` | 실행 로그와 실행 시간을 화면(stderr)에도 출력 |

## 저장 파일 위치/형식

기본 위치는 실행한 폴더 기준 `./data/`이며 `--data-dir`로 바꿀 수 있습니다.
저장 포맷은 **JSONL**(UTF-8, 한 줄에 JSON 객체 하나)입니다.

| 파일 | 내용 | 한 줄 예시 |
| --- | --- | --- |
| `transactions.jsonl` | 거래 내역 | `{"id": "TX-000012", "type": "expense", "date": "2024-01-15", "amount": 15000, "category": "food", "memo": "점심", "tags": ["meal"]}` |
| `categories.jsonl` | 카테고리 | `{"name": "food"}` |
| `budgets.jsonl` | 월 예산 | `{"month": "2024-01", "amount": 500000}` |
| `app.log` | 실행 로그 (데코레이터가 기록) | `2024-01-15 12:00:00,000 INFO time  cmd_list 0.97ms` |

### 초기 실행 정책

- 데이터 폴더나 파일이 없으면 **자동 생성**하고 `[초기화]` 안내 메시지를 출력합니다.
- 카테고리 파일이 비어 있으면 **기본 카테고리를 자동 생성**합니다 (안 A): `food, transport, rent, shopping, salary, etc`
  - 모든 카테고리를 삭제하면 다음 실행 때 기본 카테고리가 다시 생성됩니다.

### 저장 안정성

- 추가(`add`, `import`)는 파일 끝에 append 합니다. `import`는 모든 행을 검증한 뒤 한 번에 추가합니다.
- 수정/삭제(`update`, `delete`, `category remove`, `budget set`)는 같은 폴더의 **임시 파일에 전체를 다시 쓴 뒤 `os.replace`로 원자적으로 교체**합니다.
  중간에 오류가 나도 원본 파일은 바뀌지 않습니다.
- 파일에 손상된 줄이 있으면 줄 번호와 함께 오류를 알리고, 수정/삭제를 진행하지 않습니다.

## 주요 명령 예시

### 거래 추가 (대화형)

```text
$ python -m budget_app add
새 거래를 입력하세요. (취소: Ctrl+C)
날짜(YYYY-MM-DD, 엔터=오늘): 2024-13-40
[오류] 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): '2024-13-40'
[힌트] 예: 2024-01-15
날짜(YYYY-MM-DD, 엔터=오늘): 2024-01-15
타입(income/expense): expense
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000012
```

잘못된 값(날짜 형식, 0/음수 금액, 허용되지 않은 타입, 등록되지 않은 카테고리)은 오류와 힌트를 보여준 뒤 해당 항목만 다시 입력받습니다.

### 목록 / 검색

```bash
python -m budget_app list                    # 최신순 10건 (기본값)
python -m budget_app list --limit 3

python -m budget_app search --from 2024-01-01 --to 2024-01-31
python -m budget_app search --category food --type expense
python -m budget_app search --q 점심          # 메모 키워드 (부분 일치, 대소문자 무시)
python -m budget_app search --tag meal       # 태그 (정확히 일치, 대소문자 무시)
python -m budget_app search --type income --limit 5
```

```text
TX-000012 | 2024-01-15 | expense | food | 15,000 | 점심  #meal
TX-000011 | 2024-01-14 | income  | salary | 3,000,000 |
```

- 정렬: 날짜 내림차순, 같은 날짜면 나중에 등록된 id가 먼저.
- 검색 조건은 모두 AND로 결합됩니다.

### 월별 요약 + 예산

```text
$ python -m budget_app budget set --month 2024-01 --amount 100000
[저장 완료] 2024-01 예산 100,000원

$ python -m budget_app summary --month 2024-01 --top 3
[2024-01 월별 요약]
총 수입: 3,000,000원
총 지출: 215,000원
잔액: 2,785,000원
예산: 100,000원 (사용률 215.0%)
[경고] 예산을 115,000원 초과했습니다!

지출 TOP 3
1) rent 150,000원
2) food 45,000원
3) transport 20,000원
```

- `--top` 기본값은 3입니다.
- 거래가 없는 달은 `데이터 없음`을 출력합니다.
- `budget show`로 전체 예산 목록을, `budget show --month 2024-01`로 특정 월 예산을 조회합니다. 같은 월에 다시 `set`하면 덮어씁니다.

### 카테고리 관리

```bash
python -m budget_app category add              # 대화형: "카테고리명: " 입력
python -m budget_app category add --name cafe  # 옵션 방식
python -m budget_app category list
python -m budget_app category remove --name cafe
python -m budget_app category remove --name cafe --replace food
```

- 카테고리명은 소문자로 정규화되며, 1~30자의 한글/영문/숫자/`_`/`-`만 허용합니다.
- **사용 중인 카테고리 삭제 정책**: 해당 카테고리를 쓰는 거래가 있으면 기본적으로 **삭제를 막습니다.**
  `--replace <대체 카테고리>`를 지정하면 거래를 대체 카테고리로 옮긴 뒤 삭제합니다.

### 거래 수정 (옵션 방식으로 고정)

`update`는 **옵션 기반(안 A)** 입니다. 지정한 필드만 바뀌고 나머지는 유지됩니다.

```bash
python -m budget_app update --id TX-000012 --amount 18000 --memo "점심(곱빼기)"
python -m budget_app update --id 12 --category transport --tags "taxi,late"
python -m budget_app update --id 12 --memo "" --tags ""   # 메모/태그 비우기
```

옵션: `--id`(필수), `--date`, `--type`, `--category`, `--amount`, `--memo`, `--tags`. 수정할 필드는 하나 이상 있어야 합니다.
id는 `TX-000012`, `tx-12`, `12` 형식을 모두 받습니다.

### 거래 삭제

```text
$ python -m budget_app delete --id TX-000012
[삭제 완료] TX-000012 | 2024-01-15 | expense | food | 15,000 | 점심  #meal

$ python -m budget_app delete --id TX-000999
[오류] id=TX-000999 거래를 찾을 수 없습니다 (없는 데이터).
[힌트] list 또는 search 명령으로 존재하는 id를 확인하세요.
```

### 가져오기 / 내보내기

```text
$ python -m budget_app import --from samples/import_example.csv
[완료] imported=5, skipped=0

$ python -m budget_app export --out export.csv --month 2024-01
[완료] export.csv (12 records)

$ python -m budget_app export --out q1.csv --from 2024-01-01 --to 2024-03-31
```

- `export`는 `--month` 또는 `--from`/`--to`(하나만 써도 됨) 중 한 가지 기간 조건이 필수이며, 둘을 함께 쓸 수는 없습니다.
- `export` 결과는 다시 가져오기 쉽도록 **오래된 순(날짜 오름차순)** 으로 저장됩니다. 같은 이름의 파일은 덮어씁니다.
- `import`는 행 단위로 검증합니다. 잘못된 행은 `[건너뜀] N행: 원인`으로 알리고 나머지만 등록합니다.
  가져온 거래에는 새 id가 부여됩니다.

## import/export CSV 스키마

UTF-8, 첫 줄은 헤더. 컬럼 순서는 상관없지만 헤더 이름은 아래와 같아야 합니다.

| column | required | 설명 |
| --- | --- | --- |
| date | Y | `YYYY-MM-DD` |
| type | Y | `income` / `expense` |
| category | Y | 등록된 카테고리 (없으면 해당 행 건너뜀) |
| amount | Y | 양수 정수 (`1,250`처럼 따옴표로 감싼 천 단위 쉼표 허용) |
| memo | N | 문자열 (최대 200자) |
| tags | N | 쉼표(,) 구분 문자열. 쉼표가 있으므로 `"meal,lunch"`처럼 따옴표로 감쌈 |

```csv
date,type,category,amount,memo,tags
2024-01-14,income,salary,3000000,1월 월급,
2024-01-15,expense,food,15000,점심,"meal,lunch"
```

## 오류 처리와 종료 코드

오류는 스택트레이스 없이 `[오류] 원인` + `[힌트] 해결 방법` 형식으로 stderr에 출력됩니다.
예상하지 못한 오류의 상세 내용은 `app.log`에만 기록됩니다.

| 코드 | 의미 |
| --- | --- |
| 0 | 정상 종료 |
| 1 | 입력값 검증 실패 (날짜/금액/타입/카테고리 등) |
| 2 | 명령/옵션 사용법 오류 |
| 3 | 대상 없음 (없는 id, 없는 파일/폴더) |
| 4 | 저장 파일 읽기/쓰기 실패, 파일 손상 |
| 5 | 상태 충돌 (중복 카테고리, 사용 중인 카테고리 삭제) |
| 70 | 예상하지 못한 내부 오류 |
| 130 | 사용자 중단 (Ctrl+C, 입력 종료) |

## 프로젝트 구조

```text
budget_app/
├── __main__.py    # python -m budget_app 진입점
├── cli.py         # CLI 계층: argparse, 대화형 입력, 화면 출력
├── services.py    # 서비스 계층: 비즈니스 규칙, 요약 계산, CSV 가져오기/내보내기
├── storage.py     # 저장소 계층: JSONL 스트리밍 읽기, append, 원자적 재작성
├── models.py      # 모델 계층: dataclass(Transaction, Budget, ...)와 입력 파서
├── decorators.py  # 공통 관심사: handle_errors, log_execution, timed
└── errors.py      # 예외 계층(원인 + 힌트 + 종료 코드)
samples/
└── import_example.csv
```

의존 방향은 `cli → services → storage → models` 한 방향입니다. 각 계층은 아래 계층만 알고 있습니다.

### 설계 포인트

- **제너레이터 스트리밍**: `JsonlFile.stream()`이 파일을 한 줄씩 읽어 `yield` 합니다.
  `list --limit N`은 `heapq.nlargest(N, stream)`으로 상위 N개만 메모리에 유지하므로, 파일이 커져도 메모리 사용량은 N에 비례합니다.
  JSONL은 등록 순서로 쌓이고 날짜 순이 아니므로, 파일을 뒤에서부터 읽는 대신 전체를 한 번 훑으며 상위 N개를 고릅니다.
  `update`/`delete`도 원본을 스트리밍으로 읽으면서 임시 파일에 바로 씁니다.
- **데코레이터**: `@handle_errors`는 예외를 메시지와 종료 코드로 바꾸고, `@log_execution`/`@timed`는 모든 명령 핸들러의 시작/종료와 실행 시간을 `app.log`에 기록합니다.
  명령 코드에는 try/except나 로그 코드가 없습니다.
- **타입 힌트**: `JsonlFile[T]`(Generic), `Callable[P, R]`(ParamSpec)로 데코레이터가 원래 함수 시그니처를 보존하고,
  `TransactionType`(Enum)과 frozen dataclass로 잘못된 값이 계층 사이를 넘나들지 못하게 합니다.
