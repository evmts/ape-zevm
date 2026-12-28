"""Run with python benchmarks/bench_vs_anvil.py --rounds 5."""

from __future__ import annotations

import argparse
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import requests
from ape import networks
from web3 import HTTPProvider, Web3

from ape_zevm.process import poll

# Initcode returns the ten-byte runtime, which returns uint256(42).
INIT = "0x600a600c600039600a6000f3602a60005260206000f3"
GAS_PRICE = "0x77359400"


@contextmanager
def anvil_node() -> Iterator[Web3]:
    binary = shutil.which("anvil")
    if not binary:
        raise RuntimeError("Install Foundry and place anvil on PATH")
    with tempfile.TemporaryDirectory() as directory, requests.Session() as session:
        session.trust_env = False
        path = Path(directory) / "node.log"
        with (
            path.open("wb") as log,
            subprocess.Popen(
                [binary, "--port", "0", "--hardfork", "cancun"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            ) as child,
        ):
            web3 = None

            def ready():
                nonlocal web3
                if child.poll() is not None:
                    raise RuntimeError(f"Anvil exited with status {child.returncode}")
                if web3 is None:
                    match = re.search(rb"Listening on 127\.0\.0\.1:(\d+)", path.read_bytes())
                    if not match:
                        return False
                    uri = f"http://127.0.0.1:{int(match[1])}"
                    web3 = Web3(
                        HTTPProvider(
                            uri,
                            session=session,
                            request_kwargs={"timeout": 10},
                            exception_retry_configuration=None,
                        )
                    )
                return web3.is_connected()

            try:
                poll(ready, 10)
                assert web3 is not None
                yield web3
            finally:
                session.close()
                child.terminate()
                try:
                    child.wait(0.35)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


@contextmanager
def zevm_node(provider) -> Iterator[Web3]:
    try:
        provider.connect()
        yield provider.web3
    finally:
        provider.disconnect()


def rpc(web3, method, params):
    reply = web3.provider.make_request(method, params)
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]


def transaction(sender, **fields):
    return {"from": sender, "gasPrice": GAS_PRICE, **fields}


def mined_receipt(web3, tx_hash):
    deadline = time.monotonic() + 10
    while (receipt := rpc(web3, "eth_getTransactionReceipt", [tx_hash])) is None:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Transaction was not mined within 10 seconds: {tx_hash}")
        time.sleep(0.002)
    if int(receipt["status"], 16) != 1:
        raise RuntimeError(f"Transaction reverted: {tx_hash}")
    return receipt


def deploy_call(web3, sender):
    tx_hash = rpc(web3, "eth_sendTransaction", [transaction(sender, data=INIT, gas="0x30d40")])
    receipt = mined_receipt(web3, tx_hash)
    return rpc(web3, "eth_call", [{"to": receipt["contractAddress"], "data": "0x"}, "latest"])


def measure(start: Callable) -> list[float]:
    before = time.perf_counter_ns()
    with start() as web3:
        boot = time.perf_counter_ns() - before
        sender, recipient = web3.eth.accounts[:2]
        before = time.perf_counter_ns()
        for _ in range(100):
            key = rpc(web3, "evm_snapshot", [])
            if rpc(web3, "evm_revert", [key]) is not True:
                raise RuntimeError("Snapshot restore failed")
        snapshots = time.perf_counter_ns() - before
        balance = web3.eth.get_balance(recipient)
        transfer = transaction(sender, to=recipient, value="0x1", gas="0x5208")
        before = time.perf_counter_ns()
        for _ in range(100):
            mined_receipt(web3, rpc(web3, "eth_sendTransaction", [transfer]))
        transfers = time.perf_counter_ns() - before
        if web3.eth.get_balance(recipient) != balance + 100:
            raise RuntimeError("Transfers did not settle")
        before = time.perf_counter_ns()
        result = deploy_call(web3, sender)
        deploy = time.perf_counter_ns() - before
        if not isinstance(result, str) or not re.fullmatch(r"0x0{62}2[aA]", result):
            raise RuntimeError(f"Unexpected return value: {result}")
    return [ns / 1e6 for ns in (boot, snapshots, transfers, deploy)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    # Resolve Ape plugins before timing. Each sample still creates a fresh process and session.
    provider = networks.ethereum.local.get_provider("zevm")
    clients = {"ZEVM": lambda: zevm_node(provider), "Anvil": anvil_node}
    samples = {name: [] for name in clients}
    for i in range(args.rounds):
        for name in clients if i % 2 == 0 else reversed(clients):
            samples[name].append(measure(clients[name]))
    print("| Operation (median / p95 / p99 / IQR ms) | ape-zevm | Anvil |")
    print("| --- | ---: | ---: |")
    for i, label in enumerate(
        ("Boot to RPC", "100 snapshot/revert pairs", "100 ETH transfers", "Deploy + receipt + call")
    ):
        values = []
        for name in clients:
            data = [sample[i] for sample in samples[name]]
            q = (
                statistics.quantiles(data, n=100, method="inclusive")
                if len(data) > 1
                else data * 99
            )
            stats = statistics.median(data), q[94], q[98], q[74] - q[24]
            values.append(" / ".join(f"{v:.2f}" for v in stats))
        print(f"| {label} | {values[0]} | {values[1]} |")


if __name__ == "__main__":
    main()
