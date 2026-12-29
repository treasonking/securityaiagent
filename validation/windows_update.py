"""Exercise the actual installer against a disposable Windows shortcut and synthetic history."""
import argparse
from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
import tempfile

from scripts import update_desktop as updater
from controller.repository import Repository
from controller.offline_logs import analyze, ROOT

PREVIOUS = "5680e7f4cd80c89a6178cde603124df9a73531f8"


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
    with repo._connect() as db:
        db.execute("DROP TABLE lab_imports")
        db.execute("DELETE FROM schema_version WHERE version=5")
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
    print("PASS isolated install, preview, lock, restore and health, failed swap recovery, rollback, history and profile")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheels", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sai-") as temp:
        verify(Path(temp), args.commit, args.wheels.resolve() if args.wheels else None)
