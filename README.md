# ape-zevm

[![CI](https://github.com/evmts/ape-zevm/actions/workflows/ci.yml/badge.svg)](https://github.com/evmts/ape-zevm/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Run Ape contracts and tests on ZEVM, the embeddable Zig Ethereum execution client. Each managed test node gets its own loopback port, funded accounts and chain state. The provider keeps its HTTP connection open across transactions and exposes ZEVM’s snapshots, time controls, state edits and account impersonation through Ape.

## Quick start

Install the Python plugin and put the native `zevm` executable on your path, or set `ZEVM_BIN` to its absolute path. From an Ape project, run

```sh
pip install ape-zevm
ape test --network ethereum:local:zevm
```

To build the executable from a ZEVM checkout, provision its pinned dependencies and use its pinned Zig toolchain.

```sh
bash tools/checkout-native.sh --with-guillotine
zig build -Doptimize=ReleaseFast
export ZEVM_BIN="$PWD/zig-out/bin/zevm"
```

See the [ZEVM build prerequisites](https://github.com/evmts/zevm#readme).

## Working with the chain

```python
from ape import accounts, chain, networks

with networks.ethereum.local.use_provider("zevm", disconnect_after=True) as node:
    alice, bob = accounts.test_accounts[:2]
    checkpoint = chain.snapshot()
    alice.transfer(bob, "1 ether")
    chain.pending_timestamp += 3600
    chain.mine()
    chain.restore(checkpoint)
```

`set_balance(address, wei)`, `set_nonce(address, nonce)`, `set_code(address, bytecode)` and `set_storage(address, slot, value)` edit local state. Use `unlock_account(address)` and `relock_account(address)` to control impersonation. Read-only calls that revert raise Ape’s `ContractLogicError` with the Solidity error string, panic code or custom error bytes.

ZEVM serves its latest block for the RPC tag `pending`. For Ape’s pending timestamp the provider tracks its own one-shot timestamp and time-offset changes across mining and snapshot restoration. Use the same provider instance for time controls. Changes made by a separate RPC client and clock differences on a remote host can affect this estimate.

## Configuration

A default `ape-config.yaml` can be as small as

```yaml
ethereum:
  local:
    default_provider: zevm
```

| Key under `zevm` | Default | Meaning |
| --- | --- | --- |
| `host` | `127.0.0.1` | RPC host. Managed nodes use loopback. |
| `port` | `0` | Kernel-assigned port. Set a port to use a stable endpoint. |
| `binary_path` | unset | Takes precedence over `ZEVM_BIN`, then `zevm` on PATH. |
| `manage_process` | `true` | Set to `false` with an explicit port to attach to a running ZEVM. |
| `request_timeout` | `10` | Timeout in seconds for readiness and HTTP requests. |
| `evm_version` | node default | Pin Paris, Shanghai, Cancun, Prague or Osaka using the lowercase name. |
| `gas_limit` | node default | Positive block gas limit. |
| `mnemonic` | `test` × 11 followed by `junk` | Public development mnemonic for Ape signing accounts. |
| `hd_path` | `m/44'/60'/0'/0` | Derivation root. Ape appends the account index. |
| `number_of_accounts` | `10` | Number of funded Ape signing accounts. |
| `fork.url` | fork network’s Ape upstream | HTTP(S) endpoint. Set it explicitly when forking from `ethereum:local`. |
| `fork.block_number` | upstream head | Nonnegative upstream block, including genesis. |
| `extra_args` | `[]` | Additional ZEVM CLI arguments, one token per entry. |

ZEVM exposes ten fixed node-managed signers through `eth_accounts`. With a custom wallet, ape-zevm derives the signing accounts in Python and funds them through a temporary genesis allocation. Each starts with 10,000 ETH. When changing the count, also set Ape’s `test.number_of_accounts` to the same value for iteration over `accounts.test_accounts`.

### Forking

```yaml
zevm:
  fork:
    url: https://your-archive-node.example/rpc
    block_number: 21000000
```

```sh
ape test --network ethereum:mainnet-fork:zevm
```

Select `ethereum:sepolia-fork:zevm` for a Sepolia upstream. Inside a fork, `node.reset_fork()` clears local changes and keeps the current pin. Pass `block_number=...` to move it. A reset invalidates existing snapshots.

## Benchmark

| Operation (median ms) | ape-zevm | Anvil |
| --- | ---: | ---: |
| Boot to RPC | 33.46 | 88.82 |
| 100 snapshot/revert pairs | 408.17 | 402.04 |
| 100 ETH transfers | 488.84 | 659.37 |
| Deploy + receipt + call | 6.52 | 6.96 |

Medians of seven alternating runs on an Apple M3 Max, macOS 26.2, Python 3.12.10, eth-ape 0.8.55 and Web3.py 7.16.0. ZEVM 0.1.0 was built with Zig 0.15.2 in ReleaseFast mode from local working revision `3583d6e334a9` (parent `a0139456cb83`), with Guillotine pinned to `884b35d70bbd`. Anvil was 1.5.1-stable (`b0a9dd9c`). Both ran Cancun on fresh in-memory chains.

Boot timing starts before client startup and ends after the first successful RPC and client setup. It includes Ape’s provider connect hook for ZEVM and the Python Web3 harness for Anvil. Interpreter startup and plugin discovery are outside the timer. Both clients use pooled loopback HTTP and the same Web3 JSON-RPC workload. Each transfer sends one wei and waits for a successful receipt before the next send. The deployment workload reads the receipt and checks that the contract returns 42.

## Development

Use Python 3.10 or newer, the ZEVM binary above and Foundry’s `anvil` on PATH for the differential test and benchmark.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
ruff check .
ruff format --check .
mypy ape_zevm
pytest
python -m build --wheel
python benchmarks/bench_vs_anvil.py --rounds 7
```

Run `pytest tests/unit` for the Python-only suite. CI runs it on Python 3.10–3.13 and verifies plugin registration from the installed wheel.
