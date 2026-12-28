from __future__ import annotations

import atexit
import errno
import fcntl
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import BinaryIO

from .exceptions import ZevmNotFoundError, ZevmProviderError, ZevmSubprocessError

# The trusted listener reports the kernel-assigned address after binding. Waiting
# for our own child's announcement also prevents attaching to an occupied port.
_BOUND = re.compile(
    rb"listener bound address=(?:\S+:(?P<text>\d+)|[^\n]*?\.port = (?P<native>\d+))"
    rb"[^\n]*?allow_engine_methods=false"
)
_active: set[NodeProcess] = set()


def resolve_binary(configured: Path | None) -> str:
    selected = configured or os.environ.get("ZEVM_BIN")
    executable = str(Path(selected).expanduser().absolute()) if selected else shutil.which("zevm")
    if executable and os.path.isfile(executable) and os.access(executable, os.X_OK):
        return executable
    raise ZevmNotFoundError(
        f"Cannot execute ZEVM ({selected or 'zevm on PATH'}). Build evmts/zevm with "
        "'zig build -Doptimize=ReleaseFast' and set ZEVM_BIN to zig-out/bin/zevm."
    )


def _exit_on_term(signum: int, frame: FrameType | None) -> None:
    # Normal interpreter shutdown runs the registered child cleanup handlers.
    raise SystemExit(128 + signum)


class ReadinessDeadline:
    """Share a single budget across listener discovery, backoff and HTTP probes."""

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout
        self._expires = time.monotonic() + timeout

    def remaining(self) -> float:
        remaining = self._expires - time.monotonic()
        if remaining <= 0:
            raise ZevmSubprocessError(f"ZEVM did not become ready within {self.timeout:g}s")
        return remaining


def poll(check: Callable[[], bool], timeout: float | ReadinessDeadline) -> None:
    deadline = timeout if isinstance(timeout, ReadinessDeadline) else ReadinessDeadline(timeout)
    delay = 0.002
    while True:
        deadline.remaining()
        ready = check()
        remaining = deadline.remaining()
        if ready:
            return
        time.sleep(min(delay, remaining))
        delay = min(0.05, delay * 2)


def _check_port(host: str, port: int) -> None:
    address = (host, port)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(address)
            return
        except OSError as err:
            if err.errno != errno.EADDRINUSE:
                raise
            occupied = err
    # Connections in TIME_WAIT also fail the strict bind. Connect before retrying with
    # SO_REUSEADDR, which on macOS can succeed alongside a wildcard listener.
    with socket.socket(family, socket.SOCK_STREAM) as client:
        client.settimeout(1)
        if client.connect_ex(address) != errno.ECONNREFUSED:
            raise occupied
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(address)


@contextmanager
def exclusive_listener(host: str, port: int, lock_path: Path) -> Iterator[None]:
    # ZEVM sets SO_REUSEPORT. Serialize managed fixed-port launches across Ape
    # processes and check for other listeners before allowing ZEVM to bind.
    if not port:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            _check_port(host, port)
        except OSError as err:
            raise ZevmSubprocessError(
                f"Cannot bind {host}:{port}: {err}. Choose port 0 or attach with manage_process=false."
            ) from err
        yield


class NodeProcess:
    def __init__(self) -> None:
        self.child: subprocess.Popen[bytes] | None = None
        self._log: BinaryIO | None = None

    def start(
        self, command: list[str], ready: Callable[[int], bool], timeout: float | ReadinessDeadline
    ) -> None:
        if self.child is not None:
            raise ZevmSubprocessError("Disconnect the existing ZEVM child before starting another")
        self._log = tempfile.TemporaryFile()
        try:
            self.child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=self._log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "ZEVM_LOG_LEVEL": "info"},
            )
            _active.add(self)
            atexit.register(self.stop)
            if (
                threading.current_thread() is threading.main_thread()
                and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
            ):
                signal.signal(signal.SIGTERM, _exit_on_term)
            child, log = self.child, self._log
            port: int | None = None
            scanned = 0

            def check() -> bool:
                nonlocal port, scanned
                if (status := child.poll()) is not None:
                    raise ZevmSubprocessError(f"ZEVM exited during startup (status {status})")
                if port is None:
                    unread = os.pread(log.fileno(), 65536, scanned)
                    match = _BOUND.search(unread)
                    if match is None:
                        # Keep the last partial line, bounding overlap for noisy children.
                        scanned += max(unread.rfind(b"\n") + 1, len(unread) - 4096)
                        return False
                    port = (
                        int(match["text"]) if match["text"] else socket.ntohs(int(match["native"]))
                    )
                return ready(port)

            poll(check, timeout)
        except (OSError, ZevmProviderError) as err:
            message = str(err)
            try:
                fd = self._log.fileno()
                output = os.pread(fd, 4096, max(0, os.fstat(fd).st_size - 4096))
                message += f"\n{output.decode(errors='replace').strip()}"
            except (OSError, ValueError):
                pass  # The same log may already have failed during listener discovery.
            finally:
                try:
                    self.stop()
                except ZevmSubprocessError as cleanup:
                    message += f"\n{cleanup}"
            raise ZevmSubprocessError(message) from err
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        child = self.child
        try:
            if child is not None and child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        except OSError as err:
            raise ZevmSubprocessError(
                f"Failed to reap ZEVM PID {child.pid if child else '?'}: {err}"
            ) from err
        finally:
            if child is None or child.poll() is not None:
                self.child = None
                if self._log is not None:
                    self._log.close()
                    self._log = None
                atexit.unregister(self.stop)
                _active.discard(self)
                if (
                    not _active
                    and threading.current_thread() is threading.main_thread()
                    and signal.getsignal(signal.SIGTERM) is _exit_on_term
                ):
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)
