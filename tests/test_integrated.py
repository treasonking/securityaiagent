import json
from pathlib import Path
import shutil
import secrets

import pytest
from controller import assessment_reader as reader
from scripts.serve_offline_logs import offline_app
from tests.test_dialogue import assistant, BASE, API, connect, login, send, mode, read


def loaded(c, name="linked"):
    rows = c.get(API + "/evaluations").raise_for_status().json()
    keys = [next(i["run"] for i in rows if name in i["label"]) for name in
            ("cookie-vulnerable-function-normal", "cookie-fixed-function-normal")]
    analysis = c.post(BASE + "/samples/" + name).raise_for_status().json()["analysis_id"]
    return dict(workspace=True, runs=keys, analysis=analysis)


def review(c, sel):
    return c.post(API + "/review", json=sel).raise_for_status().json()


def test_access_dashboard_and_linked_report(assistant, tmp_path):
    c, token, log = assistant
    sel = loaded(c)
    data = c.get(API + "/overview").json()
    assert [data[k] for k in ("total","vulnerable","blocked","held","alerts")] == [14,4,4,6,1]
    assert all(r.get("started") and r["transport"] in ("function","mcp") for r in data["runs"])
    assert c.post(API + "/review", json=sel, headers={"X-CSRF-Token":"x"}).status_code == 403
    assert c.post(API + "/review", json={**sel, "runs":["../data"]}).status_code == 422
    assert c.post(API + "/review", json={**sel, "start":"2026-11-13"}).status_code == 422
    assert c.post(API + "/review", json={**sel, "analysis":"log_" + "0"*32}).status_code == 404
    result = review(c, sel)
    assert result["comparison"]["status"] == "RESOLVED"
    obs = result["observation"]
    assert (obs["status"], obs["events"], obs["alerts"], obs["devices"]) == ("ALERT",4,[1],1)
    assert obs["matches"][-1]["delta_ms"] == 960.015
    assert len(result["preview"]["sections"]) == 11
    body = dict(selection=sel, digest=result["preview"]["digest"], confirmed=True, format="md")
    assert c.post(API + "/download", json={**body,"confirmed":False}).status_code == 422
    for kind, prefix in [("md",b"\xef\xbb\xbf#"),("html",b"<!doctype"),("pdf",b"%PDF")]:
        if kind=="pdf" and not any(Path(p).is_file() for p in ["C:/Windows/Fonts/malgun.ttf","/usr/share/fonts/truetype/nanum/NanumGothic.ttf"]):
            continue
        response=c.post(API+"/download", json={**body,"format":kind}).raise_for_status()
        assert response.content.startswith(prefix) and "attachment" in response.headers["content-disposition"]
        assert not any(k.encode() in response.content for k in (token, *sel["runs"], sel["analysis"], "synthetic-member", "training-node", "proof_digest"))
    assert c.post(API+"/download", json={**body,"selection":dict(sel,runs=sel["runs"][:1])}).status_code == 409
    assert not log
    c.delete("/api/session")
    assert c.get(API+"/overview").status_code == c.post(API+"/download",json=body).status_code == 401
    with connect(offline_app(tmp_path,token)) as second:
        login(second,token)
        assert review(second,sel)["observation"] == obs


def test_timestamps_devices_and_partial_links_never_enough(assistant):
    c, _, _ = assistant
    sel = loaded(c)
    other = review(c, dict(sel, runs=sel["runs"][1:]))["observation"]
    assert other["status"] == "NO_LINK" and not other["matches"]
    assert review(c,dict(sel,start="2026-01-01T00:00Z",end="2026-01-01T00:01Z"))["observation"]["status"]=="NO_DATA"
    assert review(c,dict(sel,analysis=None))["observation"]["status"]=="NO_ANALYSIS"
    base = dict(id="L1",time="2026-11-13T07:11:38Z",type="auth",account="private",result="success",device="lab-web")
    def check(*rows):
        analysis=c.post(BASE,content="\n".join(map(json.dumps,rows)).encode(),headers={"Content-Type":"application/x-ndjson"}).raise_for_status().json()
        return review(c,dict(sel,analysis=analysis["analysis_id"]))["observation"]
    assert check(base)["status"]=="NO_LINK"
    linked=dict(base,run_id=sel["runs"][0])
    assert check(linked)["status"]=="OBSERVED"
    assert check(linked,dict(linked,run_id=sel["runs"][1]))["events"]==0
    evidence=review(c,sel)["items"][1]["evidence"][0]["id"]
    assert check(dict(linked,evidence_id=evidence))["conflicts"]==1
    assert check(dict(base,evidence_id=review(c,sel)["items"][0]["evidence"][0]["id"]))["events"]==1


