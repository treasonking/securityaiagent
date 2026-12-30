"""Windows control window for the existing loopback-only offline logs app."""

import os
import secrets
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    # The shortcut runs this file by absolute path with Python isolated mode.
    sys.path.insert(0, str(ROOT))


class LocalServer(threading.Thread):
    """Own only our listening socket. Never adopt an unknown service on the port."""

    def __init__(self, directory):
        super().__init__(name="offline-logs")
        self.directory = directory
        self.token = secrets.token_hex(12)
        self.server = None
        self.error = None
        self.stopping = threading.Event()

    @property
    def ready(self):
        return (not self.stopping.is_set() and self.is_alive()
                and self.server is not None and self.server.started
                and not self.server.should_exit)

    def stop(self):
        self.stopping.set()
        if self.server is not None:
            self.server.should_exit = True

    def run(self):
        try:
            import uvicorn
            from scripts.desktop_openai import load_model
            from scripts.serve_offline_logs import HOST, KEEP_ALIVE, PORT, offline_app

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    sock.bind((HOST, PORT))
                except OSError:
                    self.error = f"포트 {PORT}을 사용할 수 없습니다. 이미 열린 실행 창을 확인하세요."
                    return
                if self.stopping.is_set():
                    return
                app = offline_app(self.directory, self.token, desktop_model=load_model(self.directory), port=PORT)
                config = uvicorn.Config(app, host=HOST, port=PORT, log_config=None,
                                        access_log=False, proxy_headers=False, timeout_keep_alive=KEEP_ALIVE)
                self.server = uvicorn.Server(config)
                if not self.stopping.is_set():
                    self.server.run(sockets=[sock])
        except (Exception, SystemExit):
            self.error = "실행에 실패했습니다. 설치 환경과 이력 폴더 권한을 확인하세요."


def main(directory=None):
    import tkinter as tk
    from tkinter import messagebox, ttk

    window = tk.Tk()
    window.withdraw()
    if not (ROOT / "frontend/dist/index.html").is_file():
        messagebox.showerror("SecurityLab", "화면 파일이 없습니다. 프런트엔드 빌드를 확인하세요.",
                             parent=window)
        window.destroy()
        return
    window.title("SecurityLab · 오프라인 로그 분석")
    window.resizable(False, False)
    window.configure(bg="white")
    font = "Malgun Gothic"
    dark, muted, teal = "#132B42", "#40566A", "#00695E"

    def label(parent, text, size=10, color=dark, bold=False, **options):
        return tk.Label(parent, text=text, fg=color, bg=parent["bg"], anchor="w",
                        font=(font, size, "bold" if bold else "normal"), **options)

    top = tk.Frame(window, bg=dark, padx=22, pady=14)
    top.pack(fill="x")
    label(top, "SecurityLab   /   오프라인 로그 분석", 12, "white", True).pack(fill="x")
    version = ROOT / "release.sha"
    if version.is_file():
        label(top, "통합 RC1 · " + version.read_text("ascii").strip()[:12], 9, "white").pack(fill="x")
    body = tk.Frame(window, bg="white", padx=22, pady=18)
    body.pack(fill="both", expand=True)
    status = label(body, "로컬 서버 시작 중…", 12, teal, True)
    status.pack(fill="x")
    note = label(body, "브라우저가 열릴 때까지 잠시 기다려 주세요.", color=muted)
    note.pack(fill="x", pady=(4, 14))

    service = LocalServer(directory or Path.home() / ".securityai" / "offline-logs")
    copied = False
    opened = False

    def open_browser():
        if not service.ready:
            return
        from scripts.serve_offline_logs import ORIGIN
        try:
            os.startfile(ORIGIN + "/")
        except OSError:
            messagebox.showwarning("SecurityLab", f"브라우저에서 {ORIGIN}/ 주소를 열어 주세요.",
                                   parent=window)

    def clear_copy():
        nonlocal copied
        if copied:
            try:
                if window.clipboard_get() == service.token:
                    window.clipboard_clear()
            except tk.TclError:
                pass
            copied = False

    def copy_key():
        nonlocal copied
        if service.ready:
            window.clipboard_clear()
            window.clipboard_append(service.token)
            copied = True
            note.config(text="브라우저의 초기 접근 토큰 칸에 Ctrl+V로 붙여넣으세요.")

    def stop():
        service.stop()
        clear_copy()
        if not service.is_alive():
            window.destroy()
            return
        status.config(text="서버 종료 중…")
        note.config(text="처리 중인 요청이 끝나면 창이 닫힙니다.")
        for button in buttons:
            button.configure(state="disabled")

    def tick():
        nonlocal opened
        if not service.is_alive():
            clear_copy()
            if not service.stopping.is_set():
                messagebox.showerror("SecurityLab", service.error or "서버가 종료되었습니다.",
                                     parent=window)
            window.destroy()
            return
        if service.ready and not opened:
            opened = True
            from scripts.serve_offline_logs import ORIGIN
            status.config(text=f"실행 중   ·   {ORIGIN}")
            note.config(text="로그인 키를 복사해 브라우저에서 인증하세요.")
            for button in buttons:
                button.configure(state="normal")
            open_browser()
        window.after(160, tick)

    bar = tk.Frame(body, bg="white")
    bar.pack(fill="x")
    ttk.Style(window).configure("Desk.TButton", font=(font, 10), padding=(10, 7))
    buttons = []
    for text, action in (("로그인 키 복사", copy_key), ("브라우저 열기", open_browser),
                         ("서버 종료", stop)):
        button = ttk.Button(bar, text=text, command=action, style="Desk.TButton",
                            state="normal" if action is stop else "disabled")
        button.pack(side="left", padx=(0, 6))
        buttons.append(button)
    label(body, "창을 닫으면 모니터링과 서버가 종료됩니다. 기록과 읽은 위치는 유지됩니다.", 9, muted).pack(
        fill="x", pady=(14, 0))
    window.protocol("WM_DELETE_WINDOW", stop)
    window.deiconify()
    service.start()
    window.after(100, tick)
    try:
        window.mainloop()
    finally:
        service.stop()
        service.join()


if __name__ == "__main__":
    main()
