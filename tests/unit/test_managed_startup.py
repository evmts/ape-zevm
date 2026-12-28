"""Drive provider startup synchronously without starting processes or opening sockets."""

from contextlib import contextmanager
from unittest.mock import Mock

import pytest
import requests

from ape_zevm.config import ZevmConfig
from ape_zevm.exceptions import ZevmNotFoundError, ZevmProviderError, ZevmSubprocessError
from ape_zevm.provider import ZevmProvider


class Harness:
    connect = ZevmProvider.connect
    start = ZevmProvider.start
    _connect = ZevmProvider._connect
    disconnect = ZevmProvider.disconnect
    uri = ZevmProvider.uri
    _session = None
    _directory = None
    _port = None
    allow_start = True

    def __init__(self, root):
        self.settings = ZevmConfig(request_timeout=8)
        self.base_logs_path = root / "zevm"
        self.build_command = Mock(return_value=["zevm", "--port", "0"])
        self._node = Mock()
        self._node.start.side_effect = self.launch
        self._snapshot_times = {}
        self._transaction_trace_cache = {}
        self.http = Mock()
        self.session = Mock(trust_env=True)
        self.session.post.return_value.json.return_value = {"result": "zevm/1"}

    def launch(self, command, ready, timeout):
        assert ready(self.settings.port or 9191)


@pytest.fixture
def startup(tmp_path, monkeypatch):
    node = Harness(tmp_path)
    monkeypatch.setattr("ape_zevm.provider.requests.Session", Mock(return_value=node.session))
    monkeypatch.setattr("ape_zevm.provider.HTTPProvider", node.http)
    monkeypatch.setattr("ape_zevm.provider.Web3", Mock())
    try:
        yield node
    finally:
        node.disconnect()


def test_managed_startup_adopts_the_announced_port_and_exposes_the_child(startup):
    startup.connect()
    assert startup.uri == "http://127.0.0.1:9191"
    assert startup.session.post.call_args.args[0] == startup.uri
    assert startup.process is startup._node.child
    assert startup.settings.port == 0


def test_managed_startup_holds_listener_lock_through_readiness(startup, monkeypatch):
    startup.settings = ZevmConfig(port=7777)
    events = []

    @contextmanager
    def lock(host, port, path):
        assert (host, port) == ("127.0.0.1", 7777)
        assert path == startup.base_logs_path.parent / "startup.lock"
        events.append("enter")
        yield
        events.append("leave")

    def launch(command, ready, timeout):
        assert ready(7777)
        events.append("ready")

    monkeypatch.setattr("ape_zevm.provider.exclusive_listener", lock)
    startup._node.start.side_effect = launch
    startup.connect()
    assert events == ["enter", "ready", "leave"]


def test_connection_refusal_during_managed_boot_is_retried_with_the_same_session(startup):
    response = startup.session.post.return_value
    startup.session.post.side_effect = [requests.ConnectionError("starting"), response]

    def launch(command, ready, timeout):
        assert ready(9191) is False
        startup.http.assert_not_called()
        assert startup._port is None
        assert ready(9191) is True

    startup._node.start.side_effect = launch
    startup.connect()
    assert startup.session.post.call_count == 2
    assert startup.http.call_args.kwargs["session"] is startup.session


def test_web3_keeps_normal_request_timeout_after_short_startup_deadline(startup):
    startup.start(timeout=2)
    startup.http.assert_called_once_with(
        startup.uri,
        session=startup.session,
        request_kwargs={"timeout": 8},
        exception_retry_configuration=None,
    )
    assert startup._node.start.call_args.args[-1].timeout == 2


