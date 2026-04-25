"""Run the llm-wiki UI with uvicorn."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path

import uvicorn

from . import create_app


def run_server(
    vault: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    log_level: str = "info",
) -> None:
    app = create_app(vault)
    if open_browser:
        url = f"http://{host}:{port}/"
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    config = uvicorn.Config(app, host=host, port=port, log_level=log_level)
    server = uvicorn.Server(config)
    server.run()
