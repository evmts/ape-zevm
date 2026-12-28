import json
import os
import signal
import socket
import sys
from pathlib import Path

import pytest
from ape import networks
from ape.exceptions import ContractLogicError
from eth_abi.abi import encode
from pydantic import ValidationError

from ape_zevm import config_class, providers
from ape_zevm.config import ZevmConfig
from ape_zevm.exceptions import ZevmNotFoundError, ZevmProviderError, ZevmSubprocessError
from ape_zevm.process import NodeProcess, exclusive_listener, poll, resolve_binary
from ape_zevm.provider import ZevmForkProvider, ZevmProvider


def test_registration():
    assert config_class() is ZevmConfig
    assert ("ethereum", "local", ZevmProvider) in providers()
    assert ("ethereum", "mainnet-fork", ZevmForkProvider) in providers()
    assert ("ethereum", "sepolia-fork", ZevmForkProvider) in providers()


@pytest.mark.parametrize(
    "settings",
    [
        {"port": -1},
        {"port": 65536},
        {"request_timeout": 0},
        {"number_of_accounts": 0},
        {"fork": {"block_number": -1}},
        {"manage_process": False},
        {"extra_args": ["--port", "3"]},
        {"evm_version": "invalid"},
        {"gas_limit": 0},
        {"typo": 1},
    ],
)
def test_invalid_settings(settings):
    with pytest.raises(ValidationError):
        ZevmConfig.model_validate(settings)


def test_config_command_and_key_material(tmp_path):
    settings = dict(
        host="localhost",
        port=8901,
        binary_path=sys.executable,
        gas_limit=456,
        evm_version="prague",
        number_of_accounts=2,
        hd_path="m/44'/60'/1'/0",
        fork={"url": "http://upstream.example/rpc", "block_number": 0},
        extra_args=["--mining", "manual"],
    )
    node = networks.ethereum.mainnet_fork.get_provider("zevm", provider_settings=settings)
    try:
        args = node.build_command()
        assert args[:7] == [
            sys.executable,
            "--host",
            "localhost",
            "--port",
            "8901",
            "--block-gas-limit",
            "456",
        ]
        assert args[-6:] == [
            "--fork-url",
            settings["fork"]["url"],
            "--fork-block-number",
            "0",
            "--mining",
            "manual",
        ]
        config_file = Path(args[args.index("--config") + 1])
        schedule = json.loads(config_file.read_text())["mode"]["trusted"]["hardfork"]
        assert schedule["pragueTimestamp"] == 0 < schedule["osakaTimestamp"]
        alloc = json.loads(Path(args[args.index("--genesis") + 1]).read_text())["alloc"]
        assert list(alloc) == [node.get_test_account(i).address for i in range(2)]
        assert all(set(account) == {"balance"} for account in alloc.values())
    finally:
        node.disconnect()
    assert not config_file.exists()


