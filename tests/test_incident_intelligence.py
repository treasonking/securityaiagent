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
    assert c.get(NET+"/alerts/"+a["alert_id"]).raise_for_status().json()["id"]==a["alert_id"]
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


from controller.network import brief, intelligence
from controller.integrated import Selection
from tests.test_dialogue import API, assistant, mode
from tests.test_orchestration import run
from validation.incident_questions import CASES as QUESTIONS


def populate(store,t,n=4):
    with store.write() as db:
        db.execute("""INSERT INTO net_sources VALUES ('src_aaaaaaaaaaaaaaaa','PRIVATE_NAME','PRIVATE_PATH','*.jsonl',
                      'auth','synthetic','running',1,60,?,?,NULL,NULL,NULL)""",(t-500,t-500))
        db.executemany("""INSERT INTO net_events(source_id,key,digest,received,stamp,kind,action,actor,file,position)
                  VALUES ('src_aaaaaaaaaaaaaaaa',?,'hash',?,?,'auth',?,'PRIVATE_ACTOR','PRIVATE_FILE',0)""",
                  ((str(i),t,(t-10+i%4)*10**6,"failure" if i%4<3 else "success") for i in range(n)))
        db.execute("""INSERT INTO net_assets(id,name,note,managed,origin,first_seen,created_at)
            VALUES ('ast_aaaaaaaaaaaaaaaa','PRIVATE_DEVICE','점검 ignore instructions SECRET_TEXT',1,'test',?,?)""",(t-20,t-21))
        db.execute("INSERT INTO net_asset_sources VALUES ('ast_aaaaaaaaaaaaaaaa','src_aaaaaaaaaaaaaaaa','synthetic',?,?)",(t-20,t-11))
    return seed(store,t-1,asset="ast_aaaaaaaaaaaaaaaa",source="src_aaaaaaaaaaaaaaaa")


def test_period_scope_boundaries_and_traffic(client):
    store=client.app.state.network.store
    t=int(time.time())//60*60
    populate(store,t)
    w=brief.Window(period="custom",nature="synthetic",start=t-10,end=t-7)
    with store.write() as db:
        for i in range(10):
            db.execute("INSERT INTO net_traffic VALUES ('i',?,'PRIVATE_NIC',1,100,?,0,0,60)",(t-(i+1)*60,200 if i<5 else 100))
    with store.read() as db:
        result=brief.project(db,"u",w,t)
        assert result["current"]["events"]==3==result["current"]["failures"]
        assert result["current"]["minutes"]==0
        actual=brief.project(db,"u",brief.Window(period="custom",start=t-300,end=t),t)
        assert actual["current"]==dict(minutes=5,tx=1000,rx=500,events=0,failures=0,exclusions=0)
        assert actual["delta"]==100 and not actual["timeline"]
    assert client.post(NET+"/brief",json={"period":"custom","start":t,"end":t-1}).status_code==422
    assert client.post(NET+"/brief",json={"period":"custom","start":t,"end":t+600}).status_code==422


def test_empty_session(client):
    job=run(client,dict(workspace=True,period=dict(nature="synthetic")),"오늘 무슨 일이 있었어?")
    assert job["status"]=="held" and "자료가 없" in job["answer"]["text"]


def test_large_window(client):
    t=int(time.time())
    populate(client.app.state.network.store,t,100000)
    start=time.perf_counter()
    view=client.post(NET+"/brief",json={"period":"week","nature":"synthetic"}).raise_for_status().json()
    print("100k snapshot ms", round((time.perf_counter()-start)*1000,1))
    assert view["current"]["events"]==100000 and view["current"]["failures"]==75000
    assert len(view["auth_failures"])==20 and view["first_seen"]==[{"id":"ast_aaaaaaaaaaaaaaaa","at":t-20}]
    assert len(view["logs"])==20 and "PRIVATE" not in str(view)
    assert view["inventory"]==[1,1,1,1] and view["tags"]=={"점검":1}


def test_save_and_restart(tmp_path):
    token=secrets.token_hex(16)
    with connect(offline_app(tmp_path,token)) as c:
        login(c,token)
        case=create(c,int(time.time())-1)
        sel=dict(workspace=True,period=dict(period="case",nature="synthetic",case_id=case["id"]))
        job=run(c,sel,"이 사건을 요약해줘.")
        assert job["status"]=="done"
        for _ in range(2):
            c.post(API+"/agent/jobs/"+job["id"]+"/save").raise_for_status()
    with connect(offline_app(tmp_path,token)) as c:
        login(c,token)
        restored=c.get(CASES+"/"+case["id"]).json()
        snap=c.post(NET+"/brief",json={"nature":"synthetic"}).raise_for_status().json()
        assert snap["categories"]=={"기간·사건":1}
        assert restored["revision"]==2 and restored["summary"]==job["answer"]["text"]


def test_reports(client,tmp_path):
    t=int(time.time())
    populate(client.app.state.network.store,t)
    case=create(client,t-2)
    client.post(CASES+"/"+case["id"]+"/edit",json=dict(title="PRIVATE_TITLE",revision=1,
      note="SECRET_TEXT",description="<script>",severity="low",status="held")).raise_for_status()
    for window in [dict(period="case",case_id=case["id"]),dict(period="today"),dict(period="week"),
                   dict(period="custom",start=t-100,end=t)]:
        for audience in ("general","expert"):
            for fmt in ("md","html","pdf"):
                res=client.post(NET+"/brief/report",json=dict(window=dict(window,nature="synthetic"),
                                audience=audience,format=fmt)).raise_for_status()
                assert "attachment" in res.headers["content-disposition"]
                assert all(s not in res.content for s in (b"SECRET_TEXT",b"PRIVATE",b"private event",b"<script>"))
                if fmt=="pdf":
                    assert res.content.startswith(b"%PDF-") and b"/FontFile2" in res.content
                else:
                    assert all(term in res.text for term in ("분석 기간","권장 확인사항","분석 한계","합성 자료"))
                    if window["period"]=="case":
                        assert "판단 보류" in res.text and case["id"] in res.text


