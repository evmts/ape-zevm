from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import requests
from ape import networks
from ape_ethereum.provider import Web3Provider

from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import Web3Revert, ZevmProvider


class State:
    _changed = ZevmProvider._changed
    auto_mine = ZevmProvider.auto_mine
    pending_timestamp = ZevmProvider.pending_timestamp
    set_timestamp = ZevmProvider.set_timestamp

    def __init__(self):
        self.make_request = Mock(return_value=True)
        self.web3 = SimpleNamespace(eth=SimpleNamespace(block_number=4), provider=Mock())
        self._next_time = (4, 800)
        self._offset = 12
        self._snapshot_times = {1: (None, 1)}
        self._transaction_trace_cache = {"trace": 1}

    def assert_unchanged(self):
        assert self._next_time == (4, 800)
        assert self._offset == 12
        assert self._snapshot_times == {1: (None, 1)}
        assert self._transaction_trace_cache == {"trace": 1}


def test_unpinned_reset_skips_metadata_and_drops_chain_state():
    state = State()
    ZevmProvider.reset_fork(state)
    state.make_request.assert_called_once_with("zevm_reset", ())
    assert state._next_time is None and state._offset == 0
    assert not state._snapshot_times and not state._transaction_trace_cache


def test_rejected_reset_preserves_chain_state():
    state = State()
    state.make_request.side_effect = [{"forkUrl": "http://node", "forkFollow": False}, False]
    with pytest.raises(ZevmProviderError, match="zevm_reset"):
        ZevmProvider.reset_fork(state, 0)
    state.assert_unchanged()


def test_reset_overflow_never_reaches_mutating_rpc():
    state = State()
    state.make_request.return_value = {"forkUrl": "http://node", "forkFollow": True}
    with pytest.raises(ZevmProviderError, match="64-bit"):
        ZevmProvider.reset_fork(state, 2**64)
    state.make_request.assert_called_once_with("zevm_metadata")
    state.assert_unchanged()


def test_rejected_schedule_preserves_previous_timestamp():
    state = State()
    state.make_request.return_value = False
    with pytest.raises(ZevmProviderError, match="evm_setNextBlockTimestamp"):
        state.pending_timestamp = 900
    state.assert_unchanged()


def test_schedule_tracks_current_head():
    state = State()
    state.web3.eth.block_number = 5
    state.pending_timestamp = 900
    state.make_request.assert_called_once_with("evm_setNextBlockTimestamp", ("0x384",))
    assert state._next_time == (5, 900)


def test_increase_adopts_cumulative_server_offset():
    state = State()
    state.make_request.return_value = "0x30"
    assert ZevmProvider.increase_time(state, 7) == state._offset == 48
    state.make_request.assert_called_once_with("evm_increaseTime", ["0x7"])


@pytest.mark.parametrize("reply", [None, True, 10, "", "10", "0x", "0x-1", "0x2\n", hex(2**64)])
def test_malformed_time_response_keeps_previous_offset(reply):
    state = State()
    state.make_request.return_value = reply
    with pytest.raises(ZevmProviderError, match="evm_increaseTime"):
        ZevmProvider.increase_time(state, 7)
    state.assert_unchanged()


def test_failed_time_request_keeps_local_offset():
    state = State()
    state.make_request.side_effect = ZevmProviderError("offline")
    with pytest.raises(ZevmProviderError, match="offline"):
        ZevmProvider.increase_time(state, 10)
    state.assert_unchanged()


def test_mining_zero_interval_is_not_omitted():
    state = State()
    ZevmProvider.mine(state)
    ZevmProvider.mine(state, 2, interval=0)
    assert state.make_request.call_args_list == [
        call("evm_mine", ("0x1",)),
        call("evm_mine", ("0x2", "0x0")),
    ]


def test_automine_read_rejects_numeric_boolean():
    state = State()
    state.make_request.return_value = 1
    with pytest.raises(ZevmProviderError, match="Invalid automine"):
        _ = state.auto_mine


def test_automine_write_requires_explicit_acknowledgement():
    state = State()
    state.make_request.return_value = "true"
    with pytest.raises(ZevmProviderError, match="zevm_setAutomine"):
        state.auto_mine = False
    state.make_request.assert_called_once_with("zevm_setAutomine", (False,))


