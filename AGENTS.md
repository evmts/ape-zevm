# AGENTS.md

## Project Overview

`ape-zevm` (`evmts/ape-zevm`) is the ApeWorX Python provider plugin for [ZEVM](https://zevm.sh) (`evmts/zevm`), part of the Tevm Ethereum stack (Voltaire → Guillotine / `guillotine-mini` → ZEVM / `ape-zevm` / Tevm → Stax).

### Module Layout

- `ape_zevm/__init__.py` — Ape plugin entry points (`config_class`, `providers` for `ethereum:local` and `ethereum:<network>-fork`).
- `ape_zevm/config.py` — Strict Pydantic `ZevmConfig` & `ForkConfig` models (`extra="forbid"`), validation rules, reserved CLI flag enforcement, and hardfork schedule generation.
- `ape_zevm/provider.py` — `ZevmProvider` and `ZevmForkProvider` (`build_command`, HTTP pooling, readiness checks, snapshots, time controls, state mutations, impersonation, fork resets, Solidity revert decoding).
- `ape_zevm/process.py` — `resolve_binary`, `exclusive_listener` lock/probe, `NodeProcess` lifecycle, backoff polling, and signal/`atexit` cleanup.
- `ape_zevm/exceptions.py` — `ZevmProviderError`, `ZevmSubprocessError`, `ZevmNotFoundError`.
- `tests/unit/test_provider.py` — Pure-Python unit tests (no `zevm` binary required).
- `skills/ape-zevm/SKILL.md` — Agent skill (install, offline checks, settings, errors). `tests/unit/test_skill.py` runs its examples and compares its settings table and the README's to `ZevmConfig`.
- `tests/integration/test_live.py` & `tests/integration/test_anvil.py` — Live ZEVM and Anvil parity tests.
- `benchmarks/bench_vs_anvil.py` — Alternating median benchmark harness vs Anvil.

## Working Rules

- **Version control:** Use `jj --no-pager` for all VCS operations (status, diff, log, workspaces, bookmarks, fetch, push).
- **Config/CLI/README sync:** Every field added to `ZevmConfig` in `ape_zevm/config.py` must be wired in `ZevmProvider.build_command()`, added to `reserved` in `ZevmConfig.validate_endpoint()` when it maps to a ZEVM flag, covered in `tests/unit/test_provider.py`, and documented in `README.md` and `skills/ape-zevm/SKILL.md` (`tests/unit/test_skill.py` fails when either table misses a field).
- **Verification before committing:**
  ```sh
  ruff check .
  ruff format --check .
  mypy ape_zevm
  pytest tests/unit
  ```
  When `zevm` (and `anvil`) are available on `PATH` or `ZEVM_BIN`, also run `pytest`.
