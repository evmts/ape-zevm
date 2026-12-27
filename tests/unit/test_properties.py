from types import SimpleNamespace

import pytest
from hexbytes import HexBytes
from hypothesis import example, given, settings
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
        _next_time=(12, 345),
        _offset=456,
        _transaction_trace_cache={"cached": True},
        make_request=lambda method, params: success,
    )
    if success:
        ZevmProvider.restore(state, hex(cut))
        assert state._snapshot_times == {k: times[k] for k in keys.intersection(range(cut))}
        assert state._next_time is None
        assert state._offset == (cut if cut in keys else 0)
        assert not state._transaction_trace_cache
    else:
        with pytest.raises(ZevmProviderError):
            ZevmProvider.restore(state, hex(cut))
        assert list(state._snapshot_times.items()) == list(times.items())
        assert (state._next_time, state._offset) == ((12, 345), 456)
        assert state._transaction_trace_cache == {"cached": True}


@settings(max_examples=250, deadline=None, derandomize=True)
@given(
    st.lists(st.integers(0, 2**256 - 1), max_size=32, unique=True),
    st.integers(0, 2**256 - 1),
)
@example([], 0)
@example([2**64, 0, 9], 2**64)
@example([2**64, 0, 9], 2**64 + 1)
def test_restore_preserves_history_iff(keys, cut):
    # Compare the Lean identity law with successful restores from binary IDs.
    state = SimpleNamespace(
        _snapshot_times={k: (None, k) for k in keys},
        _transaction_trace_cache={},
        make_request=lambda method, params: True,
    )
    before = list(state._snapshot_times.items())
    ZevmProvider.restore(state, cut.to_bytes(32, "big"))
    assert (list(state._snapshot_times.items()) == before) == all(k < cut for k in keys)


def test_restore_bytes():
    requests = []
    state = SimpleNamespace(
        _snapshot_times={1: ((5, 60), 7), 2: (None, 8)},
        _next_time=None,
        _offset=0,
        _transaction_trace_cache={"cached": True},
        make_request=lambda method, params: requests.append((method, params)) is None,
    )
    ZevmProvider.restore(state, b"\x01")
    assert requests == [("evm_revert", ["0x1"])]
    assert (state._next_time, state._offset) == ((5, 60), 7)
    assert not state._snapshot_times and not state._transaction_trace_cache


@settings(deadline=None, derandomize=True)
@given(st.lists(st.integers(0, 65535), min_size=2, max_size=32, unique=True))
@example([40, 20, 1, 30, 0, 80])
def test_nested_restore(keys):
    times = {k: ((k, 100000 + k), k + 1) for k in keys}
    state = SimpleNamespace(
        _snapshot_times=times.copy(),
        _transaction_trace_cache={},
        make_request=lambda method, params: True,
    )
    # Reverting a child must leave its older parent available, in insertion order.
    for cut in sorted(keys, reverse=True):
        state._transaction_trace_cache["cached"] = True
        ZevmProvider.restore(state, hex(cut))
        assert (state._next_time, state._offset) == times[cut]
        assert list(state._snapshot_times.items()) == [(k, times[k]) for k in keys if k < cut]
        assert not state._transaction_trace_cache


@pytest.mark.parametrize("engine", [None, "flat_lsm", "legacy_disk"])
@pytest.mark.parametrize("cache", [None, 16])
@pytest.mark.parametrize("era", [None, "era"])
@pytest.mark.parametrize("directory", [None, "data"])
@pytest.mark.parametrize("override", [False, True])
def test_options(engine, cache, era, directory, override):
    config = dict(
        storage_engine=engine,
        cache_mb=cache,
        era1_dir=era,
        datadir=directory,
        debug_shadow_rpc="http://localhost:8545",
        extra_args=["--debug-shadow-rpc=http://localhost"] if override else [],
    )
    if (engine or cache or era) and not directory:
        with pytest.raises(ValidationError, match="Set datadir"):
            ZevmConfig.model_validate(config)
    elif override:
        with pytest.raises(ValidationError, match="Configure --debug-shadow-rpc"):
            ZevmConfig.model_validate(config)
    else:
        ZevmConfig.model_validate(config)


@settings(max_examples=1000, deadline=None, derandomize=True)
@given(st.integers(0, 2**256 - 1), st.binary(max_size=32))
@example(0, b"")
@example(7, b"\x00\x45")
@example(2**256 - 1, b"\xff" * 32)
def test_storage_rpc_words(slot, value):
    requests = []

    class Recorder:
        _changed = ZevmProvider._changed

        def make_request(self, method, params):
            requests.append((method, params))
            return True

    address = "0x" + "11" * 20
    ZevmProvider.set_storage(Recorder(), address, slot, HexBytes(value))
    slot_word = "0x" + slot.to_bytes(32, "big").hex()
    value_word = "0x" + value.rjust(32, b"\x00").hex()
    assert requests == [("zevm_setStorageAt", (address, slot_word, value_word))]
