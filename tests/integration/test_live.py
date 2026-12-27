import os
import socket
from contextlib import contextmanager
from urllib.parse import urlparse

import pytest
from ape import networks
from ape.exceptions import ContractLogicError
from eth_abi.abi import encode
from hexbytes import HexBytes

from ape_zevm.exceptions import ZevmProviderError, ZevmSubprocessError
from benchmarks.bench_vs_anvil import deploy_call, transaction


@contextmanager
def connected(network=None, **settings):
    network = network or networks.ethereum.local
    with network.use_provider(
        "zevm", provider_settings=settings, disconnect_after=True
    ) as provider:
        yield provider


def test_signed_ape_transfer_deployment_and_shutdown():
    with connected() as p:
        child = p.process
        assert p.is_connected and p.chain_id == 31337
        addr = urlparse(p.uri)
        sender, recipient = (p.get_test_account(i) for i in range(2))
        balance = recipient.balance
        receipt = sender.transfer(recipient, 100, gas_limit=21000)
        assert receipt.status == 1 and recipient.balance == balance + 100
        assert int(deploy_call(p.web3, sender.address), 16) == 42
        pools = p._session.get_adapter(p.uri).poolmanager.pools
        (key,) = pools.keys()
        pool = pools[key]
        assert pool.num_connections == 1 and pool.num_requests > 5
    assert child.poll() is not None and not p.is_connected
    with pytest.raises(ProcessLookupError):
        os.kill(child.pid, 0)
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection((addr.hostname, addr.port), timeout=1)


def test_state_time_mining_and_snapshot():
    with connected() as p:
        addr = p.web3.eth.accounts[0]
        start = p.snapshot()
        timestamp = p.pending_timestamp + 600
        p.set_timestamp(timestamp)
        after_set = p.snapshot()
        assert p.pending_timestamp == timestamp
        p.mine()
        assert p.get_block("latest").timestamp == timestamp
        p.restore(after_set)
        assert p.pending_timestamp == timestamp
        p.mine(3, interval=7)
        assert p.get_block("latest").timestamp == timestamp + 14
        assert p.increase_time(1000) == 1000
        p.set_balance(addr, 12)
        p.set_code(addr, "0x602a")
        p.set_storage(addr, 2, HexBytes("0x45"))
        p.set_nonce(addr, 7)
        assert p.get_balance(addr) == 12 and p.get_nonce(addr) == 7
        assert p.get_code(addr) == bytes.fromhex("602a")
        assert int.from_bytes(p.get_storage(addr, 2), "big") == 0x45
        p.set_storage(addr, 2, HexBytes(b""))
        assert p.get_storage(addr, 2) == bytes(32)
        p.set_storage(addr, 2, HexBytes(b"\x00\x45"))
        assert p.get_storage(addr, 2) == (0x45).to_bytes(32, "big")
        p.restore(start)
        assert p.get_balance(addr) == 10_000 * 10**18 and p.get_nonce(addr) == 0
        assert p.get_code(addr) == b"" and int.from_bytes(p.get_storage(addr, 2), "big") == 0
        with pytest.raises(ZevmProviderError, match="snapshot"):
            p.restore(start)
        # A rejected child revert must leave the next scheduled block intact.
        scheduled = p.pending_timestamp + 600
        p.set_timestamp(scheduled)
        with pytest.raises(ZevmProviderError, match="snapshot"):
            p.restore(after_set)
        assert p.pending_timestamp == scheduled
        p.mine()
        assert p.get_block("latest").timestamp == scheduled
        p.auto_mine = False
        assert p.auto_mine is False
        p.auto_mine = True
        assert p.auto_mine is True


def test_impersonation_and_relock():
    with connected() as p:
        addr = "0x" + "42" * 20
        target = p.web3.eth.accounts[1]
        p.set_balance(addr, 10**18)
        initial = p.get_balance(target)
        tx = transaction(addr, to=target, value="0x1", gas="0x5208")
        assert p.unlock_account(addr)
        tx_hash = p.make_request("eth_sendTransaction", [tx])
        assert p.make_request("eth_getTransactionReceipt", [tx_hash])["from"].lower() == addr
        assert p.get_balance(target) == initial + 1
        assert p.relock_account(addr)
        with pytest.raises(ZevmProviderError, match="eth_sendTransaction"):
            p.make_request("eth_sendTransaction", [tx])


@pytest.mark.parametrize(
    ("selector", "types", "values", "reason"),
    [
        ("08c379a0", ["string"], ["access denied"], "access denied"),
        ("4e487b71", ["uint256"], [0x12], "Division by zero"),
    ],
)
def test_live_revert(selector, types, values, reason):
    with connected() as p:
        addr = "0x" + "42" * 20
        data = bytes.fromhex(selector) + encode(types, values)
        size = len(data)
        p.set_code(addr, bytes.fromhex(f"60{size:02x}600c60003960{size:02x}6000fd") + data)
        with pytest.raises(ContractLogicError, match=reason):
            p.make_request("eth_call", [{"to": addr, "data": "0x"}, "latest"])


def test_custom_wallet_hardfork_and_gas_limit():
    with connected(
        number_of_accounts=2, hd_path="m/44'/60'/1'/0", gas_limit=8000000, evm_version="prague"
    ) as p:
        addr = p.get_test_account(1).address
        assert p.get_balance(addr) == 10_000 * 10**18
        assert addr not in p.web3.eth.accounts
        assert p.make_request("zevm_nodeInfo")["hardFork"] == "prague"
        assert p.max_gas == 8000000


