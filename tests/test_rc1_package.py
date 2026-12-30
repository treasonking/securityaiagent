import hashlib
import json

import pytest

from scripts.build_rc1 import included
from scripts.preview_rc1 import verify


def test_distributable_content(tmp_path):
    for path in ("history.sqlite3","reports/runs/r1/report.json","investigation.dpapi","models.json",
                 ".env.controller","private.log","offline_detection/samples/user.jsonl","controller/private.json"):
        assert not included(path)
    assert included("scripts/desktop_offline_logs.py") and included("offline_detection/samples/normal.jsonl")
    assert included("reports/independent_api_validation_20261113/matrix.json")
    data = b"0"*40
    manifest = {"release.sha": hashlib.sha256(data).hexdigest()}
    (tmp_path / "SHA256.json").write_text(json.dumps(manifest))
    (tmp_path / "release.sha").write_bytes(data)
    assert verify(tmp_path) == manifest
    (tmp_path / "release.sha").write_bytes(b"1"*40)
    with pytest.raises(ValueError):
        verify(tmp_path)
