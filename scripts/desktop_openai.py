"""Optional per-user Windows profile for a single saved-finding question at a time."""
import argparse
import base64
import ctypes
import json
import os
import re
import tempfile
from getpass import getpass
from pathlib import Path

from controller.log_investigation import DesktopModel

PROFILE = "investigation.dpapi"
MODEL = re.compile(r"gpt-[a-z0-9][a-z0-9.-]{0,55}")


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise OSError("Windows is required")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    fn.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(data)
    src = _Blob(len(data), ctypes.addressof(buffer))
    dst = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. No machine scope and no passphrase prompts.
        if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.memset(src.data, 0, src.size)
        if dst.data:
            ctypes.memset(dst.data, 0, dst.size)
            free(dst.data)


def _key(value: str) -> str:
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{25,1024}", value):
        raise ValueError("Invalid OpenAI key format")
    return value


def _read_key(path: Path, name: str) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Invalid profile")
    profile = json.loads(path.read_bytes())
    if not isinstance(profile, dict) or profile.get("OPENAI_MODEL") != name:
        raise ValueError("Model changed")
    encoded = profile.get("protected")
    if not isinstance(encoded, str):
        raise ValueError("Invalid profile")
    data = json.loads(_dpapi(base64.b64decode(encoded, validate=True), protect=False))
    if not isinstance(data, dict) or data.get("OPENAI_MODEL") != name:
        raise ValueError("Profile mismatch")
    return _key(data["OPENAI_API_KEY"])


def load_model(directory: Path) -> DesktopModel | None:
    """Startup reads only the public label. Missing configuration keeps local mode."""
    path = directory / PROFILE
    if os.name != "nt":
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            return None
        profile = json.loads(path.read_bytes())
        if not isinstance(profile, dict) or not isinstance(profile.get("protected"), str):
            return None
        name = profile.get("OPENAI_MODEL")
        if not isinstance(name, str) or not MODEL.fullmatch(name):
            return None
        from controller.model_catalog import candidates
        return DesktopModel(name, lambda: _read_key(path, name), candidates(directory), True)
    except (OSError, ValueError):
        return None


def configure(directory: Path, model: str, key: str, *, replace=False):
    if not MODEL.fullmatch(model):
        raise ValueError("Invalid model name")
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("Use a local directory")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = directory / PROFILE
    if dest.is_symlink() or (dest.exists() and not replace):
        raise FileExistsError("An investigation profile already exists")
    raw = json.dumps({"OPENAI_MODEL": model, "OPENAI_API_KEY": _key(key)}).encode()
    encrypted = base64.b64encode(_dpapi(raw, protect=True)).decode("ascii")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps({"OPENAI_MODEL": model, "protected": encrypted}), encoding="utf8")
        if _read_key(tmp, model) != key:
            raise ValueError("Profile verification failed")
        if replace:
            tmp.replace(dest)
        else:
            tmp.rename(dest)  # On Windows this refuses an existing destination.
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows is required")
    try:
        configure(Path.home() / ".securityai" / "offline-logs", args.model,
                  getpass("OpenAI API key (hidden): ").strip(), replace=args.replace)
    except FileExistsError:
        parser.error("Profile exists. Use --replace to rotate the key.")
    except (ValueError, OSError):
        parser.error("Could not create the Windows profile. Check the key, model and directory.")
    print("Saved the protected profile. Restart the desktop launcher.")


if __name__ == "__main__":
    main()
