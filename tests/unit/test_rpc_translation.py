"""Check public mutation calls and Web3-to-Ape error conversion without a live node."""

from unittest.mock import Mock, call

import pytest
from ape import networks
from ape.exceptions import ContractLogicError
from ape_ethereum.provider import Web3Provider
from eth_abi.abi import encode

from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import Web3Revert, ZevmProvider

ADDRESS = "0x" + "ab" * 20


@pytest.fixture
def node(monkeypatch):
    provider = networks.ethereum.local.get_provider("zevm")
    request = Mock(return_value=True)
    monkeypatch.setattr(ZevmProvider, "make_request", request)
    try:
        yield provider, request
    finally:
        provider.disconnect()


def test_balance_accepts_full_word_while_nonce_is_limited_to_64_bits(node):
    provider, request = node
    provider.set_balance(ADDRESS, 2**256 - 1)
    with pytest.raises(ZevmProviderError, match="64-bit"):
        provider.set_nonce(ADDRESS, 2**64)
    request.assert_called_once_with("zevm_setBalance", (ADDRESS, "0x" + "f" * 64))


def test_invalid_bytecode_is_rejected_locally_with_original_decode_error(node):
    provider, request = node
    with pytest.raises(ZevmProviderError, match="Invalid contract bytecode") as caught:
        provider.set_code(ADDRESS, "0xzz")
    assert isinstance(caught.value.__cause__, ValueError)
    request.assert_not_called()


def test_odd_length_bytecode_is_encoded_as_bytes_not_a_quantity(node):
    provider, request = node
    assert provider.set_code(ADDRESS, "0xABC")
    request.assert_called_once_with("zevm_setCode", (ADDRESS, "0x0abc"))


def test_out_of_range_slot_cannot_extend_a_storage_word(node):
    provider, request = node
    with pytest.raises(ZevmProviderError, match="256-bit"):
        provider.set_storage(ADDRESS, 2**256, b"")
    request.assert_not_called()


def test_impersonation_stop_rejection_is_reported_with_the_correct_rpc(node):
    provider, request = node
    request.side_effect = [True, False]
    assert provider.unlock_account(ADDRESS)
    with pytest.raises(ZevmProviderError, match="zevm_stopImpersonatingAccount"):
        provider.relock_account(ADDRESS)
    assert request.call_args_list == [
        call("zevm_impersonateAccount", (ADDRESS,)),
        call("zevm_stopImpersonatingAccount", (ADDRESS,)),
    ]


def test_invalid_interval_does_not_partially_mine_requested_blocks(node):
    provider, request = node
    with pytest.raises(ZevmProviderError, match="64-bit"):
        provider.mine(2, interval=-1)
    request.assert_not_called()


def test_recycled_snapshot_id_replaces_previous_generation_of_time_state(node):
    provider, request = node
    request.side_effect = ["0x0A", "0xa", True]
    provider._offset = 12
    provider.snapshot()
    provider._offset = 16
    provider._next_time = (7, 500)
    provider.snapshot()
    provider._offset = 20
    provider._next_time = None
    provider.restore(10)
    assert (provider._next_time, provider._offset) == ((7, 500), 16)
    assert not provider._snapshot_times


def test_failed_restore_transport_keeps_snapshot_available_for_retry(node):
    provider, request = node
    request.side_effect = ["0x1", ZevmProviderError("transport failure"), True]
    provider._offset = 2
    key = provider.snapshot()
    provider._offset = 9
    with pytest.raises(ZevmProviderError, match="transport failure"):
        provider.restore(key)
    assert provider._offset == 9
    provider.restore(key)
    assert provider._offset == 2


def test_wrapped_web3_rpc_response_detects_revert_by_code_without_message_prefix(node):
    provider, _ = node
    error = RuntimeError("outer wrapper")
    error.rpc_response = {"error": {"code": 3, "message": "custom failure"}}
    decoded = provider.get_virtual_machine_error(error)
    assert isinstance(decoded, ContractLogicError)
    assert "custom failure" in str(decoded)
    assert decoded.base_err is error


def test_explicit_error_payload_takes_precedence_over_generic_rpc_response(node):
    provider, _ = node
    error = ValueError({"code": 3, "message": "specific reason"})
    error.rpc_response = {"error": {"code": 3, "message": "generic reason"}}
    decoded = provider.get_virtual_machine_error(error)
    assert "specific reason" in str(decoded)
    assert "generic reason" not in str(decoded)


def test_web3_data_attribute_decodes_unicode_reason_without_rpc_response(node):
    provider, _ = node
    reason = "échec – 失敗"
    payload = "0x08c379a0" + encode(["string"], [reason]).hex()
    error = Web3Revert("call failed", data=payload)
    decoded = provider.get_virtual_machine_error(error)
    assert isinstance(decoded, ContractLogicError)
    assert reason in str(decoded)


def test_empty_revert_bytes_preserve_the_text_reason(node):
    provider, _ = node
    error = ValueError({"message": "execution reverted: awaiting approval", "data": "0x"})
    decoded = provider.get_virtual_machine_error(error)
    assert isinstance(decoded, ContractLogicError)
    assert "awaiting approval" in str(decoded)


def test_invalid_hex_in_revert_payload_stays_a_contract_logic_error(node):
    provider, _ = node
    error = Web3Revert("failed", data="0xNOTHEX")
    decoded = provider.get_virtual_machine_error(error)
    assert isinstance(decoded, ContractLogicError)
    assert "Malformed revert data 0xNOTHEX" in str(decoded)
    assert decoded.base_err is error


@pytest.mark.parametrize("payload", [None, "unavailable", 1, []])
def test_malformed_nested_error_delegates_to_ape(node, monkeypatch, payload):
    provider, _ = node
    fallback = Mock()
    monkeypatch.setattr(Web3Provider, "get_virtual_machine_error", fallback)
    error = RuntimeError("outer error")
    error.rpc_response = {"error": payload}
    assert provider.get_virtual_machine_error(error) is fallback.return_value
    fallback.assert_called_once_with(error)


def test_non_revert_vm_errors_are_delegated_to_ape_with_context(node, monkeypatch):
    provider, _ = node
    fallback = Mock()
    monkeypatch.setattr(Web3Provider, "get_virtual_machine_error", fallback)
    error = ValueError({"code": -32000, "message": "insufficient funds"})
    transaction = object()
    result = provider.get_virtual_machine_error(error, txn=transaction)
    fallback.assert_called_once_with(error, txn=transaction)
    assert result is fallback.return_value
