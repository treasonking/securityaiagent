"""Exercise the actual installer against a disposable Windows shortcut and synthetic history."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time
import zipfile

from scripts import update_desktop as updater
from controller.repository import Repository
from controller.offline_logs import analyze, ROOT

PREVIOUS = "4a3166c5f7297571d7ffd61faf74085ffcb011a6"
# Start one installed release on the installed history, act through its own API, and stop it.
SESSION = """
import json, sys, secrets, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts.serve_offline_logs import offline_app, HOST, ORIGIN
from fastapi.testclient import TestClient
home, logs, step = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
token, net = secrets.token_hex(16), "/api/offline-logs/network"
with TestClient(offline_app(home, token), base_url=ORIGIN, client=(HOST, 5123), headers={"origin": ORIGIN}) as c:
    c.headers["X-CSRF-Token"] = c.post("/api/session", json={"access_token": token}).raise_for_status().json()["csrf_token"]
    assert len(c.get("/api/offline-logs").raise_for_status().json()["items"]) == 1
    if step == "old":
        assert "network" not in c.get("/api/config").json()["offline_logs"] and c.get(net + "/overview").status_code == 404
        raise SystemExit
    if step == "first":
        assert c.get(net + "/assets").raise_for_status().json()["total"] == 0
        c.post(net + "/assets", json=dict(name="desk", ip="192.168.50.10", mac="02:00:00:00:00:10", note="kept")).raise_for_status()
        c.post(net + "/sources", json=dict(name="leases", folder=logs, pattern="dhcp.log", kind="zeek", nature="synthetic")).raise_for_status()
    wanted = 1 if step == "first" else 2
    for _ in range(60):
        source = c.get(net + "/sources").raise_for_status().json()["items"][0]
        if source["events"] >= wanted:
            break
        time.sleep(.5)
    assert (source["events"], source["duplicates"], source["excluded"], source["state"]) == (wanted, 0, 0, "running"), source
    rows = {r["name"]: r for r in c.get(net + "/assets").json()["items"]}
    assert rows["desk"]["note"] == "kept" and len(rows) == 1 + wanted
    observed=c.get(net + "/alerts?type=new_asset").json()
    assert observed["total"] == wanted
    if step == "first":
        case=c.post(net+"/cases",json={"alert_id":observed["items"][0]["id"]}).raise_for_status().json()
        c.post(net+"/cases/"+case["id"]+"/edit",json=dict(title="trial",description="",note="kept note",status="check",severity="low",revision=1)).raise_for_status()
    else:
        records=c.get(net+"/cases").raise_for_status().json()
        assert len(records)==1 and records[0]["status"]=="check"
        case=c.get(net+"/cases/"+records[0]["id"]).raise_for_status().json()
        assert case["note"]=="kept note" and len(case["history"])==2
"""


def content(database):
    """Every row the previous version stored, except session and version bookkeeping."""
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'net_%' "
                                          "AND name NOT IN ('schema_version','controller_sessions') AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: db.execute(f"SELECT * FROM {name}").fetchall() for name in names}


def lease(folder, number):
    with open(folder / "dhcp.log", "a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps({"ts": time.time(), "mac": f"02:00:00:00:01:{number:02x}", "assigned_addr": f"192.168.50.{number}", "host_name": f"new-{number}"}) + "\n")


LIFECYCLE = """
import sys, time, httpx
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts import serve_offline_logs as api
from scripts.desktop_offline_logs import LocalServer
api.PORT = int(sys.argv[2])
origin = f"http://127.0.0.1:{api.PORT}"
home = Path(sys.argv[1])
for i in range(2):
    service = LocalServer(home)
    service.start()
    try:
        for _ in range(300):
            if service.ready or service.error:
                break
            time.sleep(.05)
        assert service.ready, service.error
        duplicate = LocalServer(home)
        duplicate.start()
        duplicate.join(5)
        assert not duplicate.is_alive() and str(api.PORT) in duplicate.error
        with httpx.Client(base_url=origin, headers={"Origin":origin}, trust_env=False) as c:
            assert c.get("/api/health").raise_for_status().json()["status"]=="ok"
            assert c.get("/api/offline-logs").status_code == 401
            c.post("/api/session",json={"access_token":service.token}).raise_for_status()
            assert c.get("/api/config").json()["offline_logs"]["network"]
            assert len(c.get("/api/offline-logs").raise_for_status().json()["items"])==1
            cases = "/api/offline-logs/network/cases"
            key = c.get(cases).raise_for_status().json()[0]["id"]
            assert c.get(cases+"/"+key).raise_for_status().json()["note"]=="kept note"
            assert c.get("/").status_code==200
    finally:
        service.stop()
        service.join(20)
    assert not service.is_alive()
