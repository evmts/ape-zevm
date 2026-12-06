# Provider boundary review

Each digest covers the entire module, including decorators and module state.
Review changed boundaries and their evidence before replacing a SHA-256.
Tiers mark the strongest evidence in each row. Proofs apply to abstract
decisions only. Python manages object lifetimes. There is no direct native FFI.

- `ape_zevm/__init__.py` [TEST] 6f4e9391973ecde464f92ce242479c68056f10b37b91cc403a2fa3f9ee7a6b29 test_registration checks provider routing and config discovery.
- `ape_zevm/exceptions.py` [ARG] 24fa733f63e958f1d555050dba02df5bd9b73a22c1f9cf5d83529954957e54e9 Error types carry caller text. Treat startup diagnostics as sensitive.
- `ape_zevm/config.py` [FV] 903ad1333f7f6e7e13765640060d6d930e4bfb4319bce3b7b145b0b6b986e189 Options.lean covers the datadir implication and shadow flag exclusion. test_options exercises Pydantic. Managed nodes require loopback.
- `ape_zevm/process.py` [TEST] 4b8d0c33964b57a8698f5d09f13182f87b971f5d036397ac9e80a4d24940ebf0 test_timeout_reaps_stubborn_child covers escalation and wait. Listener locks coordinate cooperating callers only. Trust the executable with inherited environment and logs. Signal cleanup requires the main thread.
- `ape_zevm/provider.py` [FV] 1d43941a1ebf523c1cdc5b9889e24ad8f0572a2a6f7eb761a0cdb91747b08e22 Restore.lean covers successful pruning. [FUZZ] test_restore checks failure atomicity and trace eviction. test_rpc checks error precedence. [TEST] test_config_command_and_key_material checks key handling. Use disposable keys only. Disconnect closes HTTP sessions and temporary files. Trust fork and shadow endpoints with request data. State edits, mining, impersonation and resets require exclusive node use. Snapshot IDs must increase within a session.
