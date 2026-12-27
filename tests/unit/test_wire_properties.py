from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from ape_zevm.config import ZevmConfig
from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import ZevmProvider, endpoint, quantity

u64 = st.integers(0, 2**64 - 1)
u256 = st.integers(0, 2**256 - 1)


@given(u256)
def test_rpc_quantities_have_minimal_lowercase_encoding(value):
    encoded = quantity(value)
    assert encoded.startswith("0x") and encoded.islower()
    assert int(encoded, 16) == value
    assert len(encoded) == 2 + max(1, (value.bit_length() + 3) // 4)


@given(st.sampled_from([64, 256]), st.integers(min_value=0))
def test_unsigned_bounds_do_not_wrap(bits, excess):
    for value in (-1 - excess, (1 << bits) + excess):
        with pytest.raises(ZevmProviderError, match=f"{bits}-bit"):
            quantity(value, bits)


@given(st.ip_addresses(), st.integers(1, 65535))
def test_endpoint_round_trips_ip_and_port(address, port):
    from urllib.parse import urlsplit

    parsed = urlsplit(endpoint(str(address), port))
    assert parsed.scheme == "http" and parsed.hostname == str(address)
    assert parsed.port == port and not parsed.path


@given(st.binary(max_size=2048))
def test_code_submission_preserves_leading_zeros_and_byte_alignment(code):
    node = SimpleNamespace(_changed=Mock(return_value=True))
    assert ZevmProvider.set_code(node, "addr", code)
    node._changed.assert_called_once_with("zevm_setCode", "addr", "0x" + code.hex())


@given(st.binary(min_size=33, max_size=256), u256)
def test_overlong_storage_never_truncates_or_sends(value, slot):
    node = SimpleNamespace(_changed=Mock())
    with pytest.raises(ZevmProviderError, match="32 bytes"):
        ZevmProvider.set_storage(node, "addr", slot, value)
    node._changed.assert_not_called()


@given(u64, st.one_of(st.none(), u64))
def test_mining_preserves_count_and_optional_interval(count, interval):
    node = SimpleNamespace(_changed=Mock())
    ZevmProvider.mine(node, count, interval)
    method, *args = node._changed.call_args.args
    assert method == "evm_mine"
    assert [int(arg, 16) for arg in args] == ([count] if interval is None else [count, interval])


@given(u256, u64, u64, u64)
def test_snapshot_round_trip_recovers_time_from_padded_binary_id(key, head, stamp, offset):
    node = SimpleNamespace(
        _next_time=(head, stamp),
        _offset=offset,
        _snapshot_times={},
        _transaction_trace_cache={},
        make_request=Mock(side_effect=[f"0x{key:064X}", True]),
    )
    ZevmProvider.snapshot(node)
    node._offset, node._next_time = offset + 1, None
    ZevmProvider.restore(node, key.to_bytes(32, "big"))
    node.make_request.assert_called_with("evm_revert", [hex(key)])
    assert (node._next_time, node._offset) == ((head, stamp), offset)
    assert not node._snapshot_times


@given(st.text(min_size=1).filter(lambda host: host not in ("127.0.0.1", "::1", "localhost")))
def test_managed_node_rejects_other_hosts(host):
    with pytest.raises(ValidationError, match="loopback"):
        ZevmConfig.model_validate({"host": host})


@given(st.integers(0, 2**64 - 1), st.booleans())
def test_reset_keeps_follow_policy_and_entire_block_number(block, follow):
    url = "http://localhost:8545/rpc"
    node = SimpleNamespace(
        make_request=Mock(return_value={"forkUrl": url, "forkFollow": follow}),
        _changed=Mock(),
        _snapshot_times={},
        _transaction_trace_cache={},
    )
    ZevmProvider.reset_fork(node, block)
    node._changed.assert_called_once_with(
        "zevm_reset", {"url": url, "blockNumber": hex(block), "follow": follow}
    )


@given(st.lists(st.sampled_from(["paris", "shanghai", "cancun", "prague", "osaka"])))
def test_hardfork_selection_does_not_leak_between_configurations(versions):
    order = ["paris", "shanghai", "cancun", "prague", "osaka"]
    for version in versions:
        schedule = ZevmConfig.model_validate({"evm_version": version}).hardfork_schedule()
        active = {key for key, value in schedule.items() if value == 0}
        assert active == {f"{name}Timestamp" for name in order[1 : order.index(version) + 1]}
        assert len(schedule) == 4 and set(schedule.values()) <= {0, 2**63 - 1}
    assert ZevmConfig().hardfork_schedule() == {}