print("PASS loopback startup, duplicate, authentication, history, incident, stop, restart")
"""


def verify(home, commit, wheels, archive=None):
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    link = home / updater.LINK
    release = home / "releases" / PREVIOUS[:12]
    release.parent.mkdir()
    updater.stage(release, PREVIOUS, wheels)
    stub = shell.CreateShortcut(str(link))
    stub.TargetPath = str(release / ".venv/Scripts/pythonw.exe")
    stub.WorkingDirectory = str(release)
    stub.Arguments = '-I -X utf8 "' + str(release / "scripts/desktop_offline_logs.py") + '"'
    stub.Save()
    del stub
    database = home / "history.sqlite3"
    repo = Repository(database)
    sample = analyze(repo, "training", ROOT / "samples/exercise.jsonl", "exercise")
    repo.save_agent_result("training", "prior", {"method": "records", "status": "done"})
    repo.save_log_note("training", (sample["analysis_id"], "alerts", 1), 1, lambda page: ("note-1", {"text": "kept"}))
    with repo._connect() as db:
        assert db.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 5
        # The desktop application signs in as this owner.
        db.execute("UPDATE log_analyses SET owner_id='local-user'")
    digest = updater.identity(database)
    profile = home / "investigation.dpapi"
    from scripts.desktop_openai import configure, load_model
    dummy = "sk-" + secrets.token_hex(28)
    configure(home, "gpt-4.1-mini", dummy)
    models = home / "models.json"
    models.write_text(json.dumps(["gpt-5.4-mini"]))
    configured = updater.identity(models)
    prior = updater.identity(profile)
    version = updater.identity(link)
    updater.deploy(home, link, commit, release.name)
    assert version == updater.identity(link)
    with updater.updating(home):
        try:
            with updater.updating(home):
                raise AssertionError("second update accepted")
        except OSError:
            pass
    updater.deploy(home, link, commit, release.name, apply=True, wheels=wheels)
    active = Path(shell.CreateShortcut(str(link)).WorkingDirectory)
    assert (active / "release.sha").read_text() == commit
    assert digest == updater.identity(database) and prior == updater.identity(profile)
    snapshot = next((home / "backups").rglob("history.sqlite3"))
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT analysis_id FROM log_analyses").fetchone()[0] == sample["analysis_id"]
        assert db.execute("SELECT id FROM agent_results").fetchone()[0] == "prior"
    restored = home / "restored"
    restored.mkdir()
    updater.backup(snapshot, restored / "history.sqlite3")
    import shutil
    for original in (models, profile):
        shutil.copyfile(snapshot.parent / original.name, restored / original.name)
        assert updater.identity(restored / original.name)==updater.identity(original)
    assert load_model(restored).read_key()==dummy and load_model(restored).candidates==("gpt-5.4-mini",)
    assert content(restored / "history.sqlite3")==content(database)
    installed = updater.identity(link)
    logs = home / "synthetic-logs"
    logs.mkdir()
    lease(logs, 60)

    def use(folder, step):
        updater.command(folder / ".venv/Scripts/python.exe", "-I", "-B", "-c", SESSION, home, logs, step, cwd=folder)

    saved = content(database)
    assert saved["log_notes"] and saved["agent_results"] and saved["log_analyses"]
    use(active, "first")
    assert content(database) == saved
    with closing(sqlite3.connect(database)) as db:
        assert [r[0] for r in db.execute("SELECT version FROM schema_version WHERE version>=6 ORDER BY version")] == [6, 7]
    digest = updater.identity(database)

    def failure():
        raise RuntimeError("injected post-switch failure")

    try:
        updater.deploy(home, link, None, active.name, apply=True, rollback=release.name, check=failure)
    except RuntimeError as exc:
        assert str(exc) == "injected post-switch failure"
    else:
        raise AssertionError("failed switch accepted")
    assert updater.identity(link) == installed
    updater.verify_link(shell, link, active)
    updater.deploy(home, link, None, active.name, apply=True, rollback=release.name)
    updater.verify_link(shell, link, release)
    assert digest == updater.identity(database) and prior == updater.identity(profile)
    # The previous version still opens the upgraded history, and the new one continues after it.
    use(release, "old")
    lease(logs, 61)
    updater.deploy(home, link, None, release.name, apply=True, rollback=active.name)
    updater.verify_link(shell, link, active)
    use(active, "again")
    assert content(database) == saved and prior == updater.identity(profile)
    def lifecycle(folder):
        updater.command(folder / ".venv/Scripts/python.exe", "-I", "-B", "-c", LIFECYCLE, home, str(updater.GUARD[1]), cwd=folder)
    lifecycle(active)
    assert updater.identity(models)==configured and load_model(home).read_key()==dummy
    assert content(database)==saved
    if archive:
        from scripts.build_rc1 import package
        package(active, wheels, archive)
        tree = home / "extracted"
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None
            z.extractall(tree)
        import sys
        updater.command(sys.executable, "-I", "-X", "utf8", "scripts/preview_rc1.py", "--prepare", cwd=tree)
        lifecycle(tree)
        assert content(database)==saved
        print("PASS ZIP verification, offline install and settings restoration")
    print("PASS monitoring schema 5 to 6 to 7, preserved incident and changes, existing rows and notes, asset note, log position, older version on the upgraded history")
    print("PASS isolated install, preview, lock, restore and health, failed swap recovery, rollback, history and profile")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheels", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--guard-port", type=int, default=updater.GUARD[1],
                        help="Use a spare port when the real desktop application is running. Only this disposable copy is updated.")
    args = parser.parse_args()
    updater.GUARD = updater.GUARD[0], args.guard_port
    with tempfile.TemporaryDirectory(prefix="sai-") as temp:
        verify(Path(temp), args.commit, args.wheels.resolve() if args.wheels else None, args.archive.resolve() if args.archive else None)