def test_binary_precedence_and_missing(tmp_path, monkeypatch):
    binaries = [tmp_path / name for name in ("configured", "env", "zevm")]
    for binary in binaries:
        binary.touch(mode=0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("ZEVM_BIN", str(binaries[1]))
    assert resolve_binary(binaries[0]) == str(binaries[0])
    assert resolve_binary(None) == str(binaries[1])
    monkeypatch.delenv("ZEVM_BIN")
    assert resolve_binary(None) == str(binaries[2])
    binaries[0].chmod(0o644)
    with pytest.raises(ZevmNotFoundError, match="ZEVM_BIN"):
        resolve_binary(binaries[0])
    monkeypatch.setenv("PATH", "")
    with pytest.raises(ZevmNotFoundError, match="zig build"):
        resolve_binary(None)


def test_poll_backoff_and_deadline(monkeypatch):
    now = [0.0]
    sleeps = []

    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr("ape_zevm.process.time.monotonic", lambda: now[0])
    monkeypatch.setattr("ape_zevm.process.time.sleep", sleep)
    with pytest.raises(ZevmSubprocessError, match="ready within"):
        poll(lambda: False, 0.12)
    assert sleeps == pytest.approx([0.002, 0.004, 0.008, 0.016, 0.032, 0.05, 0.008])
    poll(lambda: True, 0.1)
    assert len(sleeps) == 7


def test_poll_never_starts_a_probe_at_the_deadline(monkeypatch):
    now = [0.0]
    attempts = []

    def sleep(delay):
        now[0] += delay

    monkeypatch.setattr("ape_zevm.process.time.monotonic", lambda: now[0])
    monkeypatch.setattr("ape_zevm.process.time.sleep", sleep)
    with pytest.raises(ZevmSubprocessError, match="ready within"):
        poll(lambda: attempts.append(now[0]) or False, 0.001)
    assert attempts == [0.0]
    assert now[0] == 0.001


def test_poll_rejects_a_success_that_arrives_too_late(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("ape_zevm.process.time.monotonic", lambda: now[0])

    def late_success():
        now[0] = 2.1
        return True

    with pytest.raises(ZevmSubprocessError, match="ready within 2s"):
        poll(late_success, 2)


def test_failed_start_captures_both_streams():
    node = NodeProcess()
    with pytest.raises(ZevmSubprocessError) as exc:
        node.start(
            [sys.executable, "-c", "import sys; print('out'); sys.exit('diagnostic')"],
            lambda _: True,
            3,
        )
    assert "out" in str(exc.value) and "diagnostic" in str(exc.value)
    assert node.child is None


def test_timeout_reaps_stubborn_child(tmp_path):
    pidfile = tmp_path / "pid"
    script = (
        "import os, signal, time, pathlib, sys; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
    )
    previous_handler = signal.getsignal(signal.SIGTERM)
    node = NodeProcess()
    with pytest.raises(ZevmSubprocessError, match="ready within"):
        node.start([sys.executable, "-c", script, str(pidfile)], lambda _: False, 1)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)
    assert signal.getsignal(signal.SIGTERM) == previous_handler
    node.stop()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ("0x08c379a0" + encode(["string"], ["denied"]).hex(), "denied"),
        ("0x4e487b71" + encode(["uint256"], [0x11]).hex(), "underflow or overflow"),
        ("0x4e487b71" + encode(["uint256"], [0xEE]).hex(), "Panic 0xee"),
        ("0xaabbccdd", "0xaabbccdd"),
        ("0x08c379a000", "Malformed revert data"),
    ],
)
def test_vm_error_decoding(data, message):
    node = networks.ethereum.local.get_provider("zevm")
    error = ValueError({"code": 3, "message": "execution reverted", "data": data})
    decoded = node.get_virtual_machine_error(error)
    assert isinstance(decoded, ContractLogicError)
    assert message in str(decoded)
    assert decoded.base_err is error


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        [],
        {},
        {"forkUrl": None, "forkFollow": False},
        {"forkUrl": 1, "forkFollow": True},
        {"forkUrl": "http://upstream.example"},
        {"forkUrl": "http://upstream.example", "forkFollow": 1},
    ],
)
def test_reset_fork_rejects_invalid_metadata(monkeypatch, metadata):
    calls = []

    def request(self, method, params=None):
        calls.append((method, params))
        return metadata if method == "zevm_metadata" else True

    monkeypatch.setattr(ZevmProvider, "make_request", request)
    provider = networks.ethereum.local.get_provider("zevm")
    provider._offset = 7
    provider._snapshot_times[1] = (None, 7)
    with pytest.raises(ZevmProviderError):
        provider.reset_fork(12)
    assert calls == [("zevm_metadata", None)]
    assert provider._offset == 7
    assert provider._snapshot_times == {1: (None, 7)}


@pytest.mark.parametrize("follow", [True, False])
def test_reset_fork_forwards_valid_metadata(monkeypatch, follow):
    calls = []
    url = "http://upstream.example"

    def request(self, method, params=None):
        calls.append((method, params))
        if method == "zevm_metadata":
            return {"forkUrl": url, "forkFollow": follow}
        return True

    monkeypatch.setattr(ZevmProvider, "make_request", request)
    provider = networks.ethereum.local.get_provider("zevm")
    provider._offset = 7
    provider._snapshot_times[1] = (None, 7)
    provider.reset_fork(12)
    assert calls == [
        ("zevm_metadata", None),
        ("zevm_reset", ({"url": url, "blockNumber": "0xc", "follow": follow},)),
    ]
    assert provider._offset == 0
    assert not provider._snapshot_times


