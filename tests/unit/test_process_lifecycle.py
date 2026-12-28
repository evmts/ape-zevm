import errno
import signal
import socket
import subprocess
from unittest.mock import MagicMock, Mock, call

import pytest

from ape_zevm import process
from ape_zevm.exceptions import ZevmProviderError, ZevmSubprocessError
from ape_zevm.process import NodeProcess, exclusive_listener, poll


@pytest.fixture
def child(monkeypatch):
    proc = Mock(pid=999)
    proc.poll.return_value = None
    proc.terminate.side_effect = lambda: setattr(proc.poll, "return_value", -15)
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=proc))
    monkeypatch.setattr(process, "_active", set())
    monkeypatch.setattr(process, "atexit", Mock())
    monkeypatch.setattr(process.signal, "getsignal", lambda signum: signal.SIG_DFL)
    monkeypatch.setattr(process.signal, "signal", Mock())
    return proc


def announce(monkeypatch, *chunks):
    reader = Mock(side_effect=chunks)
    monkeypatch.setattr(process.os, "pread", reader)
    return reader


@pytest.fixture
def node(child):
    instance = NodeProcess()
    try:
        yield instance
    finally:
        instance.stop()


@pytest.mark.parametrize(
    ("message", "port"),
    [
        pytest.param(
            f"listener bound address=.{{ .port = {socket.htons(3210)} }} allow_engine_methods=false".encode(),
            3210,
            id="native-network-byte-order",
        ),
        pytest.param(
            b"listener bound address=localhost:1 allow_engine_methods=true\n"
            b"listener bound address=localhost:2 allow_engine_methods=false\n",
            2,
            id="ignore-engine-listener",
        ),
        pytest.param(
            b"listener bound address=[::1]:65535 allow_engine_methods=false",
            65535,
            id="ipv6-high-port",
        ),
    ],
)
def test_ready_uses_the_announced_listener(node, monkeypatch, message, port):
    announce(monkeypatch, message)
    ready = Mock(return_value=True)
    node.start(["zevm"], ready, 1)
    ready.assert_called_once_with(port)


def test_split_listener_line_survives_log_scan_boundary(node, monkeypatch):
    partial = b"listener bound address=[::1]:333 allow_engine_"
    reader = announce(monkeypatch, b"log\n" + partial, partial + b"methods=false")
    ready = Mock(return_value=True)
    node.start(["zevm"], ready, 1)
    assert reader.call_args.args[-1] == 4
    ready.assert_called_once_with(333)


def test_retry_reuses_announced_listener_without_rereading_log(node, monkeypatch):
    reader = announce(
        monkeypatch, b"listener bound address=localhost:23 allow_engine_methods=false"
    )
    ready = Mock(side_effect=[False, True])
    node.start(["zevm"], ready, 1)
    assert ready.call_args_list == [call(23), call(23)]
    reader.assert_called_once()


@pytest.mark.parametrize("install_before_start", [True, False], ids=["before-start", "after-start"])
def test_stop_preserves_application_sigterm_handler(node, monkeypatch, install_before_start):
    announce(monkeypatch, b"listener bound address=localhost:23 allow_engine_methods=false")
    application_handler = Mock()
    if install_before_start:
        monkeypatch.setattr(process.signal, "getsignal", lambda signum: application_handler)

    node.start(["zevm"], lambda port: True, 1)
    if install_before_start:
        process.signal.signal.assert_not_called()
    else:
        process.signal.signal.assert_called_once_with(signal.SIGTERM, process._exit_on_term)
        monkeypatch.setattr(process.signal, "getsignal", lambda signum: application_handler)
        process.signal.signal.reset_mock()

    node.stop()
    process.signal.signal.assert_not_called()


def test_duplicate_start_leaves_original_child_owned(child):
    node = NodeProcess()
    node.child = child
    with pytest.raises(ZevmSubprocessError, match="Disconnect"):
        node.start(["zevm"], lambda _: True, 1)
    assert node.child is child
    process.subprocess.Popen.assert_not_called()
    child.terminate.assert_not_called()


def test_spawn_error_closes_log_and_preserves_cause(child):
    node = NodeProcess()
    failure = FileNotFoundError("gone")
    process.subprocess.Popen.side_effect = failure
    with pytest.raises(ZevmSubprocessError, match="gone") as caught:
        node.start(["zevm"], lambda _: True, 1)
    assert caught.value.__cause__ is failure
    assert node.child is None and node._log is None and node not in process._active


