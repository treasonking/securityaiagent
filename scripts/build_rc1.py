"""Package only a fresh installer staging tree, synthetic examples and locked wheels."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
import zipfile

from scripts import update_desktop as updater

STATIC = {"requirements-full.lock", "controller/control_results.json", "tests/test_dialogue.py",
          "frontend/src/api.ts", "offline_detection/rules.json", "scripts/desktop_offline_logs.py",
          "scripts/desktop_openai.py", "scripts/serve_offline_logs.py", "scripts/preview_rc1.py",
          "offline_detection/samples/exercise.jsonl", "offline_detection/samples/normal.jsonl",
          "offline_detection/samples/linked.jsonl"}
SYNTHETIC = re.compile(r"reports/independent_api_validation_20261113/(matrix\.json|"
                       r"[\w-]+/runs/[\w-]+/(?:report|evidence|verification_contract)\.json)")


def included(path):
    return (path in STATIC or bool(SYNTHETIC.fullmatch(path))
            or path.partition("/")[0] in {"controller", "common", "verifier", "worker", "target", "offline_detection"}
            and path.endswith(".py"))


def package(staged, wheels, dest):
    version = (staged / "release.sha").read_text("ascii")
    if not re.fullmatch("[a-f0-9]{40}", version):
        raise ValueError("Use a reviewed full commit")
    tracked = updater.command("git", "ls-tree", "-r", "--name-only", version, quiet=True).splitlines()
    names = {name for name in tracked if included(name)}
    if not STATIC <= names:
        raise ValueError("Incomplete release")
    items = {name: staged / name for name in names | {"release.sha"}}
    for p in (staged / "frontend/dist").rglob("*"):
        if p.is_file() and p.suffix in {".js", ".css", ".html", ".svg", ".woff2", ".ico", ".png"}:
            items[p.relative_to(staged).as_posix()] = p
    if "frontend/dist/index.html" not in items:
        raise ValueError("Missing application UI")
    with tempfile.TemporaryDirectory() as temp:
        # Resolve only the release lock, never include an operator's whole cache.
        updater.command(staged / ".venv/Scripts/python.exe", "-I", "-m", "pip", "--isolated", "download",
                        "--no-index", "--find-links", wheels, "--only-binary=:all:", "--dest", temp,
                        "-r", staged / "requirements-full.lock", quiet=True)
        items.update({"wheels/"+p.name: p for p in Path(temp).glob("*.whl")})
        with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED) as z:
            sums = {}
            for name, path in sorted(items.items()):
                data = updater.safe(path).read_bytes()
                if not name.startswith("wheels/") and re.search(
                        rb"sk-[A-Za-z0-9_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|SQLite format 3\x00", data):
                    raise ValueError("Unexpected private material in " + name)
                z.writestr(name, data)
                sums[name] = sha256(data).hexdigest()
            starter = (r"""@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "MODE="
if /I "%~1"=="--prepare" set "MODE=--prepare"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%SystemRoot%\py.exe" (
  "%SystemRoot%\py.exe" -3.12 -I -c "import tkinter" >nul 2>&1
  if not errorlevel 1 goto registered
)
if not exist "%PY%" (
  echo Install 64-bit Python 3.12 with the Windows launcher and Tk support.
  goto failed
)
"%PY%" -I -X utf8 scripts\preview_rc1.py %MODE%
goto finish
:registered
"%SystemRoot%\py.exe" -3.12 -I -X utf8 scripts\preview_rc1.py %MODE%
:finish
if not errorlevel 1 exit /b 0
:failed
if not defined MODE pause
exit /b 1
""").replace("\n", "\r\n").encode("ascii")
            z.writestr("Start-RC1.cmd", starter)
            sums["Start-RC1.cmd"] = sha256(starter).hexdigest()
            z.writestr("SHA256.json", json.dumps(sums, sort_keys=True, indent=2))
    print("RC1", version, len(sums), "entries, sha256", updater.identity(dest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheels", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{40}", args.commit):
        parser.error("Review and supply a full SHA")
    with tempfile.TemporaryDirectory() as temp:
        staging = Path(temp) / "rc1"
        updater.stage(staging, args.commit, args.wheels.resolve())
        package(staging, args.wheels.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
