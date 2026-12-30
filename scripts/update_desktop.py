"""Windows, Python 3.12. Stage a reviewed Git commit, test a DB copy and switch one .lnk."""
import argparse
from contextlib import contextmanager, closing
import hashlib
import io
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / ".securityai/offline-logs"
# The desktop application's own port. Holding it proves that the installed copy is not running.
GUARD = ("127.0.0.1", 8766)
LINK = "SecurityLab - 오프라인 로그 분석.lnk"
FILES = ["common", "config", "controller", "frontend", "offline_detection", "scripts", "target", "verifier",
         "worker", "reports/independent_api_validation_20261113", "reports/agent_live_20261228",
         "requirements-full.lock", "pyproject.toml", "tests/test_dialogue.py", "README.md"]


def command(*args, cwd=ROOT, quiet=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTHON", "VITE_"))}
    return subprocess.run(args, check=True, cwd=cwd, env=env, text=True, encoding="utf-8",
                          errors="replace", stdout=subprocess.PIPE if quiet else None).stdout


def safe(path):
    if path.is_symlink() or path.is_junction() or path.absolute() != path.resolve():
        raise ValueError("Linked paths are unsupported")
    return path


def identity(path):
    safe(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def backup(source, dest):
    if dest.exists():
        raise FileExistsError(dest)
    safe(source)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db, \
            closing(sqlite3.connect(dest)) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Backup check failed")


@contextmanager
def updating(home):
    # Hold the desktop port across the entire switch. Do not stop an existing service.
    with socket.socket() as guard:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        guard.bind(GUARD)
        lock = home / "update.lock"
        with lock.open("x") as handle:
            handle.write(str(os.getpid()))
        try:
            yield
        finally:
            lock.unlink()


def switch(shell, shortcut, directory, previous, check):
    draft = shortcut.with_name(secrets.token_hex(12) + ".lnk")
    shutil.copyfile(shortcut, draft)
    try:
        link = shell.CreateShortcut(str(draft))
        link.TargetPath = str(directory / ".venv/Scripts/pythonw.exe")
        link.Arguments = '-I -X utf8 "' + str(directory / "scripts/desktop_offline_logs.py") + '"'
        link.WorkingDirectory = str(directory)
        link.Save()
        del link
        os.replace(draft, shortcut)
        try:
            verify_link(shell, shortcut, directory)
            check()
        except BaseException:
            shutil.copyfile(previous, draft)
            os.replace(draft, shortcut)
            raise
    finally:
        draft.unlink(missing_ok=True)


def verify_link(shell, shortcut, directory):
    safe(shortcut)
    link = shell.CreateShortcut(str(shortcut))
    if (Path(link.WorkingDirectory) != directory or Path(link.TargetPath) != directory / ".venv/Scripts/pythonw.exe"
            or str(directory / "scripts/desktop_offline_logs.py").lower() not in link.Arguments.lower()):
        raise ValueError("Unexpected shortcut layout")
    for name in [".venv/Scripts/pythonw.exe", ".venv/Scripts/python.exe", "scripts/desktop_offline_logs.py",
                 "frontend/dist/index.html"]:
        if not safe(directory / name).is_file():
            raise ValueError("Incomplete release")


def stage(release, commit, wheels):
    release.mkdir()
    archive = release / "source.zip"
    command("git", "archive", "--format=zip", "--output", archive, commit, "--", *FILES)
    with zipfile.ZipFile(archive) as src:
        for member in src.infolist():
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Linked file")
        src.extractall(release)
    archive.unlink()
    (release / "release.sha").write_text(commit, encoding="ascii")
    command(sys.executable, "-I", "-m", "venv", release / ".venv")
    python = release / ".venv/Scripts/python.exe"
    extra = ["--no-index", "--find-links", wheels] if wheels else []
    command(python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
            *extra, "-r", "requirements-full.lock", cwd=release)
    command(python, "-I", "-m", "pip", "check", cwd=release)
    npm = shutil.which("npm.cmd")
    if not npm:
        raise ValueError("npm missing")
    command(npm, "ci", "--no-audit", "--no-fund", "--prefer-offline", cwd=release / "frontend")
    command(npm, "run", "build", cwd=release / "frontend")


def probe(release, snapshot):
    # Restore into an isolated directory. Never open the live DB with new code.
    with tempfile.TemporaryDirectory() as tmp:
        backup(snapshot, Path(tmp) / "history.sqlite3")
        command(release / ".venv/Scripts/python.exe", "-I", "-B", "-c", """
import sys, secrets
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts.serve_offline_logs import offline_app, HOST, ORIGIN
from fastapi.testclient import TestClient
token = secrets.token_hex(16)
with TestClient(offline_app(Path(sys.argv[1]),token), base_url=ORIGIN, client=(HOST,5123),
                headers={"origin":ORIGIN}) as client:
    client.post("/api/session", json={"access_token":token}).raise_for_status()
    if client.get("/api/health").raise_for_status().json()["status"]!="ok":
        raise ValueError("Health check failed")
    client.get("/").raise_for_status()
""", tmp, cwd=release)


def deploy(home, shortcut, commit, expected, *, apply=False, rollback=None, wheels=None, check=None):
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    safe(home)
    safe(shortcut)
    if not shortcut.is_file():
        raise ValueError("Missing shortcut")
    current = safe(Path(shell.CreateShortcut(str(shortcut)).WorkingDirectory))
    if current.parent != home / "releases":
        raise ValueError("Unexpected release folder")
    verify_link(shell, shortcut, current)
    original = identity(shortcut)
    stamp = current / "release.sha"
    old = stamp.read_text("ascii").strip() if stamp.is_file() else current.name
    if rollback:
        if not re.fullmatch("[a-f0-9]{7,40}(?:-[a-f0-9]{8})?", rollback):
            raise ValueError("Invalid rollback release")
        dest = safe(current.parent / rollback)
        if not dest.is_dir() or dest == current:
            raise ValueError("Invalid rollback destination")
        target = dest.name
    else:
        if not re.fullmatch("[a-f0-9]{40}", commit) or command(
                "git", "rev-parse", "--verify", commit + "^{commit}", quiet=True).strip() != commit:
            raise ValueError("Specify the full reviewed commit")
        target = commit
        dest = current.parent / (commit[:12] + "-" + secrets.token_hex(4))
    print(f"Current release {current.name} ({old}) -> {target}")
    if not rollback:
        changed = []
        archive = subprocess.check_output(["git", "archive", "--format=zip", commit, "--", *FILES], cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(archive)) as src:
            for info in src.infolist():
                if info.is_dir():
                    continue
                present = safe(current / info.filename)
                if not present.is_file() or src.read(info).replace(b"\r\n", b"\n") != present.read_bytes().replace(b"\r\n", b"\n"):
                    changed.append(info.filename)
        print(f"{len(changed)} added or changed files in candidate (other files stay in old release)")
        print("\n".join(changed[:40]))
    if not apply:
        print("Preview only. Stop the server before applying.")
        return
    if current.name != expected:
        raise ValueError("Active release changed")
    if not rollback and old == commit:
        raise ValueError("Already installed")
    if rollback and not (dest / "scripts/desktop_offline_logs.py").is_file():
        raise ValueError("No launcher")
    with updating(home):
        backups = safe(home / "backups")
        backups.mkdir(exist_ok=True)
        journal = backups / ("switch-" + secrets.token_hex(8))
        journal.mkdir()
        settings = [home / name for name in ("investigation.dpapi", "models.json")]
        baseline = list(map(identity, settings))
        snapshot = journal / "history.sqlite3"
        previous = journal / "previous.lnk"
        backup(home / "history.sqlite3", snapshot)
        shutil.copyfile(shortcut, previous)
        # Keep the encrypted profile in the local journal. Never decrypt or export it.
        for path, expected_digest in zip(settings, baseline):
            if expected_digest is not None:
                copy = journal / path.name
                shutil.copyfile(path, copy)
                if identity(copy) != expected_digest:
                    raise ValueError("Configuration changed during backup")
        if not rollback:
            stage(dest, commit, wheels)
        probe(dest, snapshot)
        if identity(shortcut) != original or baseline != list(map(identity, settings)):
            raise ValueError("Installation changed during preparation")

        def verify():
            if baseline != list(map(identity, settings)):
                raise ValueError("Protected settings changed")
            if check:
                check()

        switch(shell, shortcut, dest, previous, verify)
        print("Backup, isolated restore, UI, health and shortcut verified. Previous release", current.name)


def main():
    import win32com.client
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--commit")
    group.add_argument("--rollback")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-release")
    parser.add_argument("--wheels", type=Path)
    args = parser.parse_args()
    shell = win32com.client.Dispatch("WScript.Shell")
    desktop = Path(shell.SpecialFolders("Desktop"))
    deploy(HOME, desktop / LINK, args.commit, args.expected_release, apply=args.apply,
           rollback=args.rollback, wheels=args.wheels.resolve() if args.wheels else None)


if __name__ == "__main__":
    main()
