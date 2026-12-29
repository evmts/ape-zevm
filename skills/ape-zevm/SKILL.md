---
name: ape-zevm
description: Run Ape (ApeWorX) tests and scripts against a local ZEVM Ethereum node with the ape-zevm provider plugin (evmts/ape-zevm). Use when a Python project uses Ape and needs a fast local or forked dev chain, when writing or checking the `zevm` section of ape-config.yaml, when choosing `--network ethereum:local:zevm`, or when an Ape run fails with ZevmNotFoundError, ZevmSubprocessError or ZevmProviderError.
---

# ape-zevm

`ape-zevm` is an [Ape](https://apeworx.io) provider plugin. It starts a [ZEVM](https://zevm.sh) node as a child process on a loopback port, gives Ape funded test accounts, and stops the node when Ape disconnects. It registers the provider name `zevm` for `ethereum:local` and for every `ethereum:<network>-fork`.

There is no MCP server in this repository. The plugin runs inside the Ape process, so an agent uses it through `ape` commands and Python. To inspect a running ZEVM node from an agent, use `zevm mcp` from [evmts/zevm](https://github.com/evmts/zevm).

## Install

```sh
pip install "ape-zevm @ git+https://github.com/evmts/ape-zevm"
```

- `ape-zevm` is not on PyPI. `pip install ape-zevm` fails with "No matching distribution found". Run `pip index versions ape-zevm` to see if that has changed.
- It needs Python 3.10 or newer and installs `eth-ape` 0.8.55 or newer (below 0.9).
- It needs a `zevm` executable. ZEVM has no prebuilt command-line binary. Build it from an [evmts/zevm](https://github.com/evmts/zevm) checkout with `bash tools/build.sh -Doptimize=ReleaseFast`, then `export ZEVM_BIN="$PWD/zig-out/bin/zevm"`.

The plugin looks for the executable in this order: `zevm.binary_path` in `ape-config.yaml`, the `ZEVM_BIN` environment variable, then `zevm` on `PATH`.

## Check the setup without starting a node

These checks do not start a ZEVM node. Run them before `ape test`. In a development checkout, `pytest tests/unit/test_skill.py` compares the output of both offline Python examples below with the expected text. The suite also checks the defaults below against the plugin configuration and runs the fork example through `build_command()` without contacting the upstream. It substitutes a temporary executable for `ZEVM_BIN` and normalizes the temporary paths.

Ape sees the plugin and its networks:

```sh
ape plugins list
ape networks list --provider zevm
```

```text
Third-party Plugins
  zevm    0.1.0
ethereum  (default)
├── holesky-fork
│   └── zevm  (default)
├── local  (default)
│   └── zevm
├── mainnet-fork
│   └── zevm  (default)
└── sepolia-fork
    └── zevm  (default)
```

The settings are valid. `ZevmConfig` rejects unknown keys and bad values before any node starts:

```python
# offline
from pydantic import ValidationError

from ape_zevm.config import ZevmConfig

ok = ZevmConfig.model_validate({"gas_limit": 30_000_000, "evm_version": "cancun"})
print(ok.host, ok.port, ok.gas_limit)
for bad in ({"storage_engine": "flat_lsm"}, {"host": "0.0.0.0"}, {"gass_limit": 1}):
    try:
        ZevmConfig.model_validate(bad)
    except ValidationError as err:
        print(err.errors()[0]["msg"])
```

```text
127.0.0.1 0 30000000
Value error, Set datadir when configuring storage_engine, cache_mb, or era1_dir
Value error, ZEVM enables development RPCs only on a loopback listener
Extra inputs are not permitted
```

The node command is what you expect. `build_command()` resolves the executable and returns the argument list; it does not run it:

```python
# offline
from ape import networks

node = networks.ethereum.local.get_provider(
    "zevm", provider_settings={"gas_limit": 30_000_000, "evm_version": "cancun"}
)
print(" ".join(node.build_command()))
node.disconnect()  # deletes the temporary node.json
```

```text
<zevm> --host 127.0.0.1 --port 0 --block-gas-limit 30000000 --config <tmp>/node.json
```

`<zevm>` is the resolved executable. If none is found, `build_command()` raises `ZevmNotFoundError`; set `ZEVM_BIN`.

## Configure

Make `zevm` the default local provider in `ape-config.yaml`:

```yaml
ethereum:
  local:
    default_provider: zevm
```

Settings go under the top-level `zevm` key. Every key is optional.

```yaml
zevm:
  evm_version: cancun
  gas_limit: 30000000
  number_of_accounts: 10
  request_timeout: 10.0
```

| Key | Default | Meaning |
| --- | --- | --- |
| `host` | `127.0.0.1` | RPC bind host. A managed node accepts only `127.0.0.1`, `localhost` or `::1`. |
| `port` | `0` | `0` lets the kernel pick a free port. Set a port when `manage_process` is `false`. |
| `binary_path` | unset | Path to the `zevm` executable. |
| `manage_process` | `true` | `false` attaches to a ZEVM node that is already listening on `host:port`. |
| `request_timeout` | `10.0` | Seconds per RPC request. Managed startup shares one deadline across listener discovery, backoff and readiness probes. Attaching probes once. |
| `evm_version` | node default | `paris`, `shanghai`, `cancun`, `prague` or `osaka`. |
| `gas_limit` | node default | Block gas limit. |
| `mnemonic` | Ape's test mnemonic | Mnemonic for the test accounts. Use a throwaway one. |
| `hd_path` | `m/44'/60'/0'/0` | Derivation root. Ape appends the account index. |
| `number_of_accounts` | `10` | Funded test accounts, 10,000 ETH each. |
| `fork.url` | unset | On a fork network, defaults to the upstream provider’s URL. A local node starts without a fork unless you supply a URL. |
| `fork.block_number` | unset | Block to pin the fork to. Omit this key to fork at the upstream head. |
| `datadir` | unset | Directory for disk state. |
| `storage_engine` | node default | `flat_lsm` or `legacy_disk`. Needs `datadir`. |
| `cache_mb` | node default | RAM cache in MiB, at least 16. Needs `datadir`. |
| `history_retention` | node default | Blocks of historical state to keep. |
| `era1_dir` | unset | Directory of `.era1` files. Needs `datadir`. |
| `metrics_port` | unset | Port for Prometheus metrics. |
| `debug_shadow_rpc` | unset | Reference RPC URL for shadow-diff checks. |
| `debug_shadow_dump` | unset | File for shadow-diff mismatch dumps. |
| `extra_args` | `[]` | Extra `zevm` arguments, one token per entry. |

`extra_args` rejects any flag that a key above already sets, such as `--port` or `--datadir`. It rejects `--config` only when `evm_version` is set, and `--genesis` only when `mnemonic`, `hd_path` or `number_of_accounts` differs from its default.

If you change `number_of_accounts`, set Ape's `test.number_of_accounts` to the same number, or `accounts.test_accounts` iterates over the wrong count.

## Run tests

```sh
ape test --network ethereum:local:zevm
```

Each connection starts its own node on its own port with fresh chain state, so parallel test sessions do not share a chain.

To fork, set the upstream and select a fork network:

```yaml
zevm:
  fork:
    url: https://your-archive-node.example/rpc
    block_number: 21000000
```

```sh
ape test --network ethereum:mainnet-fork:zevm
```

## Drive the node from Python

This example needs a `zevm` executable. It starts a node, moves value, and rolls the chain back.

```python
from ape import accounts, chain, networks

with networks.ethereum.local.use_provider("zevm", disconnect_after=True) as node:
    alice, bob = accounts.test_accounts[:2]
    checkpoint = chain.snapshot()
    alice.transfer(bob, "1 ether")
    chain.pending_timestamp += 3600
    chain.mine()
    node.set_balance(bob.address, 10**18)
    chain.restore(checkpoint)
```

Methods on `node` beyond Ape's standard provider interface:

| Method | Effect |
| --- | --- |
| `set_balance(address, wei)` | Set an account balance. |
| `set_nonce(address, nonce)` | Set an account nonce. |
| `set_code(address, bytecode)` | Set contract code. |
| `set_storage(address, slot, value)` | Set one storage slot. `value` is at most 32 bytes. |
| `unlock_account(address)` | Send transactions as any address. |
| `relock_account(address)` | Stop impersonating that address. |
| `mine(num_blocks=1, interval=None)` | Mine blocks. |
| `set_timestamp(new_timestamp)` | Set the next block's timestamp. |
| `increase_time(seconds)` | Move the clock forward. A malformed reply raises `ZevmProviderError` and leaves the local offset unchanged. |
| `snapshot()` | Return a `0x`-prefixed hexadecimal ID. |
| `restore(snapshot_id)` | Pass a snapshot ID, unsigned integer or big-endian bytes fitting 256 bits. A successful restore invalidates this snapshot and later ones. |
| `reset_fork(block_number=None)` | Fork providers only. Drop local edits, or move the pin. Invalidates every snapshot. |

`node.auto_mine` reads and sets automatic mining.

## Errors

| Exception | Cause | Fix |
| --- | --- | --- |
| `ZevmNotFoundError` | No executable at `binary_path`, `ZEVM_BIN` or `zevm` on `PATH`. | Build ZEVM and set `ZEVM_BIN`. |
| `ZevmSubprocessError` | The node did not start, did not become ready within `request_timeout`, or the port is taken. | Use `port: 0`, raise `request_timeout`, read the node output in the message. |
| `ZevmProviderError` | An RPC call failed, a value is out of range, or a snapshot ID is unknown. | Read the message; it names the RPC method. |
| `ape.exceptions.ContractLogicError` | A call or transaction reverted. The message is the decoded `Error(string)`, the panic description, or the raw custom error hex. | Fix the contract call. |

All three plugin exceptions import from `ape_zevm.exceptions`. `ZevmNotFoundError` is a `ZevmSubprocessError`, which is a `ZevmProviderError`.

## Rules

- Use the node for development and tests only. Its test accounts come from a public mnemonic. Never put a mnemonic or key that holds real funds in `zevm.mnemonic`.
- A fork URL often carries an API key. Keep it out of committed `ape-config.yaml`; the upstream sees every forked request.
- State edits, impersonation, mining and `reset_fork` assume one client owns the node. Do not share a managed node between test sessions.
- Use the same provider object for time changes. `chain.pending_timestamp` is tracked by the plugin, so a change made by another RPC client is not reflected.
