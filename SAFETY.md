# Provider boundary review

Each digest covers the entire module, including decorators and module state.
Review changed boundaries and their evidence before replacing a SHA-256.
Tiers mark the strongest evidence in each row. Proofs apply to abstract
decisions only. Python manages object lifetimes. There is no direct native FFI.

- `ape_zevm/__init__.py` [TEST] 6f4e9391973ecde464f92ce242479c68056f10b37b91cc403a2fa3f9ee7a6b29 test_registration checks provider routing and config discovery.
- `ape_zevm/exceptions.py` [ARG] 24fa733f63e958f1d555050dba02df5bd9b73a22c1f9cf5d83529954957e54e9 Error types carry caller text. Treat startup diagnostics as sensitive.
- `ape_zevm/config.py` [FV] af0a9cb4e79cb85889205e3d141321056ef146cf63ea28e6bbb3c1809c9ae095 Options.lean covers the datadir implication and shadow flag exclusion. test_options exercises Pydantic. test_extra_args_reject_generated_flags checks flag conflicts. Managed nodes require loopback.
- `ape_zevm/process.py` [TEST] 52f40f5fd8b5f5803742e4c89f2e09c5ea56cfabe19ef537d651c86a7294a5ae test_timeout_reaps_stubborn_child covers escalation and wait. Fixed-port tests cover TIME_WAIT and active listeners. Long-output and stalled-readiness tests cover managed startup. Listener locks coordinate cooperating callers only. Trust the executable with inherited environment and logs. Signal cleanup requires the main thread.
- `ape_zevm/provider.py` [FV] 845be4f377d858bf9ea9c4f57dfd85a73ea45783a630cddf47f004fe15c8f301 Restore.lean covers successful pruning. test_restore_bytes checks big-endian normalization before RPC. [FUZZ] test_restore checks failure atomicity and trace eviction. test_rpc checks error precedence. [TEST] test_config_command_and_key_material checks key handling. Use disposable keys only. Disconnect closes HTTP sessions and temporary files. Trust fork and shadow endpoints with request data. State edits, mining, impersonation and resets require exclusive node use. Snapshot IDs must increase within a session.
