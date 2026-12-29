"""Model names are server-owned. Discovery is explicit, session-scoped and contains no prompts."""
import json
import os
from pathlib import Path
import re

import httpx
from fastapi import HTTPException

from controller.log_investigation import DesktopModel

NAME = re.compile(r"gpt-[a-z0-9][a-z0-9.-]{0,55}")
DEFAULTS = ("gpt-4.1-mini", "gpt-5.4-mini")


def configured(model):
    names = [*DEFAULTS]
    if model:
        names.insert(0, getattr(model, "name", model))
        if isinstance(model, DesktopModel):
            names.extend(model.candidates)
    return list(dict.fromkeys(names))


def candidates(directory: Path):
    path = directory / "models.json"
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 4096:
            return ()
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(entries, list) and len(entries) <= 12 and all(
                isinstance(n, str) and NAME.fullmatch(n) for n in entries):
            return tuple(entries)
    except (ValueError, OSError, RecursionError):
        pass
    return ()


async def available(model, names):
    if not model:
        raise HTTPException(403, "OPENAI_CONFIGURATION")
    try:
        key = model.read_key() if isinstance(model, DesktopModel) else os.environ["OPENAI_API_KEY"]
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10) as client:
            reply = await client.get("https://api.openai.com/v1/models",
                                     headers={"Authorization": "Bearer " + key})
            reply.raise_for_status()
            allowed = {row["id"] for row in reply.json()["data"]}
        return [n for n in names if n in allowed]
    except (KeyError, ValueError, TypeError, OSError, httpx.HTTPError):
        raise HTTPException(503, "MODEL_DISCOVERY_FAILED") from None
