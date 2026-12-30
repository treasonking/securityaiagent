"""Evidence obligations supplement a bounded read plan. They grant no new authority."""
import re

from controller.network import tools as monitoring


def requirements(question, scope):
    needed = []
    combined = re.search(r"종합|전체\s*분석|통합\s*(?:분석|평가)|모의훈련.*전반", question)
    compare = re.search(r"수정\s*전후|수정\s*전과|이전 평가.*비교|평가.*차이", question)
    if compare:
        needed += ["compare_assessments", "get_assessment_evidence"]
    elif combined or re.search(r"평가.*코드|코드.*평가", question):
        needed.append("get_assessment_detail")
    if combined or re.search(r"방어\s*로그|연관\s*경보|해당 사건.*관측", question):
        needed.append("correlate_saved_observations")
    if re.search(r"코드\s*검토|검토한\s*코드", question):
        needed.append("get_security_review_summary")
    if scope.runs and re.search(r"판단\s*근거|증거|근거를|근거가|빠진\s*자료", question):
        needed.append("get_assessment_evidence")
    if scope.monitoring and re.search(r"(?:이|선택한)\s*경보", question):
        needed.append("list_monitoring_alerts")
    return list(dict.fromkeys(needed))


def provenance(name, scope):
    if name == "get_local_network_summary":
        return "local", "이 PC의 운영체제 카운터 · 관측 로그와 별도"
    if name in monitoring.NAMES:
        return "monitoring", ("선택한 모니터링 경보" if name == "list_monitoring_alerts" and scope.monitoring else
                              "등록한 자산과 로그 출처의 저장 관측 집계")
    if name == "correlate_saved_observations":
        return "assessment+log", "평가 A · 선택 로그 · 지정 시간 구간"
    if name == "list_assessments":
        return "catalogue", "저장된 평가 목록 집계"
    if name in ("get_security_review_summary", "get_regression_results"):
        return ("code", "선택한 코드의 정적 표기") if name == "get_security_review_summary" else (
            "regression", "등록한 자체 테스트 결과")
    if name in ("get_alert_detail", "get_investigation_notes", "list_network_alerts"):
        return "log", "선택한 로그" if scope.analysis else "현재 사용자의 분석 이력"
    return "assessment", ("선택한 평가 A·B" if len(scope.runs) == 2 else
                          "선택한 평가 A" if scope.runs else "평가 미선택")


def conflicts(prose, cited):
    """Conservative exclusions. Do not infer semantic correctness from accepted references."""
    facts = " ".join(cited.values())
    for label, clause in re.findall(r"평가\s*([AB])([^.!?AB]*)", prose):
        if "평가 " + label not in facts:
            return True
        if "평가 " + label + " · BLOCKED_BY_ACCESS_CONTROL" in facts and re.search(
                r"교차.{0,12}(?:허용되|허용됐|가능했|성공했)|취약점이 발견", clause):
            return True
        if "평가 " + label + " · VULNERABLE" in facts and re.search(
                r"교차.{0,12}(?:거절됐|차단되었|차단됐|차단된|차단되었습니다)", clause):
            return True
    if re.search(r"(연관|방어).{0,8}경보.{0,6}(발생했|확인됐|관측됐)", prose):
        return not (re.search(r"연관 경보 [1-9]\d*건", cited.get("correlate_saved_observations", ""))
                    or re.search(r"경보 [1-9]\d*건|선택 경보", cited.get("list_monitoring_alerts", "")))
    return bool(re.search(r"탐지.{0,4}실패(?:했|입니다)|(?:시스템|서비스|사이트) 전체.{0,10}안전(?:합|하|해)", prose))
