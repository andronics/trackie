import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from trackie import __version__
from trackie.cli import app

runner = CliRunner()


def plain(text: str) -> str:
    """text without ANSI codes. In CI (GITHUB_ACTIONS, FORCE_COLOR) rich colours Click's errors,
    and the codes split the words: match error text on plain(result.output)."""
    return re.sub(r"\x1b\[(?:[0-9;]*)m", "", text)


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == __version__


def test_config_shows_sources(write_config: Callable[..., Path]) -> None:
    result = runner.invoke(app, ["config", "-c", str(write_config("log_level: debug\n"))])
    assert result.exit_code == 0
    assert "log_level = DEBUG  (file)" in result.stdout


def test_config_error_exits_2(write_config: Callable[..., Path]) -> None:
    result = runner.invoke(app, ["config", "-c", str(write_config("log_level: loud\n"))])
    assert result.exit_code == 2
    assert "log_level" in result.stderr


def test_secrets_are_masked(
    monkeypatch: pytest.MonkeyPatch, write_config: Callable[..., Path]
) -> None:
    from interpose.settings import Setting

    from trackie import cli
    from trackie.config import SETTINGS

    secret = Setting(SETTINGS[0].key, SETTINGS[0].default, SETTINGS[0].help, secret=True)
    monkeypatch.setattr(cli, "SETTINGS", (secret, *SETTINGS[1:]))
    result = runner.invoke(app, ["config", "-c", str(write_config(""))])
    assert "log_level = ********" in result.stdout


def test_main_runs_app(monkeypatch: pytest.MonkeyPatch) -> None:
    from trackie import cli

    called: list[bool] = []
    monkeypatch.setattr(cli, "app", lambda: called.append(True))
    cli.main()
    assert called == [True]


def test_serve_starts_uvicorn(
    monkeypatch: pytest.MonkeyPatch, write_config: Callable[..., Path]
) -> None:
    import uvicorn

    seen: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    result = runner.invoke(app, ["serve", "-c", str(write_config("listen:\n  port: 9100\n"))])
    assert result.exit_code == 0
    assert seen["port"] == 9100


def free_port() -> int:
    """A port nothing listens on (bound and released at once)."""
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def running_app() -> Iterator[int]:
    """The real app, served by uvicorn on 127.0.0.1 in a thread; yields its port."""
    import threading
    import time

    import uvicorn

    from trackie.api import create_app
    from trackie.config import load_config

    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(load_config()), host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn didn't start"
        time.sleep(0.01)
    yield port
    server.should_exit = True
    thread.join(10)


@pytest.fixture
def answering() -> Iterator[Callable[..., tuple[int, list[str]]]]:
    """A stub server on 127.0.0.1 that answers every GET with the status given; returns its
    port and the paths it was asked for."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    servers: list[ThreadingHTTPServer] = []

    def start(status: int) -> tuple[int, list[str]]:
        paths: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                paths.append(self.path)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return int(server.server_address[1]), paths

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def listen(port: int, host: str = "127.0.0.1") -> str:
    return f"listen:\n  host: '{host}'\n  port: {port}\n"


def test_health_passes_against_the_running_app(
    running_app: int, write_config: Callable[..., Path]
) -> None:
    for extra in ([], ["--ready"]):
        config = write_config(listen(running_app))
        result = runner.invoke(app, ["health", "-c", str(config), *extra])
        assert result.exit_code == 0, result.output
        assert result.output == ""


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1"])  # noqa: S104
def test_health_asks_loopback_for_a_wildcard_host(
    host: str,
    answering: Callable[..., tuple[int, list[str]]],
    write_config: Callable[..., Path],
) -> None:
    port, paths = answering(204)
    result = runner.invoke(app, ["health", "-c", str(write_config(listen(port, host)))])
    assert result.exit_code == 0, result.output
    assert paths == ["/health"]


def test_health_ready_asks_readyz(
    answering: Callable[..., tuple[int, list[str]]], write_config: Callable[..., Path]
) -> None:
    port, paths = answering(200)
    result = runner.invoke(app, ["health", "--ready", "-c", str(write_config(listen(port)))])
    assert result.exit_code == 0, result.output
    assert paths == ["/readyz"]


def test_health_fails_on_503(
    answering: Callable[..., tuple[int, list[str]]], write_config: Callable[..., Path]
) -> None:
    port, _ = answering(503)
    result = runner.invoke(app, ["health", "-c", str(write_config(listen(port)))])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1 and "answered 503" in result.stderr


def test_health_fails_when_nothing_listens(write_config: Callable[..., Path]) -> None:
    result = runner.invoke(
        app, ["health", "--timeout", "1", "-c", str(write_config(listen(free_port())))]
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1 and result.stderr.startswith("unhealthy: http://")


def test_health_config_error_exits_2(write_config: Callable[..., Path]) -> None:
    result = runner.invoke(app, ["health", "-c", str(write_config("listen:\n  port: nope\n"))])
    assert result.exit_code == 2
    assert "listen.port" in plain(result.stderr)
