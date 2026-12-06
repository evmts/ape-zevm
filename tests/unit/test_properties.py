from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from ape_zevm.config import ZevmConfig
from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import Web3Revert, ZevmProvider


def request(reply):
    node = SimpleNamespace(make_request=lambda *_: reply)
    return ZevmProvider._make_request(SimpleNamespace(web3=SimpleNamespace(provider=node)), "rpc")


@pytest.mark.parametrize("reply", [[], {"error": {}, "result": 1}, {"error": {"message": 3}}])
def test_malformed(reply):
    with pytest.raises(ZevmProviderError):
        request(reply)


@settings(max_examples=1000, deadline=None, derandomize=True)
@given(st.one_of(st.none(), st.integers(), st.text(), st.lists(st.integers())), st.booleans())
def test_rpc(message, revert):
    assert request({"result": message}) is message
    error = {"code": 3 if revert else -1, "message": message}
    vm = isinstance(message, str) and (revert or "revert" in message.lower())
    with pytest.raises(Web3Revert if vm else ZevmProviderError):
        request({"error": error, "result": message})


@settings(max_examples=1000, deadline=None, derandomize=True)
@given(st.sets(st.integers(0, 255)), st.integers(0, 255), st.booleans())
def test_restore(keys, cut, success):
    times = {k: (None, k) for k in keys}
    state = SimpleNamespace(
        _snapshot_times=times.copy(),
        _transaction_trace_cache={"cached": True},
        make_request=lambda method, params: success,
    )
    if success:
        ZevmProvider.restore(state, hex(cut))
        assert state._snapshot_times == {k: times[k] for k in keys.intersection(range(cut))}
        assert state._offset == (cut if cut in keys else 0)
        assert not state._transaction_trace_cache
    else:
        with pytest.raises(ZevmProviderError):
            ZevmProvider.restore(state, hex(cut))
        assert state._snapshot_times == times and state._transaction_trace_cache


@given(st.booleans(), st.booleans(), st.booleans())
def test_options(flat, directory, override):
    config = dict(
        storage_engine="flat_lsm" if flat else None,
        datadir="data" if directory else None,
        debug_shadow_rpc="http://localhost:8545",
        extra_args=["--debug-shadow-rpc=http://localhost"] if override else [],
    )
    if override or (flat and not directory):
        with pytest.raises(ValidationError):
            ZevmConfig.model_validate(config)
    else:
        ZevmConfig.model_validate(config)
