"""Build ZEVM commands with a stand-in executable and synthetic account records."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from ape.utils.testing import DEFAULT_TEST_HD_PATH
from pydantic import ValidationError

from ape_zevm.config import U64_MAX, ZevmConfig
from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import ZevmProvider


class Command:
    build_command = ZevmProvider.build_command
    _fork_url = ZevmProvider._fork_url
    _config_file = ZevmProvider._config_file
    _directory = None

    def __init__(self, **overrides):
        self.settings = ZevmConfig.model_validate({"binary_path": sys.executable, **overrides})
        self._derive_accounts = Mock()


def test_default_command_leaves_node_policy_and_wallet_to_zevm():
    node = Command()
    assert node.build_command() == [sys.executable, "--host", "127.0.0.1", "--port", "0"]
    assert node._directory is None
    node._derive_accounts.assert_not_called()


def test_local_block_pin_requires_explicit_fork_url_even_at_genesis():
    node = Command(fork={"block_number": 0})
    with pytest.raises(ZevmProviderError, match="Set fork.url"):
        node.build_command()


def test_unpinned_fork_omits_block_flag_and_preserves_query_string():
    url = "https://example.org/rpc?network=1&mode=latest"
    args = Command(fork={"url": url}).build_command()
    assert args[-2:] == ["--fork-url", url]
    assert "--fork-block-number" not in args


def test_zero_retention_is_not_treated_as_an_unset_value():
    assert Command(history_retention=0).build_command()[-2:] == ["--history-retention", "0"]


def test_maximum_block_and_gas_quantities_are_decimal_not_rpc_hex():
    args = Command(
        fork={"url": "http://localhost:8100", "block_number": U64_MAX}, gas_limit=U64_MAX
    ).build_command()
    for flag in ("--block-gas-limit", "--fork-block-number"):
        assert args[args.index(flag) + 1] == str(U64_MAX)


def test_storage_and_shadow_paths_expand_home_without_splitting_spaces(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    args = Command(
        datadir="~/node state",
        era1_dir="~/era files",
        debug_shadow_dump="~/shadow output.json",
    ).build_command()
    assert args[-6:] == [
        "--datadir",
        str(tmp_path / "node state"),
        "--era1-dir",
        str(tmp_path / "era files"),
        "--debug-shadow-dump",
        str(tmp_path / "shadow output.json"),
    ]


def test_custom_config_and_genesis_remain_opaque_argument_tokens():
    extra = ["--config", "custom node.json", "--genesis=genesis file.json", "--mining", "manual"]
    node = Command(extra_args=extra)
    first = node.build_command()
    first.pop()
    assert node.build_command()[-len(extra) :] == extra
    assert node._directory is None


def test_full_schedule_replaces_existing_config_when_rebuilding_command():
    node = Command(evm_version="paris")
    try:
        args = node.build_command()
        path = Path(args[args.index("--config") + 1])
        before = json.loads(path.read_text())["mode"]["trusted"]["hardfork"]
        assert len(before) == 4 and set(before.values()) == {2**63 - 1}
        node.settings = ZevmConfig(binary_path=Path(sys.executable), evm_version="osaka")
        rebuilt = node.build_command()
        assert rebuilt[rebuilt.index("--config") + 1] == str(path)
        after = json.loads(path.read_text())["mode"]["trusted"]["hardfork"]
        assert after == {name: 0 for name in before}
    finally:
        if node._directory:
            node._directory.cleanup()


def test_trailing_slashes_on_default_wallet_path_do_not_trigger_account_generation():
    node = Command(hd_path=f"{DEFAULT_TEST_HD_PATH}///")
    assert "--genesis" not in node.build_command()
    node._derive_accounts.assert_not_called()


def test_custom_genesis_funds_each_derived_address_with_the_default_balance():
    node = Command(number_of_accounts=2)
    addresses = ["0x" + "01" * 20, "0x" + "02" * 20]
    node._derive_accounts.return_value = [(address, "unused") for address in addresses]
    try:
        args = node.build_command()
        node._derive_accounts.assert_called_once_with(0, 2)
        path = Path(args[args.index("--genesis") + 1])
        expected = {address: {"balance": hex(10_000 * 10**18)} for address in addresses}
        assert json.loads(path.read_text()) == {"alloc": expected}
    finally:
        if node._directory:
            node._directory.cleanup()


@pytest.mark.parametrize("index", [-1, 2])
def test_wallet_bounds_are_checked_before_derivation(index):
    node = Command(number_of_accounts=2)
    with pytest.raises(ZevmProviderError, match="outside the configured wallet"):
        ZevmProvider.get_test_account(node, index)
    node._derive_accounts.assert_not_called()


def test_account_lookup_derives_only_the_requested_index_and_registers_it_with_ape():
    node = Command(number_of_accounts=5)
    node._derive_accounts.return_value = [("address", "opaque")]
    init = Mock()
    node.account_manager = SimpleNamespace(test_accounts=SimpleNamespace(init_test_account=init))
    account = ZevmProvider.get_test_account(node, 4)
    node._derive_accounts.assert_called_once_with(4, 1)
    init.assert_called_once_with(4, "address", "opaque")
    assert account is init.return_value


def test_lazy_derivation_failure_becomes_an_actionable_provider_exception(monkeypatch):
    failure = ValueError("bad path")

    def failing_iterator(*args):
        yield "first", "opaque"
        raise failure

    monkeypatch.setattr("ape_zevm.provider.generate_dev_accounts", failing_iterator)
    with pytest.raises(ZevmProviderError, match="Check mnemonic and hd_path") as caught:
        ZevmProvider._derive_accounts(Command(), 0, 2)
    assert caught.value.__cause__ is failure


def test_reserved_flag_diagnostic_identifies_first_conflict_in_argument_order():
    with pytest.raises(ValidationError, match="Configure --metrics-port=8080"):
        Command(extra_args=["--mining", "manual", "--metrics-port=8080", "--port=123"])