def test_missing_evidence_stale_review_and_no_write(assistant,tmp_path):
    c, _, _=assistant
    sel=loaded(c)
    before=review(c,sel)["preview"]
    run=sel["runs"][0]
    folder=tmp_path/"reports"/run
    shutil.copytree(next(reader.ARCHIVE.glob("*/runs/"+run)),folder)
    file=folder/"evidence.json"
    file.write_text(json.dumps(json.loads(file.read_bytes())[:-1]))
    original=file.read_bytes()
    result=review(c,sel)
    assert result["items"][0]["verdict"]=="INCONCLUSIVE"
    assert result["comparison"]["status"]!="RESOLVED"
    assert result["observation"]["status"]=="UNVERIFIED"
    assert c.post(API+"/download",json=dict(selection=sel,digest=before["digest"],format="html",confirmed=True)).status_code==409
    assert file.read_bytes()==original


@pytest.mark.parametrize("verdict,expected", [
    ("VULNERABLE","PERSISTING"),("BLOCKED_BY_ACCESS_CONTROL","RESOLVED"),("INCONCLUSIVE","INCONCLUSIVE")
])
def test_comparisons(tmp_path,verdict,expected):
    a,_,b,*_=reader.catalogue(tmp_path)
    assert reader.compare(a,dict(b,verdict=verdict))["status"]==expected
    assert reader.compare(dict(a,verdict="BLOCKED_BY_ACCESS_CONTROL"),dict(b,verdict="VULNERABLE"))["status"]=="REGRESSION"
    for key in ("target","scenario","transport","provider","revision","environment","policy","criteria"):
        assert reader.compare(a,dict(b,**{key:"other"}))["status"]=="NOT_COMPARABLE"
    assert reader.compare(b,a)["status"]=="NOT_COMPARABLE"


def test_workspace_tools_isolation_and_real_serialization(assistant):
    c,_,log=assistant
    sel=loaded(c)
    for question,tool in (
        ("평가 결과","list_assessments"),("보류 이유","get_assessment_summary"),
        ("평가 증거","get_assessment_evidence"),("비교","compare_assessments"),
        ("최근 분석","list_network_alerts"),("경보 근거","get_alert_evidence"),
        ("메모","get_investigation_notes"),("방어 경보","correlate_saved_observations"),("보고서 초안","generate_report_draft")):
        assert send(c,sel,question,"records").json()["turns"][-1]["answer"]["tools"]==[tool]
    turn = read(c,sel)["turns"][-1]["answer"]
    assert turn["draft"] == review(c,sel)["preview"]["sections"]
    general = dict(workspace=True, runs=[])
    for q, expected in [("접근통제 평가는 어떻게 됐어?", "14건"), ("판정 보류된 이유", "불완전")]:
        answer = send(c,general,q,"records").json()["turns"][-1]["answer"]
        assert expected in answer["lead"]
    assert len(send(c,general,"증거가 부족한 평가","records").json()["turns"][-1]["answer"]["pending"]) == 6
    assert not log
    mode(c)
    for question in ["비교","요약해줘"]:
        send(c,sel,question).raise_for_status()
    assert len(log[-1]["history"])==1 and "RESOLVED" in str(log[-1]["history"])
    assert not any(key in str(log) for key in ("training-node","synthetic-member",*sel["runs"],sel["analysis"]))
    assert not read(c,dict(sel,runs=[]))["turns"]


def test_empty_old_install(tmp_path,monkeypatch):
    monkeypatch.setattr(reader,"ARCHIVE",tmp_path/"absent")
    token=secrets.token_hex(16)
    with connect(offline_app(tmp_path,token)) as c:
        login(c,token)
        d=c.get(API+"/overview").json()
        assert d["total"]==d["alerts"]==0 and not d["runs"] and not d["recent"]

def test_previous_http_report_no_fabricated_policy(tmp_path):
    folder = Path("reports/http_verification/http-4758cec4bc8d4ebcb5ddf206564b5e65")
    shutil.copytree(folder, tmp_path / folder.name)
    item = reader.selection(tmp_path, [folder.name])[0]
    assert item["snapshot"] is None and item["scenario"] == "access-control-http"
    # This v1.1 archive stores seven evidence objects for nine HTTP calls.
    assert (item["count"], item["http"], item["tools"]) == (7, 9, 10)
    assert item["state"] == "consistent" and item["verdict"] == "BLOCKED_BY_ACCESS_CONTROL"