def test_readiness_failure_reports_tail_even_with_invalid_utf8(child, monkeypatch):
    announce(
        monkeypatch,
        b"listener bound address=localhost:23 allow_engine_methods=false",
        b"\xfflast diagnostic",
    )
    ready = Mock(side_effect=ZevmProviderError("bad response"))
    node = NodeProcess()
    with pytest.raises(ZevmSubprocessError, match="bad response\n.last diagnostic"):
        node.start(["zevm"], ready, 1)
    child.terminate.assert_called_once()
    assert node.child is None and node._log is None


@pytest.mark.parametrize("operation", ["pread", "fstat"])
def test_failed_tail_read_never_prevents_reaping(child, monkeypatch, operation):
    node = NodeProcess()
    failure = ZevmProviderError("readiness failed")
    announce(monkeypatch, b"listener bound address=localhost:23 allow_engine_methods=false")

    def fail_ready(port):
        monkeypatch.setattr(process.os, operation, Mock(side_effect=OSError("tail unavailable")))
        raise failure

    with pytest.raises(ZevmSubprocessError, match="readiness failed") as caught:
        node.start(["zevm"], fail_ready, 1)
    assert caught.value.__cause__ is failure
    child.terminate.assert_called_once()
    child.wait.assert_called_once_with(timeout=0.35)
    assert process.subprocess.Popen.call_args.kwargs["stdout"].closed
    process.atexit.unregister.assert_called_once_with(node.stop)
    assert node.child is None and node._log is None and node not in process._active


def test_interrupted_start_unregisters_cleanup_and_propagates_interrupt(child, monkeypatch):
    announce(monkeypatch, b"listener bound address=localhost:23 allow_engine_methods=false")
    node = NodeProcess()
    with pytest.raises(KeyboardInterrupt):
        node.start(["zevm"], Mock(side_effect=KeyboardInterrupt), 1)
    process.atexit.unregister.assert_called_once_with(node.stop)
    assert not process._active
    child.terminate.assert_called_once()


def test_dead_child_is_released_without_signalling(child):
    node = NodeProcess()
    node.child = child
    child.poll.return_value = 42
    node.stop()
    child.terminate.assert_not_called()
    assert node.child is None


def test_terminate_failure_retains_live_child_for_retry(child):
    node = NodeProcess()
    node.child = child
    child.terminate.side_effect = PermissionError("denied")
    with pytest.raises(ZevmSubprocessError, match="PID 999"):
        node.stop()
    assert node.child is child
    child.poll.return_value = 0
    node.stop()
    assert node.child is None


def test_kill_waits_without_timeout_after_grace_period(child):
    node = NodeProcess()
    node.child = child
    child.terminate.side_effect = None
    child.wait.side_effect = [subprocess.TimeoutExpired("zevm", 0.35), -9]
    child.kill.side_effect = lambda: setattr(child.poll, "return_value", -9)
    node.stop()
    assert child.method_calls == [
        call.poll(),
        call.terminate(),
        call.wait(timeout=0.35),
        call.kill(),
        call.wait(),
        call.poll(),
    ]
    assert node.child is None


def test_ephemeral_listener_needs_no_lock_directory(tmp_path, monkeypatch):
    check = Mock()
    monkeypatch.setattr(process, "_check_port", check)
    lock = tmp_path / "never" / "startup.lock"
    with exclusive_listener("127.0.0.1", 0, lock):
        assert not lock.parent.exists()
    check.assert_not_called()


def test_non_collision_bind_failure_does_not_retry_with_reuse(monkeypatch):
    probe = MagicMock()
    probe.__enter__.return_value.bind.side_effect = PermissionError(errno.EACCES, "denied")
    factory = Mock(return_value=probe)
    monkeypatch.setattr(process.socket, "socket", factory)
    with pytest.raises(PermissionError):
        process._check_port("::1", 123)
    factory.assert_called_once_with(socket.AF_INET6, socket.SOCK_STREAM)


def test_probe_timeout_does_not_allow_reuse(monkeypatch):
    probe, client = MagicMock(), MagicMock()
    failure = OSError(errno.EADDRINUSE, "occupied")
    probe.__enter__.return_value.bind.side_effect = failure
    client.__enter__.return_value.connect_ex.return_value = errno.ETIMEDOUT
    monkeypatch.setattr(process.socket, "socket", Mock(side_effect=[probe, client]))
    with pytest.raises(OSError) as caught:
        process._check_port("127.0.0.1", 123)
    assert caught.value is failure


def test_poll_preserves_unexpected_check_exceptions(monkeypatch):
    sleep = Mock()
    monkeypatch.setattr(process.time, "sleep", sleep)
    with pytest.raises(ValueError, match="fatal"):
        poll(Mock(side_effect=ValueError("fatal")), 5)
    sleep.assert_not_called()
