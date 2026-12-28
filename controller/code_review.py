"""Passive control inventory. No paths from uploads are opened or interpreted."""
import asyncio
import json
from pathlib import Path
import re

from fastapi import HTTPException

LIMIT = 512 * 1024
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ("controller/dialogue_api.py", "controller/grounded_answer.py",
          "controller/log_investigation.py", "frontend/src/api.ts", "tests/test_dialogue.py")
SUFFIX = re.compile(r"(?:\.(?:py|[jt]sx?|json|ya?ml)|(?:^|/)\.env(?:\.[\w-]+)*\.(?:example|template|sample))$", re.I)
# A signal is evidence of syntax only, not of runtime behavior or absence elsewhere.
RULES = (
    ("access", "인증·권한", r"Depends\((?:write_)?owner\)|require_(?:login|role|auth)|check_permission|is_admin|authorize\(",
     "접근 검사 표기", "경로마다 적용 범위가 다를 수 있음", "역할별 허용·거절 테스트 대조"),
    ("logging", "로그 최소화", r"\b(?:log(?:ger|ging)?\.\w+|console\.\w+|print)\s*\(.{0,300}\b(?:email|phone|password|token|secret|authorization|cookie|headers|payload)\b",
     "로그 구문에 보호 필드 이름 포함", "식별 정보가 로그에 남을 가능성", "필드 허용 목록과 출력 직전 마스킹 확인"),
    ("mask", "개인정보 마스킹", r"\b(?:redact\w*|sanitize\w*|mask\w*)\(",
     "정제 함수 표기", "일부 출력 경로에만 적용될 수 있음", "로그·저장·모델 전송 직전 검사"),
    ("config", "비밀 설정", r"""(?:password|api[_-]?key|secret|access[_-]?token)["']?\s*[:=]\s*["']?(?![\s$'"{])[\w./+-]{4}""",
     "비밀 설정의 직접 할당 후보 [가림]", "예시 값과 실제 설정 혼동 가능", "실값 여부 확인 후 전용 저장소 참조"),
    ("debug", "디버그 설정", r"""debug["']?\s*[:=]\s*(?:true|1)\b""",
     "디버그 활성 표기", "진단 정보 표시 가능", "운영 설정에서 비활성 확인"),
    ("defaults", "보안 기본값", r"""(?:secure|httponly|verify|check_hostname|csrf)["']?\s*[:=]\s*(?:false|0)\b""",
     "보호 옵션 비활성 표기", "기본 보호가 설정에 의존", "환경별 기본값과 예외 범위 확인"),
    ("input", "입력 검증", r"\b(?:Field|validate\w*|fullmatch|model_validate|safeParse)\(",
     "입력 제약 표기", "일부 입력은 별도 제약 필요", "크기·자료형·허용값 경계 검사"),
    ("error", "오류 메시지", r"traceback\.|(?:detail|message|return|response).{0,120}(?:str\((?:exc|err|error|e)\)|\.stack\b)",
     "오류 상세 참조", "내부 정보 표시 가능", "공개 오류 코드와 내부 진단 분리"),
    ("deps", "의존성 관리", r"""["']?(?:devDependencies|dependencies|overrides|lockfileVersion|requires-python)["']?\s*[:=]""",
     "의존성 선언", "버전 고정 여부 별도 확인 필요", "잠금 파일과 빌드 버전 대조"),
    ("tests", "보안 회귀", r"(?:def test_|(?:test|it)\().{0,150}(?:auth|permission|access|csrf|privac|redact|sanit|mask|token|secret|role)",
     "보안 테스트 정의 후보", "테스트 존재만으로 통과 여부 판단 불가", "등록된 회귀 결과 확인"),
)
PRIORITY = ("config", "logging", "error", "defaults", "debug")
PATTERNS = [(key, label, re.compile(pattern, re.I), fact, impact, action)
            for key, label, pattern, fact, impact, action in RULES]