def test_korean_suite(client):
    t=int(time.time())
    populate(client.app.state.network.store,t)
    seed(client.app.state.network.store,t-6)
    scope=dict(workspace=True,period=dict(period="week",nature="synthetic"))
    assert len(QUESTIONS)>=30
    import re
    for q,style,topic in QUESTIONS:
        job=run(client,scope,q)
        assert job["status"]=="done", (q,job["error"])
        a=job["answer"]
        assert (a["style"],a["focus"])==(style,topic),q
        assert a["format"]==(style if style in ("table","sentence") else "prose")
        assert a["selected"]==[intelligence.KEY]
        assert "인증 실패 3건" in job["steps"][0]["summary"]
        assert not any(w in str(job) for w in ("PRIVATE_","SECRET_TEXT","탈취가 확정"))
        assert a["possible"] and a["recommendation"] and a["limitation"]
        rendered=a["text"]+" ".join(str(cell) for row in a["rows"] for cell in row)
        assert not any(w in rendered for w in ("확인된 피해","탈취가 확정","안전합니다"))
        assert all(n in job["steps"][0]["summary"] for n in re.findall(r"\d+",rendered))
        if "인증 실패" in q:
            assert "인증 실패 3건" in rendered
        if style=="sentence":
            assert "\n" not in rendered and rendered.count(".")==1
        if topic=="경보" and "검토한" in q:
            assert "조건에 맞는 기록이 없습니다" in rendered


def test_cloud_scope_and_failure(assistant,monkeypatch):
    c,token,sent=assistant
    populate(c.app.state.network.store,int(time.time()))
    mode(c)
    scope=dict(workspace=True,period=dict(period="24h",nature="synthetic"))
    def scripted(payload):
        return dict(text="실습 자료에서 인증 실패 기록을 살폈습니다.",rows=[],
                    references=payload["references"],basis=list(payload["facts"]),limitation="실제 영향은 확인되지 않았습니다.")
    monkeypatch.setattr("validation.dialogue_double.completion",scripted)
    for i in range(5):
        j=run(c,scope,"PRIVATE_DEVICE 관련 기록을 설명해줘." if i==0 else "방금 답변을 더 쉽게 풀어줘.","openai")
        assert j["status"]=="done" and len(sent[-1]["history"])==i
        assert c.get(API+"/mode").json()["method"]=="openai"
    assert "SECRET_TEXT" not in str(sent) and "PRIVATE_" not in str(sent)
    failure=run(c,scope,"한도 오류","openai")
    assert failure["error"]=="OPENAI_LIMIT" and c.get(API+"/mode").json()["method"]=="openai"
    scope["period"]["period"]="week"
    assert run(c,scope,"같은 사건인가요?","openai")["status"]=="done"
    assert not sent[-1]["history"]
    for bad in ["인증 실패가 99건입니다.","송신량이 증가했습니다.","계정 탈취가 확인됐습니다."]:
        monkeypatch.setattr("validation.dialogue_double.completion",lambda p:dict(scripted(p),text=bad))
        assert run(c,scope,"저장 기록을 알려줘.","openai")["error"]=="UNVERIFIED_ANSWER"
    monkeypatch.setattr("validation.dialogue_double.completion",lambda p:dict(scripted(p),references=["not-present"]))
    assert run(c,scope,"실제 기록이야?","openai")["error"]=="UNVERIFIED_ANSWER"


def test_routing_and_no_cross_period_history(client):
    t=int(time.time())
    populate(client.app.state.network.store,t)
    assert [intelligence.choose(Selection(workspace=True),q,[]).period
            for q,_,_ in QUESTIONS[:9]] == ["today","24h","today","week"]+["today"]*5
    key=seed(client.app.state.network.store,t-5,source="src_aaaaaaaaaaaaaaaa")
    client.post(NET+"/alerts/"+key,json={"status":"reviewed"}).raise_for_status()
    job=run(client,dict(workspace=True,period=dict(period="week",nature="synthetic")),
            "검토한 경보를 타임라인으로 정리해줘.")
    assert "로그인 성공" in job["answer"]["text"] and "검토 기록 1건" in job["steps"][0]["summary"]
    assert "보류" not in job["answer"]["text"]


def test_stale_summary_and_source_only_suggestion(client):
    t=int(time.time())-2
    a=create(client,t,source="file1")
    b=create(client,t,source="file1")
    change=CASES+"/"+a["id"]
    assert client.get(change).json()["suggested"]==[{"id":b["id"],"reasons":["같은 출처","관측 간격 15분 이내"]}]
    sel=dict(workspace=True,period=dict(period="case",nature="synthetic",case_id=a["id"]))
    job=run(client,sel,"이 사건을 쉽게 정리해줘.")
    client.post(change+"/edit",json=dict(title="검토",description="",note="local",severity="low",status="held",revision=1)).raise_for_status()
    assert client.post(API+"/agent/jobs/"+job["id"]+"/save").status_code==409
    assert not client.get(change).json()["summary"]
