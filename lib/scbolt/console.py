"""Console formatting and terminal controls shared by scBOLT commands."""

from __future__ import annotations

import contextlib
import datetime
import os
import sys
import warnings
from collections.abc import Generator, Mapping
from pathlib import Path
from threading import Lock
from typing import Any, TextIO

try:
    import termios
except ImportError:  # pragma: no cover - unavailable on non-POSIX systems
    termios = None


_console_write_lock = Lock()


def _terminal_output_active() -> bool:
    owner_file = os.getenv("SCBOLT_TERMINAL_OWNER_FILE")
    return owner_file is None or Path(owner_file).is_file()


class _TerminalStream:
    """Suppress writes after the launching scBOLT process releases the terminal."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def write(self, value: str) -> int:
        if not _terminal_output_active():
            return len(value)
        return self._stream.write(value)

    def flush(self) -> None:
        if _terminal_output_active():
            self._stream.flush()


@contextlib.contextmanager
def open_terminal_stream() -> Generator[_TerminalStream, None, None]:
    """Open the controlling terminal for transient progress output."""

    with Path("/dev/tty").open("w") as stream:
        yield _TerminalStream(stream)


@contextlib.contextmanager
def suppress_output(
    suppress: bool = True,
    suppress_warnings: bool = True,
) -> Generator[None, None, None]:
    """Temporarily suppress standard output and warnings."""

    with contextlib.ExitStack() as stack:
        if suppress_warnings:
            stack.enter_context(warnings.catch_warnings())
            warnings.simplefilter("ignore")

        if suppress:
            f = stack.enter_context(open(os.devnull, "w"))
            stack.enter_context(contextlib.redirect_stdout(f))

        yield


@contextlib.contextmanager
def guard_progress_input(file=sys.stdout) -> Generator[None, None, None]:
    """Guard input and hide the cursor during a transient progress display."""

    terminal_fd = None
    original_attributes = None
    cursor_hidden = False
    is_terminal = getattr(file, "isatty", lambda: False)()

    if is_terminal:
        try:
            file.write("\033[?25l")
            file.flush()
            cursor_hidden = True
        except (OSError, ValueError):
            pass

    if termios is not None and is_terminal:
        try:
            terminal_fd = file.fileno()
            original_attributes = termios.tcgetattr(terminal_fd)
            guarded_attributes = original_attributes.copy()
            guarded_attributes[3] &= ~(
                termios.ECHO | getattr(termios, "ECHONL", 0)
            )
            termios.tcsetattr(
                terminal_fd,
                termios.TCSANOW,
                guarded_attributes,
            )
        except OSError:
            terminal_fd = None
            original_attributes = None

    try:
        yield
    finally:
        if (
            termios is not None
            and terminal_fd is not None
            and original_attributes is not None
        ):
            try:
                termios.tcflush(terminal_fd, termios.TCIFLUSH)
                termios.tcsetattr(
                    terminal_fd,
                    termios.TCSANOW,
                    original_attributes,
                )
            except OSError:
                pass
        if cursor_hidden:
            try:
                file.write("\033[?25h")
                file.flush()
            except (OSError, ValueError):
                pass


def format_message(level: str, message: str | None = None) -> str:
    """Format one timestamped console message."""

    timestamp = (
        datetime.datetime.now(datetime.timezone.utc)
        .astimezone()
        .strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    )
    return f"{timestamp} - {level} - {message}"


def _write_message(
    line: str,
    level: str,
    stream: TextIO | _TerminalStream,
    flush: bool,
) -> None:
    if stream.isatty():
        if level == "ERROR":
            line = line.replace("\u2717", "\033[0;31m\u2717\033[0m")
        elif level == "WARNING":
            line = line.replace("\u26a0", "\033[0;33m\u26a0\033[0m")
    print(line, file=stream, flush=flush)


def _print_message(
    level: str,
    message: str | None,
    file: TextIO | None,
    flush: bool,
) -> None:
    """Print one message without racing transient terminal progress."""

    line = format_message(level, message)
    if file is not None:
        _write_message(line, level, file, flush)
        return

    logfile = os.getenv("LOGFILE")
    if (
        os.getenv("TQDM_TO_TTY") == "1"
        and os.getenv("SCBOLT_LOGGING_TO_FILE") == "true"
        and logfile is not None
    ):
        try:
            with (
                _console_write_lock,
                open_terminal_stream() as terminal,
                Path(logfile).open("a", encoding="utf-8") as log_stream,
            ):
                _write_message(line, level, terminal, flush)
                _write_message(line, level, log_stream, flush)
            return
        except OSError:
            # Falling back to stdout preserves both terminal and tee logging
            # when no controlling terminal is available.
            pass

    _write_message(line, level, sys.stdout, flush)


def print_task(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("TASK", message, file, flush)


def format_path(path: str | Path) -> str:
    path_str = os.fspath(path)
    relative_path = os.path.relpath(path_str)
    return relative_path if len(relative_path) < len(path_str) else path_str


def format_embedding(embedding: str) -> str:
    labels = {
        "umap": "UMAP",
        "tsne": "t-SNE",
        "spectral": "se",
        "se": "se",
        "pca": "PCA",
        "X_umap": "UMAP",
        "X_tsne": "t-SNE",
        "X_se": "se",
        "X_pca": "PCA",
        "X_largevis": "LargeVis",
        "X_diffmap": "diffusion map",
        "X_phate": "PHATE",
        "X_trimap": "TriMap",
    }
    if embedding in labels:
        return labels[embedding]
    if embedding.startswith("X_"):
        return embedding[2:]
    return embedding


def format_hvg_parameters(method: str, number: int | None = None) -> str:
    if number is None:
        return f"method={method}"
    return f"method={method}, number={number}"


def format_mapping(values: Mapping[object, object]) -> str:
    pairs = [f"{key} -> {value}" for key, value in values.items()]
    return "{" + ", ".join(sorted(pairs)) + "}"


def print_info(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("INFO", message, file, flush)


def print_options(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("OPTIONS", message, file, flush)


def print_warning(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("WARNING", message, file, flush)


def print_error(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("ERROR", message, file, flush)


def print_debug(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("DEBUG", message, file, flush)


def print_result(
    message: str | None = None,
    file: TextIO | None = None,
    flush: bool = True,
) -> None:
    _print_message("RESULT", message, file, flush)


def print_node_reference(
    nodes_in_data,
    nodes_in_domain,
    domain_edges,
    **kwargs,
) -> None:
    """Print data and regulatory-domain sizes."""

    print_info(
        f"input graph: data nodes={len(nodes_in_data)}, "
        f"domain nodes={len(nodes_in_domain)}, domain edges={domain_edges}",
        **kwargs,
    )


def print_solver_options(
    mode,
    strategy,
    max_clauses,
    canonical,
    configuration=None,
    jobs=None,
    **kwargs,
) -> None:
    """Print the effective solver and Boolean encoding settings."""

    solver_options = []
    strategy = (
        "unused"
        if mode == "ignore" or mode.startswith("enum,")
        else strategy
    )
    if configuration is not None:
        solver_options.append(f"config={configuration}")
    solver_options.extend(
        [
            f"mode={mode}",
            f"strategy={strategy}",
        ]
    )
    if jobs is not None:
        solver_options.append(f"threads={jobs}")

    print_options(
        f"clingo solver: {', '.join(solver_options)}",
        **kwargs,
    )
    print_options(
        "encoding: "
        f"max clauses={max_clauses}, canonical={str(canonical).lower()}",
        **kwargs,
    )