def safe_name(value):
    if (not isinstance(value, str) or len(value) > 180 or not SUFFIX.search(value)
            or not all(re.fullmatch(r"[\w. -]{1,80}", part) and part.strip(" .")
                       for part in value.split("/"))):
        raise ValueError
    # A path is a local label, never a model input. Hide likely opaque identifiers.
    return re.sub(r"(?i)(?:sk[-_]|ghp_|token[-_=]|secret[-_=])[\w-]+|[A-Za-z0-9_-]{32,}", "[가림]", value)


def lines(files, diff):
    for file in files:
        if not isinstance(file, dict) or set(file) != {"path", "text"} or not isinstance(file["text"], str):
            raise ValueError
        name = safe_name(file["path"])
        for n, text in enumerate(file["text"].splitlines(), 1):
            yield name, n, text
    name = None
    remaining = 0
    for line in diff.splitlines():
        if remaining:
            if line.startswith((" ", "+")):
                if line.startswith("+"):
                    yield name, n, line[1:]
                remaining -= 1
                n += 1
            elif not line.startswith(("-", "\\")):
                raise ValueError
        elif line.startswith("diff --git "):
            name = None
        elif line.startswith("+++ "):
            path = line[4:].split("\t")[0]
            name = None if path == "/dev/null" else safe_name(path.removeprefix("b/"))
        elif line.startswith("@@"):
            match = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            if not match:
                raise ValueError
            n, remaining = int(match[1]), int(match[2] or 1)
            if remaining and (not name or not 1 <= n <= 10000000):
                raise ValueError
        elif line.startswith("+"):
            raise ValueError
    if remaining:
        raise ValueError


def inspect(files, diff=""):
    if not isinstance(files, list) or len(files) > 30 or not isinstance(diff, str):
        raise ValueError
    found, seen, paths = [], set(), set()
    total = 0
    for name, line, text in lines(files, diff):
        paths.add(name)
        total += 1
        if len(paths) > 30 or total > 20000 or len(text) > 4096 or "\x00" in text:
            raise ValueError
        if text.lstrip().startswith(("#", "//")):
            continue
        for key, label, pattern, fact, impact, action in PATTERNS:
            match = pattern.search(text)
            if match and key == "config" and name.lower().endswith((".py", ".js", ".jsx", ".ts", ".tsx")):
                # An identifier or a type annotation is not a literal setting.
                if not re.search(r"""[:=]\s*['"]""", match.group()):
                    continue
            if match:
                seen.add(key)
                if len(found) >= 300:
                    raise ValueError
                found.append(dict(key=key, label=label, path=name, line=line, fact=fact,
                                  impact=impact, action=action, manual=True,
                                  level="잠재적 검토 항목" if key in PRIORITY else "표기 확인"))
    if not total:
        raise ValueError
    found.sort(key=lambda row: PRIORITY.index(row["key"]) if row["key"] in PRIORITY else len(PRIORITY))
    return dict(files=len(paths), lines=total, findings=found,
                unknown=[label for key, label, *_ in RULES if key not in seen])


async def upload(request):
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "JSON_ONLY")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > LIMIT:
            raise HTTPException(413, "REVIEW_SIZE")
        raw.extend(chunk)
    try:
        data = json.loads(raw.decode())
        if not isinstance(data, dict) or set(data) != {"files", "diff"}:
            raise ValueError
        return await asyncio.to_thread(inspect, **data)
    except (ValueError, RecursionError, TypeError):
        raise HTTPException(422, "INVALID_REVIEW") from None


def sample():
    try:
        files = []
        for label in SAMPLE:
            file = ROOT / label
            if not file.is_file():
                continue
            if file.resolve() != file.absolute() or file.stat().st_size > LIMIT:
                raise ValueError
            files.append(dict(path=label, text=file.read_text("utf-8")))
        return inspect(files)
    except (OSError, ValueError):
        raise HTTPException(409, "SAMPLE_UNAVAILABLE") from None