def test_external_attach_port_collision_and_fork():
    with connected() as source:
        port = urlparse(source.uri).port
        other = networks.ethereum.local.get_provider(
            "zevm",
            provider_settings={"manage_process": False, "port": port, "binary_path": "/absent"},
        )
        other.connect()
        try:
            assert other.process is None and other.chain_id == source.chain_id
        finally:
            other.disconnect()
        with pytest.raises(ZevmSubprocessError, match="Cannot bind"):
            with connected(port=port):
                pytest.fail("second process bound to the occupied port")
        assert source.is_connected
        target = "0x" + "22" * 20
        sender = source.web3.eth.accounts[0]
        for value in ("0x1", "0x2"):
            source.make_request(
                "eth_sendTransaction", [transaction(sender, to=target, gas="0x5208", value=value)]
            )
        assert source.get_balance(target) == 3
        with pytest.raises(ZevmProviderError, match="Connect to a fork"):
            source.reset_fork(1)
        assert source.get_balance(target) == 3
        with connected(
            networks.ethereum.mainnet_fork, fork={"url": source.uri, "block_number": 1}
        ) as fork:
            meta = fork.make_request("zevm_metadata")
            assert meta["forking"] and meta["forkBlockNumber"] == "0x1"
            assert fork.get_balance(target) == 1
            key = fork.snapshot()
            fork.reset_fork(2)
            assert fork.make_request("zevm_metadata")["forkBlockNumber"] == "0x2"
            assert fork.get_balance(target) == 3
            with pytest.raises(ZevmProviderError, match="snapshot"):
                fork.restore(key)


@pytest.mark.parametrize("terminate_parent", [True, False])
def test_interpreter_exit_reaps_child(tmp_path, terminate_parent):
    import subprocess
    import sys

    pidfile = tmp_path / "child.pid"
    script = """
import os, signal, sys
from pathlib import Path
from ape_zevm.process import NodeProcess, resolve_binary
node = NodeProcess()
node.start([resolve_binary(None), "--port", "0"], lambda port: True, 5)
Path(sys.argv[1]).write_text(str(node.child.pid))
if sys.argv[2] == "True":
    os.kill(os.getpid(), signal.SIGTERM)
"""
    parent = subprocess.run(
        [sys.executable, "-c", script, str(pidfile), str(terminate_parent)], timeout=30
    )
    assert parent.returncode == (143 if terminate_parent else 0)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)


def test_manual_mining_defers_transfer_until_explicit_block():
    with connected() as p:
        sender, recipient = p.web3.eth.accounts[:2]
        initial = p.get_balance(recipient)
        height = p.web3.eth.block_number
        p.auto_mine = False
        tx = transaction(sender, to=recipient, value="0x5", gas="0x5208")
        tx_hash = p.make_request("eth_sendTransaction", [tx])
        assert p.make_request("eth_getTransactionReceipt", [tx_hash]) is None
        assert p.get_balance(recipient) == initial
        p.mine()
        receipt = p.make_request("eth_getTransactionReceipt", [tx_hash])
        assert int(receipt["blockNumber"], 16) == height + 1
        assert int(receipt["status"], 16) == 1 and p.get_balance(recipient) == initial + 5


def test_nested_reverts_restore_distinct_storage_generations():
    with connected() as p:
        addr = p.web3.eth.accounts[0]
        parent = p.snapshot()
        p.set_storage(addr, 17, HexBytes("0xff"))
        child = p.snapshot()
        p.set_storage(addr, 17, HexBytes("0x1234"))
        assert int.from_bytes(p.get_storage(addr, 17), "big") == 0x1234
        p.restore(int(child, 16).to_bytes(32, "big"))
        assert int.from_bytes(p.get_storage(addr, 17), "big") == 255
        p.restore(int(parent, 16))
        assert p.get_storage(addr, 17) == bytes(32)


def test_attached_writer_disconnect_leaves_owner_state_and_process_alive():
    with connected() as owner:
        addr = owner.web3.eth.accounts[1]
        other = networks.ethereum.local.get_provider(
            "zevm", provider_settings={"manage_process": False, "port": urlparse(owner.uri).port}
        )
        other.connect()
        try:
            other.set_balance(addr, 321)
            assert owner.get_balance(addr) == 321
            owner.set_nonce(addr, 7)
            assert other.get_nonce(addr) == 7
        finally:
            other.disconnect()
        owner.mine()
        assert owner.get_balance(addr) == 321 and owner.process.poll() is None


def test_replaced_runtime_is_visible_to_calls_and_revert():
    with connected() as p:
        addr = "0x" + "42" * 20

        def read():
            return int(p.make_request("eth_call", [{"to": addr, "data": "0x"}, "latest"]), 16)

        p.set_code(addr, "0x602a60005260206000f3")
        assert read() == 42
        key = p.snapshot()
        p.set_code(addr, "0x600760005260206000f3")
        assert read() == 7
        p.restore(key)
        assert read() == 42


def test_scheduled_time_is_consumed_once_across_separate_mines():
    with connected() as p:
        scheduled = p.pending_timestamp + 3600
        p.pending_timestamp = scheduled
        p.mine()
        assert p.get_block("latest").timestamp == scheduled
        assert p.pending_timestamp == scheduled + 1
        p.mine()
        assert p.get_block("latest").timestamp > scheduled
