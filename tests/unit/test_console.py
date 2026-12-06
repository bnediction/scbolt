import ast
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "lib"))

from scbolt import console  # noqa: E402

# STREAM still imports this shared module with Python 3.7.
ast.parse((REPO_ROOT / "lib/scbolt/console.py").read_text(), feature_version=(3, 7))


class TerminalBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


terminal = io.StringIO()


@contextlib.contextmanager
def open_test_terminal():
    yield terminal


with tempfile.TemporaryDirectory() as directory:
    logfile = Path(directory) / "scbolt.log"
    environment = {
        "LOGFILE": str(logfile),
        "SCBOLT_LOGGING_TO_FILE": "true",
        "TQDM_TO_TTY": "1",
    }
    stdout = io.StringIO()
    with (
        mock.patch.dict(os.environ, environment),
        mock.patch.object(console, "open_terminal_stream", open_test_terminal),
        contextlib.redirect_stdout(stdout),
    ):
        console.print_info("ordered output")

        explicit = io.StringIO()
        console.print_warning("explicit output", file=explicit)

    assert stdout.getvalue() == ""
    assert terminal.getvalue() == logfile.read_text()
    assert terminal.getvalue().endswith(" - INFO - ordered output\n")
    assert explicit.getvalue().endswith(" - WARNING - explicit output\n")
    assert "explicit output" not in logfile.read_text()

    owner_file = Path(directory) / "terminal-owner"
    owner_file.touch()
    owned_terminal = io.StringIO()

    @contextlib.contextmanager
    def open_owned_terminal():
        yield console._TerminalStream(owned_terminal)

    owned_environment = {
        **environment,
        "SCBOLT_TERMINAL_OWNER_FILE": str(owner_file),
    }
    with (
        mock.patch.dict(os.environ, owned_environment),
        mock.patch.object(console, "open_terminal_stream", open_owned_terminal),
    ):
        console.print_debug("owned terminal output")
        owner_file.unlink()
        console.print_debug("released terminal output")

    assert "owned terminal output" in owned_terminal.getvalue()
    assert "released terminal output" not in owned_terminal.getvalue()
    assert "released terminal output" in logfile.read_text()

    @contextlib.contextmanager
    def unavailable_terminal():
        raise OSError("no controlling terminal")
        yield

    stdout = io.StringIO()
    with (
        mock.patch.dict(os.environ, environment),
        mock.patch.object(console, "open_terminal_stream", unavailable_terminal),
        contextlib.redirect_stdout(stdout),
    ):
        console.print_task("stdout fallback")

    assert stdout.getvalue().endswith(" - TASK - stdout fallback\n")
    assert "stdout fallback" not in logfile.read_text()


for write, symbol, color in (
    (console.print_error, "\u2717", "\033[0;31m"),
    (console.print_warning, "\u26a0", "\033[0;33m"),
):
    message = f"gene-name collisions\n\n  {symbol} Plac8 (C15, Plac8)"
    plain = io.StringIO()
    colored = TerminalBuffer()
    write(message, file=plain)
    write(message, file=colored)
    assert f"  {symbol} Plac8" in plain.getvalue()
    assert "\033[" not in plain.getvalue()
    assert f"{color}{symbol}\033[0m" in colored.getvalue()

    with tempfile.TemporaryDirectory() as directory:
        logfile = Path(directory) / "scbolt.log"

        @contextlib.contextmanager
        def open_colored_terminal():
            yield colored

        with (
            mock.patch.dict(os.environ, {**environment, "LOGFILE": str(logfile)}),
            mock.patch.object(console, "open_terminal_stream", open_colored_terminal),
        ):
            write(message)

        assert message in logfile.read_text()
        assert "\033[" not in logfile.read_text()

print("console output tests passed")