def test_snapshot_preserves_wire_spelling_and_indexes_numeric_id():
    state = State()
    state.make_request.return_value = "0x00AF"
    assert ZevmProvider.snapshot(state) == "0x00AF"
    assert state._snapshot_times == {1: (None, 1), 175: ((4, 800), 12)}


@pytest.mark.parametrize("reply", [1, "0x", "0x12\n", "123", "-0x1", None, hex(2**256)])
def test_bad_snapshot_never_writes_history(reply):
    state = State()
    state.make_request.return_value = reply
    with pytest.raises(ZevmProviderError, match="Invalid snapshot"):
        ZevmProvider.snapshot(state)
    state.assert_unchanged()


@pytest.mark.parametrize(
    "key", [True, False, None, "0x", "0X01", "0xFF\n", "123", "-0x1", hex(2**256), 2**256]
)
def test_invalid_restore_id_never_dispatches_or_changes_caches(key):
    state = State()
    with pytest.raises(ZevmProviderError):
        ZevmProvider.restore(state, key)
    state.make_request.assert_not_called()
    state.assert_unchanged()


def test_padded_restore_preserves_wire_spelling_but_prunes_numerically():
    state = State()
    state._snapshot_times.update({175: ((2, 50), 9), 176: (None, 3)})
    ZevmProvider.restore(state, "0x00AF")
    state.make_request.assert_called_once_with("evm_revert", ["0x00AF"])
    assert state._snapshot_times == {1: (None, 1)}
    assert (state._next_time, state._offset) == ((2, 50), 9)
    assert not state._transaction_trace_cache


def test_oversize_binary_restore_fails_before_dispatch():
    state = State()
    with pytest.raises(ZevmProviderError, match="256-bit"):
        ZevmProvider.restore(state, b"\x01" + bytes(32))
    state.make_request.assert_not_called()
    state.assert_unchanged()


def test_rpc_materializes_single_use_parameters_in_order():
    state = State()
    request = state.web3.provider.make_request
    request.return_value = {"result": None}
    assert ZevmProvider._make_request(state, "method", iter([0, False, "x"])) is None
    request.assert_called_once_with("method", [0, False, "x"])


def test_missing_result_is_distinct_from_null():
    state = State()
    state.web3.provider.make_request.return_value = {"id": 1}
    with pytest.raises(ZevmProviderError, match="eth_call response is missing result"):
        ZevmProvider._make_request(state, "eth_call")


def test_rpc_transport_error_keeps_method_and_cause():
    state = State()
    failure = requests.Timeout("slow")
    state.web3.provider.make_request.side_effect = failure
    with pytest.raises(ZevmProviderError, match="eth_call transport failure") as caught:
        ZevmProvider._make_request(state, "eth_call")
    assert caught.value.__cause__ is failure


def test_rpc_revert_transports_data_even_with_conflicting_result():
    state = State()
    state.web3.provider.make_request.return_value = {
        "result": "ignored",
        "error": {"message": "ReVeRt", "data": "0x01"},
    }
    with pytest.raises(Web3Revert) as caught:
        ZevmProvider._make_request(state, "eth_call")
    assert caught.value.data == "0x01"


@pytest.fixture
def pending(monkeypatch):
    provider = networks.ethereum.local.get_provider("zevm")
    block = Mock(number=10, timestamp=500)
    block.model_copy.side_effect = lambda update: SimpleNamespace(**update)
    monkeypatch.setattr(Web3Provider, "get_block", lambda self, key: block)
    monkeypatch.setattr("ape_zevm.provider.time", SimpleNamespace(time=lambda: 450.75))
    provider._offset = 60
    try:
        yield provider, block
    finally:
        provider.disconnect()


def test_latest_block_bypasses_pending_adjustment(pending):
    provider, block = pending
    provider._next_time = (10, 700)
    assert provider.get_block("latest") is block
    block.model_copy.assert_not_called()


def test_pending_schedule_overrides_wall_clock_without_mutating_head(pending):
    provider, block = pending
    provider._next_time = (10, 505)
    assert provider.pending_timestamp == 505
    assert block.timestamp == 500


def test_stale_schedule_falls_back_to_adjusted_clock(pending):
    provider, _ = pending
    provider._next_time = (9, 700)
    assert provider.pending_timestamp == 510


def test_pending_never_regresses_when_head_is_ahead_of_wall_clock(pending):
    provider, _ = pending
    provider._offset = 0
    assert provider.pending_timestamp == 501
