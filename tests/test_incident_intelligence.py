"""Isolated desktop history, fixed synthetic observations, no external services."""
import secrets
import time
import pytest
from controller.network import alerts
from scripts.serve_offline_logs import offline_app
from tests.test_dialogue import connect, login

NET = "/api/offline-logs/network"
CASES = NET + "/cases"


def seed(store, now, kind="auth_success", asset=None, source=None, nature="synthetic"):
    with store.write() as db:
        return alerts.raise_alert(db, kind, secrets.token_hex(4), "s", now-1, now, now,
                                  observed="private subject", criteria="관측", plain="저장 경보",
                                  evidence=[dict(event=11, at=now, text="private event")],
                                  asset=asset, source=source, nature=nature)


@pytest.fixture
def client(tmp_path):
    token=secrets.token_hex(16)
    with connect(offline_app(tmp_path,token)) as c:
        assert c.get(CASES).status_code == 401
        login(c,token)
        yield c


def create(c,t,**kw):
    key=seed(c.app.state.network.store,t,**kw)
    return c.post(CASES,json={"alert_id":key}).raise_for_status().json()


def test_lifecycle(client):
    c=client
    now=int(time.time())
    a=create(c,now,asset="a")
    path=CASES+"/"+a["id"]
    b=create(c,now+60,asset="a")
    c1=create(c,now,asset="other")
    create(c,now+3600,asset="a")
    other=create(c,now,asset="a",nature="actual")
    assert [x["id"] for x in c.get(path).json()["suggested"]]==[b["id"]]
    assert c.post(CASES,json=dict(alert_id=a["alert_id"])).json()["id"]==a["id"]
    assert c.post(CASES,json=dict(alert_id=a["alert_id"]),headers={"X-CSRF-Token":"bad"}).status_code==403
    attrs=dict(title="검토 기록",description="문의",severity="high",note="local-only",revision=1,status="check")
    assert c.post(path+"/edit",json=attrs).json()["status"]=="check"
    assert c.post(path+"/edit",json=attrs).status_code==409
    assert c.post(path+"/link",json=dict(other=other["id"],revision=2,linked=True)).status_code==422
    for rev,link in enumerate((True,False),2):
        view=c.post(path+"/link",json=dict(other=b["id"],revision=rev,linked=link)).raise_for_status().json()
        assert view["linked"]==([b["id"]] if link else [])
        assert c.get(CASES+"/"+b["id"]).json()["linked"]==([a["id"]] if link else [])
    assert len(view["history"])==4 and view["note"]=="local-only"
    assert c1["id"] not in view["linked"] and view["proof"]["events"][0]["event"]==11
