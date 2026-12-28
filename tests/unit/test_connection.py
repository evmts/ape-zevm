from unittest.mock import Mock

import pytest
import requests
from ape import networks

from ape_zevm.exceptions import ZevmProviderError


@pytest.fixture
def attachment(monkeypatch):
    provider = networks.ethereum.local.get_provider(
        "zevm", provider_settings={"manage_process": False, "port": 8555, "request_timeout": 7}
    )
    session = Mock()
    session.post.return_value.json.return_value = {"result": "ZeVm/test"}
    monkeypatch.setattr("ape_zevm.provider.requests.Session", Mock(return_value=session))
    monkeypatch.setattr("ape_zevm.provider.HTTPProvider", Mock())
    monkeypatch.setattr("ape_zevm.provider.Web3", Mock())
    try:
        yield provider, session
    finally:
        provider.disconnect()


def test_attach_probes_client_with_shorter_start_deadline(attachment):
    provider, session = attachment
    provider.start(timeout=2)
    session.post.assert_called_once_with(
        "http://127.0.0.1:8555",
        json={"jsonrpc": "2.0", "id": 1, "method": "web3_clientVersion", "params": []},
        timeout=2,
    )
    assert session.trust_env is False
    assert provider._client_version == "ZeVm/test" and provider.process is None


def test_start_cannot_extend_configured_request_timeout(attachment):
    provider, session = attachment
    provider.start(timeout=30)
    assert session.post.call_args.kwargs["timeout"] == 7


def test_repeated_connect_keeps_original_session(attachment):
    provider, session = attachment
    provider.connect()
    with pytest.raises(ZevmProviderError, match="Already connected"):
        provider.connect()
    session.post.assert_called_once()
    session.close.assert_not_called()
    assert provider._session is session


@pytest.mark.parametrize("reply", [None, [], {}, {"result": 1}, {"result": "zevmish/1"}])
def test_unrecognized_client_leaves_attachment_retryable(attachment, reply):
    provider, session = attachment
    response = session.post.return_value
    response.json.side_effect = [reply, {"result": "zevm/2"}]
    with pytest.raises(ZevmProviderError, match="Expected a ZEVM client"):
        provider.connect()
    session.close.assert_called_once()
    assert provider._active_settings is None and provider._session is None
    assert provider._port is None and provider._web3 is None
    provider.connect()
    assert provider._client_version == "zevm/2"


@pytest.mark.parametrize("error", [None, {"code": 1, "message": "failed"}])
def test_attach_rejects_conflicting_error_and_result(attachment, error):
    provider, session = attachment
    session.post.return_value.json.return_value = {"result": "zevm/test", "error": error}
    with pytest.raises(ZevmProviderError, match="Invalid ZEVM readiness"):
        provider.connect()
    session.post.assert_called_once()
    session.close.assert_called_once()
    assert provider._session is None and provider._web3 is None


def test_attach_refusal_is_immediate_and_keeps_original_error(attachment):
    provider, session = attachment
    failure = requests.ConnectionError("refused")
    session.post.side_effect = failure
    with pytest.raises(ZevmProviderError, match="Cannot reach ZEVM") as caught:
        provider.connect()
    assert caught.value.__cause__ is failure
    session.post.assert_called_once()
    session.close.assert_called_once()


def test_http_error_short_circuits_version_parsing(attachment):
    provider, session = attachment
    response = session.post.return_value
    response.raise_for_status.side_effect = requests.HTTPError("unavailable")
    with pytest.raises(ZevmProviderError, match="Invalid ZEVM readiness"):
        provider.connect()
    response.json.assert_not_called()
    session.close.assert_called_once()


def test_invalid_json_does_not_poison_active_settings(attachment):
    provider, session = attachment
    session.post.return_value.json.side_effect = ValueError("invalid JSON")
    with pytest.raises(ZevmProviderError, match="invalid JSON"):
        provider.connect()
    assert provider._session is None and provider._active_settings is None
    session.close.assert_called_once()


def test_disconnect_invalidates_chain_specific_caches_once(attachment):
    provider, session = attachment
    provider.connect()
    provider.__dict__["chain_id"] = 100
    provider._transaction_trace_cache["trace"] = 1
    provider._snapshot_times[5] = (None, 2)
    provider._next_time, provider._offset = (1, 100), 10
    provider.stop()
    provider.disconnect()
    session.close.assert_called_once()
    assert "chain_id" not in provider.__dict__
    assert not provider._transaction_trace_cache and not provider._snapshot_times
    assert provider._next_time is None and provider._offset == 0
    assert provider._client_version is None and provider._port is None