def test_invalid_mutations():
    p = networks.ethereum.local.get_provider("zevm")
    with pytest.raises(ZevmProviderError, match="unsigned"):
        p.set_nonce("0x" + "00" * 20, -1)
    with pytest.raises(ZevmProviderError, match="32 bytes"):
        p.set_storage("0x" + "00" * 20, 0, bytes(33))


def test_full_client_and_observability_flags(tmp_path, monkeypatch):
    fake_bin = tmp_path / "zevm"
    fake_bin.write_text("#!/bin/sh\nexit 0\n")
    fake_bin.chmod(0o755)
    monkeypatch.setenv("ZEVM_BIN", str(fake_bin))

    p = networks.ethereum.local.get_provider(
        "zevm",
        provider_settings={
            "datadir": str(tmp_path / "data"),
            "storage_engine": "flat_lsm",
            "cache_mb": 256,
            "history_retention": 10064,
            "era1_dir": str(tmp_path / "era1"),
            "metrics_port": 6060,
            "debug_shadow_rpc": "http://127.0.0.1:18545",
            "debug_shadow_dump": str(tmp_path / "dump.json"),
        },
    )
    cmd = p.build_command()
    assert "--datadir" in cmd
    assert "--storage-engine" in cmd and "flat_lsm" in cmd
    assert "--cache-mb" in cmd and "256" in cmd
    assert "--history-retention" in cmd and "10064" in cmd
    assert "--era1-dir" in cmd
    assert "--metrics-port" in cmd and "6060" in cmd
    assert "--debug-shadow-rpc" in cmd
    assert "--debug-shadow-dump" in cmd


@pytest.mark.parametrize("joined", [False, True])
@pytest.mark.parametrize(
    ("flag", "settings"),
    [
        ("--block-gas-limit", {"gas_limit": 8000000}),
        ("--config", {"evm_version": "prague"}),
        ("--genesis", {"number_of_accounts": 2}),
    ],
)
def test_extra_args_reject_generated_flags(flag, settings, joined):
    extra_args = [f"{flag}=value"] if joined else [flag, "value"]
    with pytest.raises(ValidationError, match=f"Configure {flag}"):
        ZevmConfig.model_validate({**settings, "extra_args": extra_args})


def test_extra_args_keep_custom_config_and_genesis():
    extra_args = ["--config", "node.json", "--genesis=genesis.json"]
    assert ZevmConfig(extra_args=extra_args).extra_args == extra_args


def test_fixed_port_accepts_time_wait(tmp_path):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
            server, _ = listener.accept()
            server.close()
            assert client.recv(1) == b""
    with exclusive_listener("127.0.0.1", port, tmp_path / "startup.lock"):
        pass


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_fixed_port_rejects_live_listener(tmp_path, host):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(ZevmSubprocessError, match="Cannot bind"):
            with exclusive_listener("127.0.0.1", port, tmp_path / "startup.lock"):
                pytest.fail("accepted an occupied port")


def test_listener_found_after_long_output():
    script = (
        "import time; print('x' * 70000); "
        "print('listener bound address=127.0.0.1:4321 allow_engine_methods=false', flush=True); "
        "time.sleep(60)"
    )
    ports = []
    node = NodeProcess()
    try:
        node.start([sys.executable, "-c", script], lambda port: ports.append(port) is None, 3)
    finally:
        node.stop()
    assert ports == [4321]


def test_stalled_readiness_reports_node_output(tmp_path):
    fake = tmp_path / "zevm"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import socket, time\n"
        "listener = socket.create_server(('127.0.0.1', 0))\n"
        "port = listener.getsockname()[1]\n"
        "print('node diagnostic')\n"
        "print(f'listener bound address=127.0.0.1:{port} allow_engine_methods=false', flush=True)\n"
        "time.sleep(60)\n"
    )
    fake.chmod(0o755)
    node = networks.ethereum.local.get_provider(
        "zevm", provider_settings={"binary_path": str(fake), "request_timeout": 2}
    )
    with pytest.raises(ZevmSubprocessError, match="node diagnostic"):
        node.connect()
    assert node.process is None


def test_storage_engine_requires_datadir():
    with pytest.raises(ValueError, match="datadir"):
        ZevmConfig(storage_engine="flat_lsm")
