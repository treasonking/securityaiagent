"""Exercise the actual installer against a disposable Windows shortcut and synthetic history."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time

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


def verify(home, commit, wheels):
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
    profile.write_bytes(secrets.token_bytes(64))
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
    print("PASS monitoring schema 5 to 6 to 7, preserved incident and changes, existing rows and notes, asset note, log position, older version on the upgraded history")
    print("PASS isolated install, preview, lock, restore and health, failed swap recovery, rollback, history and profile")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheels", type=Path)
    parser.add_argument("--guard-port", type=int, default=updater.GUARD[1],
                        help="Use a spare port when the real desktop application is running. Only this disposable copy is updated.")
    args = parser.parse_args()
    updater.GUARD = updater.GUARD[0], args.guard_port
    with tempfile.TemporaryDirectory(prefix="sai-") as temp:
        verify(Path(temp), args.commit, args.wheels.resolve() if args.wheels else None)
