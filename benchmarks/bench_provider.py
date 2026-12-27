"""Measure Ape provider operations with python -m benchmarks.bench_provider --rounds 5."""

import argparse
import statistics
from time import perf_counter_ns

from ape import networks
from hexbytes import HexBytes

from benchmarks.bench_vs_anvil import zevm_node


def balance_reads(provider, addr):
    expected = provider.get_balance(addr)
    before = perf_counter_ns()
    balances = [provider.get_balance(addr) for _ in range(100)]
    elapsed = perf_counter_ns() - before
    assert balances == [expected] * 100
    return elapsed


def storage_writes(provider, addr):
    words = [HexBytes(i.to_bytes(32, "big")) for i in range(1, 101)]
    before = perf_counter_ns()
    for slot, word in enumerate(words):
        provider.set_storage(addr, slot, word)
    elapsed = perf_counter_ns() - before
    assert [provider.get_storage(addr, i) for i in range(len(words))] == words
    return elapsed


def pending_reads(provider, addr):
    stamp = provider.pending_timestamp + 3600
    provider.set_timestamp(stamp)
    before = perf_counter_ns()
    pending = [provider.pending_timestamp for _ in range(100)]
    elapsed = perf_counter_ns() - before
    assert pending == [stamp] * 100
    return elapsed


def batch_mining(provider, addr):
    height = provider.web3.eth.block_number
    stamp = provider.pending_timestamp + 3600
    provider.set_timestamp(stamp)
    before = perf_counter_ns()
    provider.mine(100, interval=3)
    elapsed = perf_counter_ns() - before
    block = provider.get_block("latest")
    assert block.number == height + 100 and block.timestamp == stamp + 99 * 3
    return elapsed


def rollback_dirty_state(provider, addr):
    balance = provider.get_balance(addr)
    key = provider.snapshot()
    for i in range(100):
        provider.set_storage(addr, i, HexBytes("0x01"))
    provider.set_balance(addr, 7)
    before = perf_counter_ns()
    provider.restore(key)
    elapsed = perf_counter_ns() - before
    assert provider.get_balance(addr) == balance
    assert all(provider.get_storage(addr, i) == bytes(32) for i in range(100))
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    provider = networks.ethereum.local.get_provider("zevm")
    cases = (balance_reads, storage_writes, pending_reads, batch_mining, rollback_dirty_state)
    for case in cases:
        samples = []
        for _ in range(args.rounds):
            with zevm_node(provider) as web3:
                samples.append(case(provider, web3.eth.accounts[0]) / 1e6)
        print(f"{case.__name__} median {statistics.median(samples):.3f} ms")


if __name__ == "__main__":
    main()
