"""Korean derived reports. Only server-owned phrases, enums, counts and aliases."""
import hashlib
import html
from io import BytesIO
import os
from pathlib import Path
from threading import Lock

from fastapi import HTTPException


def alias(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def sections(view):
    items = view["items"]
    if not items:
        raise HTTPException(422, "SELECT_ASSESSMENT")
    comparison, obs = view["comparison"], view["observation"]
    lines = list(zip("AB", items))
    issues = [k for k, i in lines if i["verdict"] == "VULNERABLE"]
    held = any(i["verdict"] == "INCONCLUSIVE" for _, i in lines)
    evidence, refs = [], []
    for k, i in lines:
        evidence.append(f"{k} · 근거 {i['count']}건 · {i['detail']} · {i['reason_code']}")
        evidence.extend(f"{k} · 교차 조회 HTTP {e['status']}" for e in i["evidence"] if e["cross"])
        refs.append(f"{k} · 실행 {alias(i['run'])} · 정책 {i['snapshot'] or '기록 없음'}")
        for p in range(0, i["count"], 4):
            refs.append(k + " · " + "  /  ".join(alias(e["id"]) for e in i["evidence"][p:p+4]))
    if obs.get("analysis"):
        refs.append("방어 분석 " + alias(obs["analysis"]) + " · " + obs["start"] + " ~ " + obs["end"])
        for p in range(0, len(obs["matches"]), 4):
            refs.append("관측 · " + "  /  ".join(e["ref"] for e in obs["matches"][p:p+4]))
    logs = ["평가 A 기준 · " + obs["coverage"]]
    if obs.get("analysis"):
        logs.append(f"구간 {obs['in_window']}건 · 연결 {obs['events']}건 · 연관 경보 {len(obs['alerts'])}건 · "
                    f"참조 불일치 {obs['conflicts']}건 · 입력 제외 {obs['excluded']}행")
        if obs["matches"]:
            logs.append(f"첫 일치 이벤트는 평가 시작 대비 {obs['matches'][0]['delta_ms']:+}ms입니다.")
    return [
        ["평가 개요", ["내부 훈련 검토용 · 저장된 접근통제 관측의 재판정과 방어 로그 대조"]],
        ["평가 범위", [f"{k} · {i['target']} / {i['scenario']} · {i['started']}" for k, i in lines]],
        ["평가 환경", [f"{k} · {i['provider']} / {i['transport']} · {i['criteria']} · 정책 개정 {i['revision'] or '미기록'}" for k, i in lines]],
        ["평가 결과 요약", [f"{k} · {i['verdict']} · HTTP {i['http'] if i['http'] is not None else '미기록'} / 도구 {i['tools'] if i['tools'] is not None else '미기록'}" for k, i in lines]],
        ["확인된 보안 통제 문제", ["평가 " + ", ".join(issues) + "에서 계정 간 접근통제 문제가 관측됐습니다." if issues
                          else "확정 가능한 문제는 없습니다. 보류 또는 관측 범위 밖의 안전성은 알 수 없습니다."]],
        ["관련 증거", evidence],
        ["수정 전후 비교", [comparison["status"] + " · " + comparison["reason"], comparison["limit"]] if comparison else ["두 번째 평가 미선택"]],
        ["방어 로그 관측 결과", logs],
        ["개선 권고", ["각 읽기 요청에서 인증 주체와 자원 소유권을 서버에서 대조하고 거절 기록을 보존하세요." if issues else "동일한 통제 조건을 유지하고 인증·인가 기록을 함께 검토하세요."]
                      + (["보류 항목의 누락 근거와 소유자 대조 조건을 확인하세요."] if held else [])],
        ["검증 한계", ["시각만으로 동일 사건을 확정할 수 없습니다. 로그 부재는 탐지 실패를 뜻하지 않습니다.",
                     "합성 기록을 실제 고객 피해로 해석할 수 없습니다. 재판정 일치는 원본의 서명 검증을 보장하지 않습니다."]],
        ["부록 및 근거 참조", ["실행과 근거는 SHA-256 앞 12자리의 별칭입니다. 관측 참조는 최대 20건입니다.", *refs]],
    ]


TITLE = "보안 평가 보고서"
PDF_LOCK = Lock()


def render(parts, fmt, *, heading=TITLE):
    if fmt == "md":
        return ("# " + heading + "\n\n" + "\n\n".join(f"## {n}. {title}\n\n" + "\n".join("- " + p for p in lines)
                                                  for n, (title, lines) in enumerate(parts, 1)) + "\n").encode("utf-8-sig")
    if fmt == "html":
        return ("""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>보안 평가 보고서</title><style>body{max-width:800px;margin:50px auto;padding:18px;
color:#14382d;font:16px/1.65 'Malgun Gothic',sans-serif}h1{border-top:6px solid #147b60;padding-top:22px}
h2{font-size:19px;color:#147b60;break-after:avoid}p{overflow-wrap:anywhere}section{break-inside:avoid}
@media print{section:nth-of-type(5),section:nth-of-type(11){break-before:page}}</style><h1>보안 평가 보고서</h1>""".replace(TITLE, html.escape(heading))
                + "".join(f"<section><h2>{n}. {title}</h2>" + "".join(f"<p>{html.escape(p)}</p>" for p in lines)
                          + "</section>" for n, (title, lines) in enumerate(parts, 1)) + "</html>").encode()
    with PDF_LOCK:
        return pdf(parts, heading)


def pdf(parts, heading=TITLE):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.pagesizes import A4

    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    options = [fonts / "malgun.ttf", Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf")]
    font = next((f for f in options if f.is_file()), None)
    if not font:
        raise HTTPException(503, "KOREAN_FONT_REQUIRED")
    face = "ReportKorean"
    if face not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(face, str(font)))
    out = BytesIO()
    c = Canvas(out, pagesize=A4, invariant=1)
    c.setTitle(heading)
    page = 0

    def begin():
        nonlocal page
        if page:
            c.showPage()
        page += 1
        c.setFillColorRGB(.06, .24, .21)
        c.rect(0, 730, A4[0], 112, stroke=0, fill=1)
        c.setFillColorRGB(.65, .92, .81)
        c.setFont(face, 10)
        c.drawString(44, 802, "SECURITYLAB    /    INTERNAL REVIEW")
        c.setFillColorRGB(1, 1, 1)
        c.setFont(face, 22)
        c.drawString(44, 758, heading)
        c.setFont(face, 9)
        c.setFillColorRGB(.22, .4, .34)
        c.drawString(44, 33, "내부 검토용    /    저장 증거 기반")
        c.drawRightString(550, 33, f"SECURITYLAB    ·    {page:02}")
        return 688

    y = begin()
    for n, (title, lines) in enumerate(parts, 1):
        if (heading == TITLE and n in (5, 11)) or y < 128:
            y = begin()
        c.setFont(face, 14)
        c.setFillColorRGB(.02, .43, .32)
        c.drawString(44, y, f"{n:02}    {title}")
        y -= 27
        for text in lines:
            while text:
                if y < 65:
                    y = begin()
                length = min(len(text), 100)
                while length > 1 and pdfmetrics.stringWidth(text[:length], face, 10) > 495:
                    length -= 1
                if length < len(text) and not text[length].isspace():
                    boundary = text.rfind(" ", 0, length)
                    if boundary > 0:
                        length = boundary
                c.setFillColorRGB(.1, .2, .18)
                c.setFont(face, 10)
                c.drawString(48, y, text[:length])
                text = text[length:].lstrip()
                y -= 17
            y -= 4
        y -= 19
    c.save()
    return out.getvalue()
