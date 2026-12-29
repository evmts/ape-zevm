# ape-zevm

[![CI](https://github.com/evmts/ape-zevm/actions/workflows/ci.yml/badge.svg)](https://github.com/evmts/ape-zevm/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

ApeWorX Python provider plugin connecting [Ape](https://apeworx.io) workflows to [ZEVM](https://zevm.sh) (`evmts/zevm`), the embeddable Zig Ethereum execution client in the **Tevm** stack. Each managed test node starts on its own loopback port with funded accounts and isolated chain state, keeps its HTTP connection pooled across transactions, and exposes ZEVM's snapshots, time controls, state edits, account impersonation, `flat_lsm` persistent storage, observability metrics, and Geth shadow-diff options through Ape.

## Quick start

Install the plugin from GitHub and place the native `zevm` binary on `PATH`, or point `ZEVM_BIN` (or `zevm.binary_path` in `ape-config.yaml`) to its path:

```sh
pip install "ape-zevm @ git+https://github.com/evmts/ape-zevm"
ape test --network ethereum:local:zevm
```

`ape-zevm` is not on PyPI yet, so a plain `pip install` of the bare name fails. `ape plugins list` shows `zevm` once the install succeeds.

To build `zevm` from a [ZEVM checkout](https://github.com/evmts/zevm), run its source build script (which provisions pinned `voltaire`, `guillotine`, and `guillotine-mini` checkouts into `.deps/` and invokes Zig `0.15.2`):

```sh
bash tools/build.sh -Doptimize=ReleaseFast
export ZEVM_BIN="$PWD/zig-out/bin/zevm"
```

See the [ZEVM installation guide](https://zevm.sh/docs/quickstart/installation/) for prerequisites (Zig `0.15.2`, Rust/Cargo, and `jj`).

## Working with the chain

```python
from ape import accounts, chain, networks
from ape.exceptions import ContractLogicError
from ape_zevm.exceptions import ZevmNotFoundError, ZevmProviderError

try:
    with networks.ethereum.local.use_provider("zevm", disconnect_after=True) as node:
        alice, bob = accounts.test_accounts[:2]
        checkpoint = chain.snapshot()
        alice.transfer(bob, "1 ether")
        chain.pending_timestamp += 3600
        chain.mine()
        chain.restore(checkpoint)
except ZevmNotFoundError:
    # `zevm` binary not found via binary_path, ZEVM_BIN, or PATH
    raise
except ContractLogicError as err:
    # Reverted call or transaction decoded from Solidity Error(string), Panic(uint256), or custom error bytes
    print(err)
except ZevmProviderError:
    # RPC error, invalid snapshot ID, or transport failure
    raise
```

Provider methods on `node`:

- **State edits:** `set_balance(address, wei)`, `set_nonce(address, nonce)`, `set_code(address, bytecode)`, and `set_storage(address, slot, value)` (32-byte max `HexBytes`).
- **Impersonation:** `unlock_account(address)` and `relock_account(address)`.
- **Mining & time:** `auto_mine` (get/set), `mine(num_blocks=1, interval=None)`, `set_timestamp(new_timestamp)`, `increase_time(seconds)`, and `pending_timestamp`.
- **Snapshots & forks:** `snapshot()`, `restore(snapshot_id)`, and `reset_fork(block_number=None)`.

Read-only calls and transactions that revert raise Ape's `ContractLogicError` with the decoded Solidity error string (`0x08c379a0`), panic description (`0x4e487b71`), or raw custom error hex. Startup, readiness, and port-bind failures raise `ZevmSubprocessError` (or `ZevmNotFoundError` when the executable cannot be resolved).

ZEVM serves its latest block for the RPC tag `pending`. For Ape's `pending_timestamp`, `ape-zevm` tracks its own one-shot timestamp and time-offset changes across mining and snapshot restoration. Use the same provider instance for time controls; changes made by a separate RPC client or clock drift on a remote host can affect this estimate.

Pass `restore()` the ID from `snapshot()`, an unsigned integer or big-endian bytes. The value must fit 256 bits. Text IDs require a `0x` prefix and hexadecimal digits, including padded forms such as `0x00AF`. Invalid IDs fail before the provider sends a revert. A successful restore forgets the chosen snapshot and newer ones. If `increase_time()` receives a malformed offset, it raises `ZevmProviderError` and keeps the previous local estimate.

## Configuration

A minimal `ape-config.yaml`:

```yaml
ethereum:
  local:
    default_provider: zevm
```

Unknown keys under `zevm` are rejected (`extra="forbid"`). The defaults below apply before the provider resolves network settings. A node default means the plugin omits that flag.

| Key under `zevm` | Default | ZEVM CLI flag | Meaning |
| --- | --- | --- | --- |
| `host` | `127.0.0.1` | `--host` | RPC bind host. Managed nodes must use loopback (`127.0.0.1`, `localhost`, or `::1`). |
| `port` | `0` | `--port` | Kernel-assigned port (`0`–`65535`). Must be non-zero when `manage_process` is `false`. |
| `binary_path` | unset | — | Executable path; takes precedence over `ZEVM_BIN`, then `zevm` on `PATH`. |
| `manage_process` | `true` | — | Set to `false` with an explicit `port` to attach to an already-running ZEVM listener. |
| `request_timeout` | `10.0` | — | Seconds for managed readiness and for each HTTP RPC request. Listener discovery, backoff and probes share one readiness deadline. Attaching probes once. |
| `evm_version` | node default | `--config` | Pin `paris`, `shanghai`, `cancun`, `prague`, or `osaka` via a temporary node config. |
| `gas_limit` | node default | `--block-gas-limit` | Positive block gas limit (`1` to `2^64 - 1`). |
| `mnemonic` | `test` × 11 + `junk` | `--genesis` | Development mnemonic for Ape signing accounts. |
| `hd_path` | `m/44'/60'/0'/0` | `--genesis` | Derivation root; Ape appends the account index. |
| `number_of_accounts` | `10` | `--genesis` | Positive count of funded Ape signing accounts (`10,000 ETH` each). |
| `fork.url` | unset | `--fork-url` | On a fork network, the plugin uses the upstream provider’s URL unless you supply one. On `ethereum:local`, no fork starts by default. Pinning a block there requires a URL. |
| `fork.block_number` | unset | `--fork-block-number` | Pin a block (`0` to `2^64 - 1`). Without a pin, a fork starts at the upstream head. |
| `datadir` | unset | `--datadir` | Directory for persistent disk state. Required when setting `storage_engine`, `cache_mb`, or `era1_dir`. |
| `storage_engine` | node default | `--storage-engine` | Disk storage backend: `flat_lsm` or `legacy_disk`. Requires `datadir`. |
| `cache_mb` | node default | `--cache-mb` | Bounded RAM cache budget in MiB (`>= 16`). Requires `datadir`. |
| `history_retention` | node default | `--history-retention` | Blocks of historical state retained (`0` to `2^64 - 1`). |
| `era1_dir` | unset | `--era1-dir` | Directory of pre-Merge `.era1` files for historical import. Requires `datadir`. |
| `metrics_port` | unset | `--metrics-port` | Port (`1`–`65535`) forwarded for Prometheus/observability metrics (requires a `zevm` build supporting `--metrics-port`). |
| `debug_shadow_rpc` | unset | `--debug-shadow-rpc` | HTTP(S) reference RPC URL (e.g. Geth) forwarded for live shadow-diff verification (requires a `zevm` build supporting `--debug-shadow-rpc`). |
| `debug_shadow_dump` | unset | `--debug-shadow-dump` | Output path forwarded for shadow-diff mismatch dumps (requires a `zevm` build supporting `--debug-shadow-dump`). |
| `extra_args` | `[]` | *(appended)* | Additional ZEVM CLI arguments, one token per entry. |

`extra_args` rejects flags managed by dedicated config keys (`--host`, `--port`, `--mode`, `--block-gas-limit`, `--fork-url`, `--fork-block-number`, `--datadir`, `--storage-engine`, `--cache-mb`, `--history-retention`, `--era1-dir`, `--metrics-port`, `--debug-shadow-rpc`, `--debug-shadow-dump`) with a `ValidationError`.

It also rejects `--config` when `evm_version` is set, and `--genesis` when `mnemonic`, `hd_path`, or `number_of_accounts` differs from the defaults, because `ape-zevm` generates those files itself. Otherwise you can pass your own files with these flags.

ZEVM exposes ten fixed node-managed signers through `eth_accounts`. When `mnemonic`, `hd_path`, or `number_of_accounts` differs from the defaults, `ape-zevm` derives the accounts in Python and funds them with `10,000 ETH` each via a temporary `--genesis` file. When changing `number_of_accounts`, also set Ape's `test.number_of_accounts` to match so `accounts.test_accounts` iterates over the full set.

### Persistent storage (`flat_lsm`), observability, and Geth shadow-diff

```yaml
zevm:
  datadir: ~/.local/share/ape-zevm/dev
  storage_engine: flat_lsm
  cache_mb: 256
  history_retention: 10064
  era1_dir: /path/to/era1
  metrics_port: 6060
  debug_shadow_rpc: http://127.0.0.1:18545
  debug_shadow_dump: ./shadow-diff-dump.json
```

The plugin expands `~` in the data directory. It forwards `--cache-mb 256`, `--history-retention 10064` and `--metrics-port 6060` to ZEVM.

Configuring `storage_engine`, `cache_mb`, or `era1_dir` without `datadir` fails validation immediately (`ValueError`).

### Forking

`ape-zevm` registers `ZevmForkProvider` for every `<network>-fork` in `ape_ethereum` (such as `mainnet-fork` and `sepolia-fork`):

```yaml
zevm:
  fork:
    url: https://your-archive-node.example/rpc
    block_number: 21000000
```

```sh
ape test --network ethereum:mainnet-fork:zevm
```

Use `ethereum:sepolia-fork:zevm` for a Sepolia upstream. Inside a fork, `node.reset_fork()` clears local edits at the current pin, and `node.reset_fork(block_number=...)` moves the pin. Resetting a fork invalidates prior snapshots. A block-specific reset requires a fork URL and a boolean follow flag from ZEVM. If that metadata is missing or malformed, the provider raises `ZevmProviderError` before sending the reset.

## How `ape-zevm` fits in the Tevm stack

`ape-zevm` is the Python / ApeWorX provider layer in the **Tevm (`evmts/*`)** Ethereum stack:

| Layer | Project | Role |
| --- | --- | --- |
| **Primitives & Crypto** | [Voltaire](https://voltaire.tevm.sh) ([`evmts/voltaire`](https://github.com/evmts/voltaire)) | Ethereum primitives and native cryptography powering ZEVM |
| **EVM Engines** | [Guillotine](https://guillotine.tevm.sh) ([`evmts/guillotine`](https://github.com/evmts/guillotine)) & [guillotine-mini](https://mini.tevm.sh) ([`evmts/guillotine-mini`](https://github.com/evmts/guillotine-mini)) | High-performance Zig EVM (default 64-bit native backend in ZEVM) and spec-first reference Zig EVM (32-bit/WASM & opcode tracing) |
| **Execution Nodes & Plugins** | [ZEVM](https://zevm.sh) ([`evmts/zevm`](https://github.com/evmts/zevm)), **`ape-zevm`** (this repo), [Tevm](https://tevm.sh) ([`evmts/tevm`](https://github.com/evmts/tevm)), [`evmts/tevm-effect`](https://github.com/evmts/tevm-effect) | Embeddable Zig execution & light client, ApeWorX Python provider, and TypeScript / Effect-native Ethereum nodes |
| **App Frameworks** | [Stax](https://stack.tevm.sh) ([`evmts/stax`](https://github.com/evmts/stax)) & [Tevm Games](https://games.tevm.sh) ([`evmts/tevm-games`](https://github.com/evmts/tevm-games)) | Local-first, agentic full-stack Ethereum framework, Simulator Studio, wallet browser, and verifiable state-channel arcade |
| **Benchmarks** | [`evmts/evm-client-benchmarks`](https://github.com/evmts/evm-client-benchmarks) & [`evmts/benchmark-methodology`](https://github.com/evmts/benchmark-methodology) | Full-client Ethereum benchmarks across Geth, Reth, Nethermind, Besu, Erigon, Ethrex, and ZEVM |

## Use from a coding agent

[`skills/ape-zevm/SKILL.md`](skills/ape-zevm/SKILL.md) teaches a coding agent to install the plugin, check a setup without starting a node, write the `zevm` section of `ape-config.yaml`, and read the plugin's errors. Install it into Claude Code, Codex, Cursor or any agent the [skills CLI](https://github.com/vercel-labs/skills) supports:

```sh
npx skills add evmts/ape-zevm
```

There is no MCP server here. The plugin runs inside the Ape process, so an agent drives it with `ape` commands and Python. To inspect a running node from an agent, use `zevm mcp` from [`evmts/zevm`](https://github.com/evmts/zevm).

Run `pytest tests/unit` with the development dependencies installed. The [example tests](tests/unit/test_skill.py) execute the two offline skill examples with a stand-in for the ZEVM executable, compare their printed output and validate the configuration tables and YAML examples on both pages. They do not start a node.

The [command tests](tests/unit/test_command_planning.py) check fork selection before startup. Even a pin at block zero requires a fork URL. With a URL and no pin, the command preserves the query string and omits the block flag.

## Benchmark

| Operation (median ms) | ape-zevm | Anvil |
| --- | ---: | ---: |
| Boot to RPC | 33.46 | 88.82 |
| 100 snapshot/revert pairs | 408.17 | 402.04 |
| 100 ETH transfers | 488.84 | 659.37 |
| Deploy + receipt + call | 6.52 | 6.96 |

Medians of seven alternating runs on an Apple M3 Max, macOS 26.2, Python 3.12.10, eth-ape 0.8.55, and Web3.py 7.16.0. ZEVM 0.1.0 was built with Zig 0.15.2 in ReleaseFast mode from local working revision `3583d6e334a9` (parent `a0139456cb83`), with Guillotine pinned to `884b35d70bbd`. Anvil was 1.5.1-stable (`b0a9dd9c`). Both ran Cancun on fresh in-memory chains.

Boot timing starts before client startup and ends after the first successful RPC and client setup. It includes Ape's provider connect hook for ZEVM and the Python Web3 harness for Anvil. Interpreter startup and plugin discovery are outside the timer. Both clients use pooled loopback HTTP and the same Web3 JSON-RPC workload. Each transfer sends one wei and waits for a successful receipt before the next send. The deployment workload reads the receipt and checks that the contract returns 42.

## Development

Requires Python 3.10+, a `zevm` executable (on `PATH` or via `ZEVM_BIN`), and Foundry's `anvil` on `PATH` for the differential test and benchmark (`tests/integration/test_anvil.py` and `benchmarks/bench_vs_anvil.py`).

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

Run `pytest tests/unit` for the Python-only suite (no `zevm` or `anvil` binary required). CI (`.github/workflows/ci.yml`) runs lint, strict mypy, `pytest tests/unit`, and wheel registration checks on Python 3.10–3.13.

## License

[MIT](LICENSE)

## Verification and safety

| Check | Evidence |
| --- | --- |
| Unit tests | Cover 48 option combinations, binary snapshot IDs, malformed fork metadata and managed startup failures |
| Lean | Options and Restore prove the storage requirement, override exclusion and snapshot membership under single and nested restores. A restore preserves the exact list if and only if every ID is below the cut |
| Z3 | 3 models returned sat for witnesses and unsat for counterexamples |
| [Safety audit](SAFETY.md) | 5 Python modules matched their review hashes |
| Native benchmark | Alternating fresh processes, cold boot and pooled operations. Reports median, p95, p99 and IQR in milliseconds. Each round checks restores, settlement and contract output. |

Run `bash scripts/verify.sh` after installing development dependencies, elan
and Z3. It checks source and model hashes, tests rejection of a modified pin,
builds Lean and compares pruning against the Python provider for 257 dense and nine sparse histories. The proofs
cover abstract decisions. Hashes flag changes for review and do not establish
equivalence. Run `pytest --hypothesis-show-statistics` for live parity and
property tests with both native clients installed.

Update the affected pages in the same change as a [linked test](.smithers/doc-tests.json). [Smithers dependency checks](https://github.com/smithersai/action/blob/201f5da6e2334d60b13ad220f33c391a5403cbab/docs/impact.md)
