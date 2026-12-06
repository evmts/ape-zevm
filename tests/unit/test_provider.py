import json
import os
import signal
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
from ape_zevm.process import NodeProcess, poll, resolve_binary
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


def test_storage_engine_requires_datadir():
    with pytest.raises(ValueError, match="datadir"):
        ZevmConfig(storage_engine="flat_lsm")
