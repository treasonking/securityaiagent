"""Start an isolated Windows preview from the extracted RC archive."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def verify(root):
    manifest = json.loads((root / "SHA256.json").read_bytes())
    if not manifest or "release.sha" not in manifest:
        raise ValueError("Incomplete RC1 archive")
    for name, digest in manifest.items():
        path = root / name
        if (not path.is_relative_to(root) or path.resolve() != path or path.is_symlink()
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError("Extract RC1 again into an empty folder")
    return manifest


def prepare():
    if sys.version_info[:2] != (3, 12) or sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Use Windows with 64-bit Python 3.12")
    manifest = verify(ROOT)
    env = ROOT / ".venv"
    python = env / "Scripts/python.exe"
    if not python.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", env], check=True)
    # Never fall back to an index while installing the packaged dependencies.
    if not (env / "rc1-ready").exists():
        wheels = [str(ROOT / name) for name in manifest if name.startswith("wheels/") and name.endswith(".whl")]
        subprocess.run([python, "-I", "-m", "pip", "--isolated", "install", "--no-index",
                        "--disable-pip-version-check", "--no-deps", *wheels], check=True)
        subprocess.run([python, "-I", "-m", "pip", "--isolated", "check"], check=True)
        (env / "rc1-ready").touch()
    return python


if __name__ == "__main__":
    if sys.argv[1:] == ["--launch"]:
        sys.path.insert(0, str(ROOT))
        from scripts.desktop_offline_logs import main
        home = Path(os.environ["LOCALAPPDATA"]) / "SecurityAI-RC1"
        if home.is_symlink() or home.is_junction() or home.resolve() != home:
            raise SystemExit("Use a local preview directory")
        home.mkdir(exist_ok=True)
        main(home)
    else:
        python = prepare()
        if sys.argv[1:] != ["--prepare"]:
            subprocess.run([python, "-I", "-X", "utf8", __file__, "--launch"], cwd=ROOT, check=True)
