"""From the reviewed checkout root only. No input files, pytest arguments or network provider."""
import json
import os
from pathlib import Path
import tempfile

import pytest


CONTROLS = {
    "admin": "operator_resource::test_registry_cannot_expand_operator_authority[admin]",
    "user": "operator_resource::test_worker_rejects_unregistered_step_before_http",
    "mask": "dialogue::test_question_privacy_and_format_checks",
    "logs": "repository::test_sqlite_wal_history_redaction_and_restart_interrupt",
    "preserve": "integrated::test_missing_evidence_stale_review_and_no_write",
    "report": "integrated::test_access_dashboard_and_linked_report",
    "model": "dialogue::test_redact_before_history_and_never_forward_log_instructions",
}


class Results:
    def __init__(self):
        self.rows = {}

    def pytest_runtest_logreport(self, report):
        if report.failed or report.when == "call" or report.skipped:
            self.rows[report.nodeid] = report.outcome

    def summary(self):
        for key, name in CONTROLS.items():
            node = "tests/test_" + name.replace("::", ".py::")
            states = [v for k, v in self.rows.items() if k == node or k.startswith(node + "[")]
            status = "FAIL" if "failed" in states else (
                "PASS" if states and set(states) == {"passed"} else "INCONCLUSIVE")
            yield key, [status, len(states)]


if __name__ == "__main__":
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("OPENAI_MODEL", None)
    if not Path("controller/dialogue_api.py").is_file():
        raise SystemExit("Use the trusted SecurityAI checkout root.")
    with tempfile.TemporaryDirectory() as temp:
        capture = Results()
        code = pytest.main(["--basetemp", str(Path(temp) / "cases"), "-p", "no:cacheprovider",
                            "--tb=no", *["tests/test_" + n.replace("::", ".py::")
                                         for n in CONTROLS.values()]], plugins=[capture])
        print(json.dumps(dict(capture.summary())))
        raise SystemExit(code)
