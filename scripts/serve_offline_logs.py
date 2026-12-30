"""Run the loopback Controller with no Worker. The CLI stays offline."""

import secrets
from getpass import getpass
from pathlib import Path

import uvicorn

from controller.api import AppSettings, create_app
from controller.log_investigation import DesktopModel

HOST, PORT = "127.0.0.1", 8766
ORIGIN = f"http://{HOST}:{PORT}"
# Longer than the five-second refresh, so an idle connection is not closed just as it is reused.
KEEP_ALIVE = 30


def offline_app(directory: Path, token: str, *, desktop_model: DesktopModel | None = None, port: int = PORT):
    return create_app(settings=AppSettings(
        database_path=directory / "history.sqlite3", reports_path=directory / "reports",
        session_secret=secrets.token_hex(32), access_token=token,
        allowed_origins=frozenset({f"http://{HOST}:{port}"}), allowed_hosts=frozenset({HOST}),
        allowed_clients=frozenset({HOST}), offline_logs_only=True,
    ), clients={}, desktop_model=desktop_model)


def main():
    if not (Path(__file__).resolve().parents[1] / "frontend/dist/index.html").is_file():
        raise SystemExit("먼저 npm --prefix frontend run build 를 실행하세요.")
    token = getpass("이번 실행에 쓸 로그인 키를 입력하세요 (영문/숫자 16~128자, 입력 숨김) ")
    if not (16 <= len(token) <= 128 and token.isascii() and token.isalnum()):
        raise SystemExit("로그인 키는 영문/숫자 16~128자로 입력하세요.")
    directory = Path.home() / ".securityai" / "offline-logs"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    print(f"{ORIGIN}/ 에서 방금 입력한 키로 로그인하세요. 종료는 Ctrl+C입니다.", flush=True)
    uvicorn.run(offline_app(directory, token), host=HOST, port=PORT, proxy_headers=False, access_log=False,
                timeout_keep_alive=KEEP_ALIVE)


if __name__ == "__main__":
    main()