def test_managed_probes_share_the_budget_with_listener_discovery(startup, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("ape_zevm.process.time.monotonic", lambda: now[0])
    response = startup.session.post.return_value
    startup.session.post.side_effect = [requests.ConnectionError("starting"), response]

    def launch(command, ready, deadline):
        now[0] = 1.75
        assert deadline.remaining() == 0.25
        assert not ready(9191)
        now[0] = 1.9
        assert ready(9191)

    startup._node.start.side_effect = launch
    startup.start(timeout=2)
    calls = startup.session.post.call_args_list
    assert [probe.kwargs["timeout"] for probe in calls] == pytest.approx([0.25, 0.1])
    assert startup.http.call_args.kwargs["request_kwargs"] == {"timeout": 8}


def test_managed_late_reply_is_rejected_before_installing_web3(startup, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("ape_zevm.process.time.monotonic", lambda: now[0])

    def late_reply(*args, **kwargs):
        now[0] = 2.1
        return startup.session.post.return_value

    startup.session.post.side_effect = late_reply
    with pytest.raises(ZevmSubprocessError, match="ready within 2s"):
        startup.start(timeout=2)
    startup.http.assert_not_called()
    startup._node.stop.assert_called_once()
    startup.session.close.assert_called_once()
    assert startup._session is None and startup._active_settings is None


def test_connect_uses_configured_deadline_and_passes_command_unchanged(startup):
    startup.connect()
    command, _, deadline = startup._node.start.call_args.args
    assert command == startup.build_command.return_value
    assert deadline.timeout == startup.settings.request_timeout
    startup.build_command.assert_called_once_with()


def test_disabling_start_requires_an_existing_listener_port(startup):
    startup.allow_start = False
    with pytest.raises(ZevmProviderError, match="explicit port"):
        startup.connect()
    startup.session.post.assert_not_called()
    startup._node.start.assert_not_called()
    startup.session.close.assert_called_once()


def test_disabling_start_with_fixed_port_bypasses_binary_resolution(startup):
    startup.allow_start = False
    startup.settings = ZevmConfig(port=7001)
    startup.connect()
    startup.build_command.assert_not_called()
    startup._node.start.assert_not_called()
    assert startup.session.post.call_args.args[0] == "http://127.0.0.1:7001"


def test_external_host_preserves_http_environment_and_never_launches_a_process(startup):
    startup.settings = ZevmConfig(host="node.example", port=8080, manage_process=False)
    startup.connect()
    assert startup.session.trust_env is True
    assert startup.http.call_args.args[0] == "http://node.example:8080"
    startup._node.start.assert_not_called()


def test_lock_setup_failure_is_wrapped_and_releases_new_session(startup, monkeypatch):
    failure = PermissionError("cannot open lock")
    monkeypatch.setattr("ape_zevm.provider.exclusive_listener", Mock(side_effect=failure))
    with pytest.raises(ZevmSubprocessError, match="Could not prepare ZEVM") as caught:
        startup.connect()
    assert caught.value.__cause__ is failure
    startup.build_command.assert_not_called()
    startup.session.close.assert_called_once()
    assert startup._active_settings is None


def test_missing_binary_preserves_specific_error_and_skips_launch(startup):
    failure = ZevmNotFoundError("missing binary")
    startup.build_command.side_effect = failure
    with pytest.raises(ZevmNotFoundError) as caught:
        startup.connect()
    assert caught.value is failure
    startup._node.start.assert_not_called()
    startup.session.close.assert_called_once()


def test_interruption_after_readiness_reaps_child_and_forgets_endpoint(startup):
    def interrupted(command, ready, timeout):
        assert ready(9191)
        raise KeyboardInterrupt

    startup._node.start.side_effect = interrupted
    with pytest.raises(KeyboardInterrupt):
        startup.connect()
    startup._node.stop.assert_called_once()
    assert startup._port is None and startup._client_version is None
    assert startup._session is None and startup._web3 is None


def test_failed_session_factory_forgets_settings_before_retry(startup, monkeypatch):
    factory = Mock(side_effect=[RuntimeError("factory failed"), startup.session])
    monkeypatch.setattr("ape_zevm.provider.requests.Session", factory)
    with pytest.raises(RuntimeError, match="factory failed"):
        startup.connect()
    assert startup._active_settings is None and startup._session is None
    startup.settings = ZevmConfig(request_timeout=5)
    startup.connect()
    assert startup._active_settings is startup.settings
    assert startup.http.call_args.kwargs["request_kwargs"] == {"timeout": 5}


def test_session_close_failure_still_stops_child_and_releases_files(startup):
    startup.connect()
    directory = startup._directory = Mock()
    startup.session.close.side_effect = OSError("close failed")
    with pytest.raises(OSError, match="close failed"):
        startup.disconnect()
    startup._node.stop.assert_called_once()
    directory.cleanup.assert_called_once()
    assert startup.process is None and startup._directory is None
    assert startup._session is None and startup._active_settings is None
    assert startup._web3 is None and startup._port is None
    startup.disconnect()
    startup.session.close.assert_called_once()


def test_cleanup_failure_never_masks_startup_error_or_loses_child(startup):
    failure = ZevmSubprocessError("listener failed")
    startup._node.start.side_effect = failure
    startup._node.stop.side_effect = [ZevmSubprocessError("unable to stop"), None, None]
    child = startup._node.child
    with pytest.raises(ZevmSubprocessError) as caught:
        startup.connect()
    assert caught.value is failure
    assert startup._node.child is child
    startup.disconnect()
    assert startup._node.stop.call_count == 2


def test_start_failure_releases_generated_files_before_a_retry(startup):
    directory = startup._directory = Mock()
    startup._node.start.side_effect = ZevmSubprocessError("exited")
    with pytest.raises(ZevmSubprocessError, match="exited"):
        startup.connect()
    directory.cleanup.assert_called_once()
    assert startup._directory is None
    startup._node.start.side_effect = startup.launch
    startup.connect()
    assert startup._port == 9191
