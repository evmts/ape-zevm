from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

import requests
from ape.api.accounts import TestAccountAPI
from ape.api.networks import ForkedNetworkAPI
from ape.api.providers import BlockAPI, SubprocessProvider, TestProviderAPI, UpstreamProvider
from ape.exceptions import ContractLogicError, VirtualMachineError
from ape.types.address import AddressType
from ape.types.vm import BlockID, ContractCode, SnapshotID
from ape.utils.testing import generate_dev_accounts
from ape_ethereum.provider import Web3Provider
from eth_abi.abi import decode
from eth_abi.exceptions import DecodingError
from eth_utils.exceptions import ValidationError as EthValidationError
from hexbytes import HexBytes
from pydantic import PrivateAttr
from web3 import HTTPProvider, Web3
from web3._utils.error_formatters_utils import PANIC_ERROR_CODES
from web3.exceptions import ContractLogicError as Web3Revert
from web3.types import RPCEndpoint

from .config import ZevmConfig
from .exceptions import ZevmProviderError, ZevmSubprocessError
from .process import NodeProcess, ReadinessDeadline, exclusive_listener, resolve_binary


def quantity(value: int, bits: int = 256) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 1 << bits:
        raise ZevmProviderError(f"Expected an unsigned {bits}-bit integer, got {value!r}")
    return hex(value)


def _parse_hex(value: object, field: str, bits: int) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        raise ZevmProviderError(f"Invalid {field}: {value!r}")
    number = int(value, 16)
    if number >= 1 << bits:
        raise ZevmProviderError(f"Invalid {field}: expected an unsigned {bits}-bit integer")
    return number


def endpoint(host: str, port: int) -> str:
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


class ZevmProvider(SubprocessProvider, Web3Provider, TestProviderAPI, UpstreamProvider):
    _active_settings: ZevmConfig | None = None
    _node: NodeProcess = PrivateAttr(default_factory=NodeProcess)
    _session: requests.Session | None = None
    _port: int | None = None
    _directory: TemporaryDirectory[str] | None = None
    _next_time: tuple[int, int] | None = None
    _offset: int = 0
    _snapshot_times: dict[int, tuple[tuple[int, int] | None, int]] = PrivateAttr(
        default_factory=dict
    )

    @property
    def process_name(self) -> str:
        return "ZEVM"

    @property
    def settings(self) -> ZevmConfig:
        if self._active_settings is not None:
            return self._active_settings
        base = cast(ZevmConfig, self.config)
        if not self.provider_settings:
            return base
        overrides = dict(self.provider_settings)
        # NetworkManager.fork() supplies the active provider in a network-keyed mapping.
        fork = dict(overrides.pop("fork", {}))
        networks = fork.pop(self.network.ecosystem.name, {})
        nested = dict(
            networks.get(
                self.network.name, networks.get(self.network.name.removesuffix("-fork"), {})
            )
        )
        if upstream := nested.pop("upstream_provider", None):
            nested["url"] = upstream
        headers = nested.pop("upstream_provider_request_headers", {})
        if any(key.lower() not in ("user-agent", "content-type", "accept") for key in headers):
            raise ZevmProviderError(
                "ZEVM accepts fork URL authentication. Configure a fork URL with the credentials required by the upstream."
            )
        if overrides.get("host") == "auto":
            overrides.update(host="127.0.0.1", port=0)
        return ZevmConfig.model_validate(
            {**base.model_dump(), **overrides, "fork": {**base.fork.model_dump(), **fork, **nested}}
        )

    @property
    def network_choice(self) -> str:
        return f"{self.network.choice}:{self.name}"

    @property
    def uri(self) -> str:
        settings = self.settings
        return endpoint(settings.host, self._port or settings.port)

    @property
    def http_uri(self) -> str:
        return self.uri

    @property
    def connection_str(self) -> str:
        return self.uri

    @property
    def connection_id(self) -> str:
        # Separate ephemeral nodes even before the kernel assigns their ports.
        return f"{self.network_choice}:{id(self) if self.settings.manage_process else self.uri}"

    def _config_file(self, name: str, data: dict[str, Any]) -> str:
        if self._directory is None:
            self._directory = TemporaryDirectory(prefix="ape-zevm-")
        path = Path(self._directory.name) / name
        path.write_text(json.dumps(data), encoding="utf8")
        return str(path)

    def _fork_url(self, settings: ZevmConfig) -> str | None:
        return str(settings.fork.url) if settings.fork.url else None

    def build_command(self) -> list[str]:
        cfg = self.settings
        args = [resolve_binary(cfg.binary_path), "--host", cfg.host, "--port", str(cfg.port)]
        if cfg.gas_limit is not None:
            args.extend(["--block-gas-limit", str(cfg.gas_limit)])
        if schedule := cfg.hardfork_schedule():
            args.extend(
                [
                    "--config",
                    self._config_file("node.json", {"mode": {"trusted": {"hardfork": schedule}}}),
                ]
            )
        if cfg.has_custom_wallet():
            accounts = self._derive_accounts(0, cfg.number_of_accounts)
            alloc = {address: {"balance": hex(10_000 * 10**18)} for address, _ in accounts}
            args.extend(["--genesis", self._config_file("genesis.json", {"alloc": alloc})])
        if url := self._fork_url(cfg):
            args.extend(["--fork-url", url])
        if cfg.fork.block_number is not None:
            if not url:
                raise ZevmProviderError("Set fork.url when pinning a fork on ethereum:local")
            args.extend(["--fork-block-number", str(cfg.fork.block_number)])
        if cfg.datadir is not None:
            args.extend(["--datadir", str(cfg.datadir.expanduser())])
        if cfg.storage_engine is not None:
            args.extend(["--storage-engine", cfg.storage_engine])
        if cfg.cache_mb is not None:
            args.extend(["--cache-mb", str(cfg.cache_mb)])
        if cfg.history_retention is not None:
            args.extend(["--history-retention", str(cfg.history_retention)])
        if cfg.era1_dir is not None:
            args.extend(["--era1-dir", str(cfg.era1_dir.expanduser())])
        if cfg.metrics_port is not None:
            args.extend(["--metrics-port", str(cfg.metrics_port)])
        if cfg.debug_shadow_rpc is not None:
            args.extend(["--debug-shadow-rpc", str(cfg.debug_shadow_rpc)])
        if cfg.debug_shadow_dump is not None:
            args.extend(["--debug-shadow-dump", str(cfg.debug_shadow_dump.expanduser())])
        return [*args, *cfg.extra_args]

    def _derive_accounts(self, start: int, count: int) -> list[tuple[AddressType, str]]:
        cfg = self.settings
        try:
            return list(generate_dev_accounts(cfg.mnemonic, count, cfg.hd_path, start))
        except (EthValidationError, TypeError, ValueError, KeyError, IndexError) as err:
            raise ZevmProviderError(
                "Cannot derive test account. Check mnemonic and hd_path."
            ) from err

    def get_test_account(self, index: int) -> TestAccountAPI:
        if not 0 <= index < self.settings.number_of_accounts:
            raise ZevmProviderError(f"Test account {index} is outside the configured wallet")
        address, key = self._derive_accounts(index, 1)[0]
        return cast(
            TestAccountAPI,
            self.account_manager.test_accounts.init_test_account(index, address, key),
        )

    def connect(self) -> None:
        self._connect()

    def start(self, timeout: int = 20) -> None:
        self._connect(timeout)

    def _connect(self, timeout: float | None = None) -> None:
        if self._session is not None:
            raise ZevmProviderError("Already connected. Disconnect before connecting again.")
        cfg = self._active_settings = self.settings
        duration = timeout if timeout is not None else cfg.request_timeout
        deadline: ReadinessDeadline | None = None

        def ready(port: int) -> bool:
            uri = endpoint(cfg.host, port)
            try:
                response = session.post(
                    uri,
                    json={"jsonrpc": "2.0", "id": 1, "method": "web3_clientVersion", "params": []},
                    timeout=min(
                        deadline.remaining() if deadline else duration, cfg.request_timeout
                    ),
                )
                response.raise_for_status()
                payload = response.json()
            except requests.ConnectionError as err:
                if cfg.manage_process and self.allow_start:
                    return False
                raise ZevmProviderError(f"Cannot reach ZEVM at {uri}: {err}") from err
            except (requests.RequestException, ValueError) as err:
                raise ZevmProviderError(f"Invalid ZEVM readiness response at {uri}: {err}") from err
            if deadline is not None:
                deadline.remaining()
            if isinstance(payload, dict) and "error" in payload:
                raise ZevmProviderError(
                    f"Invalid ZEVM readiness response at {uri}: {payload['error']}"
                )
            version = payload.get("result") if isinstance(payload, dict) else None
            if not isinstance(version, str) or not version.lower().startswith("zevm/"):
                raise ZevmProviderError(f"Expected a ZEVM client at {uri}, received {version!r}")
            self._client_version = version
            self._port = port
            self._web3 = Web3(
                HTTPProvider(
                    uri,
                    session=session,
                    request_kwargs={"timeout": cfg.request_timeout},
                    exception_retry_configuration=None,
                )
            )
            return True

        try:
            session = self._session = requests.Session()
            if cfg.host in ("127.0.0.1", "localhost", "::1"):
                session.trust_env = False
            if cfg.manage_process and self.allow_start:
                with exclusive_listener(
                    cfg.host, cfg.port, self.base_logs_path.parent / "startup.lock"
                ):
                    command = self.build_command()
                    deadline = ReadinessDeadline(duration)
                    self._node.start(command, ready, deadline)
                self.process = self._node.child
            else:
                if not cfg.port:
                    raise ZevmProviderError("An explicit port is required to attach to ZEVM")
                ready(cfg.port)
        except BaseException as err:
            try:
                self.disconnect()
            except Exception:
                logging.getLogger(__name__).exception("Failed to clean up after ZEVM startup")
            if isinstance(err, OSError):
                raise ZevmSubprocessError(f"Could not prepare ZEVM: {err}") from err
            raise

    def stop(self) -> None:
        self.disconnect()

    def disconnect(self) -> None:
        with ExitStack() as cleanup:
            if self._directory is not None:
                cleanup.callback(self._directory.cleanup)
                self._directory = None
            # NodeProcess retains a live child if stopping fails, so disconnect can retry.
            cleanup.callback(self._node.stop)
            if self._session is not None:
                cleanup.callback(self._session.close)
                self._session = None
            self.process = None
            self._web3 = None
            self._active_settings = None
            self._port = self._client_version = None
            self._next_time, self._offset = None, 0
            self._snapshot_times.clear()
            self._transaction_trace_cache.clear()
            self.__dict__.pop("chain_id", None)

    def _make_request(self, rpc: str, parameters: Iterable[Any] | None = None) -> Any:
        try:
            reply = self.web3.provider.make_request(RPCEndpoint(rpc), list(parameters or ()))
        except (requests.RequestException, ValueError) as err:
            raise ZevmProviderError(f"{rpc} transport failure: {err}") from err
        if not isinstance(reply, dict):
            raise ZevmProviderError(f"{rpc} response must be an object")
        if "error" in reply:
            error = reply["error"]
            if isinstance(error, dict) and isinstance(error.get("message", ""), str):
                if error.get("code") == 3 or "revert" in error.get("message", "").lower():
                    raise Web3Revert(error.get("message"), data=error.get("data"))
            raise ZevmProviderError(f"{rpc} failed: {error}")
        if "result" not in reply:
            raise ZevmProviderError(f"{rpc} response is missing result")
        return reply["result"]

    def get_virtual_machine_error(self, exception: Exception, **kwargs: Any) -> VirtualMachineError:
        response = getattr(exception, "rpc_response", None)
        nested = response.get("error") if isinstance(response, dict) else None
        error = nested if isinstance(nested, dict) else {}
        if exception.args and isinstance(exception.args[0], dict):
            error = exception.args[0]
        data = error.get("data") or getattr(exception, "data", None)
        message = str(error.get("message") or (exception.args[0] if exception.args else exception))
        if (
            isinstance(exception, Web3Revert)
            or error.get("code") == 3
            or "execution reverted" in message.lower()
        ):
            reason = message.removeprefix("execution reverted: ")
            if isinstance(data, str) and data.startswith("0x") and data != "0x":
                try:
                    raw = bytes.fromhex(data[2:])
                    if raw[:4] == bytes.fromhex("08c379a0"):
                        reason = str(decode(["string"], raw[4:])[0])
                    elif raw[:4] == bytes.fromhex("4e487b71"):
                        code = int(decode(["uint256"], raw[4:])[0])
                        reason = PANIC_ERROR_CODES.get(f"{code:02x}", f"Panic {code:#x}")
                    else:
                        reason = data
                except (DecodingError, ValueError, OverflowError) as err:
                    reason = f"Malformed revert data {data}: {err}"
            return ContractLogicError(reason, base_err=exception, **kwargs)
        return super().get_virtual_machine_error(exception, **kwargs)

    def _changed(self, method: str, *args: object) -> bool:
        if self.make_request(method, args) is not True:
            raise ZevmProviderError(f"{method} did not apply the requested change")
        return True

    @property
    def auto_mine(self) -> bool:
        result = self.make_request("zevm_getAutomine")
        if not isinstance(result, bool):
            raise ZevmProviderError(f"Invalid automine response: {result!r}")
        return result

    @auto_mine.setter
    def auto_mine(self, value: bool) -> None:
        self._changed("zevm_setAutomine", value)

    def snapshot(self) -> str:
        result = self.make_request("evm_snapshot")
        index = _parse_hex(result, "snapshot ID", 256)
        self._snapshot_times[index] = self._next_time, self._offset
        return cast(str, result)

    def restore(self, snapshot_id: SnapshotID) -> None:
        if isinstance(snapshot_id, bytes):
            snapshot_id = int.from_bytes(snapshot_id, "big")
        if isinstance(snapshot_id, int):
            key, index = quantity(snapshot_id), snapshot_id
        else:
            key = snapshot_id
            index = _parse_hex(key, "snapshot ID", 256)
        if self.make_request("evm_revert", [key]) is not True:
            raise ZevmProviderError(f"Unknown or invalidated ZEVM snapshot {key!r}")
        self._next_time, self._offset = self._snapshot_times.get(index, (None, 0))
        self._snapshot_times = {k: v for k, v in self._snapshot_times.items() if k < index}
        self._transaction_trace_cache.clear()

    def mine(self, num_blocks: int = 1, interval: int | None = None) -> None:
        args = [quantity(num_blocks, 64)]
        if interval is not None:
            args.append(quantity(interval, 64))
        self._changed("evm_mine", *args)

    def set_timestamp(self, new_timestamp: int) -> None:
        head = self.web3.eth.block_number
        self._changed("evm_setNextBlockTimestamp", quantity(new_timestamp, 64))
        self._next_time = head, new_timestamp

    def increase_time(self, seconds: int) -> int:
        result = self.make_request("evm_increaseTime", [quantity(seconds, 64)])
        self._offset = _parse_hex(result, "evm_increaseTime response", 64)
        return self._offset

    def get_block(self, block_id: BlockID) -> BlockAPI:
        block = super().get_block(block_id)
        if block_id == "pending":
            # ZEVM aliases pending to latest. Ape reads this field to schedule the next mine.
            timestamp = (
                self._next_time[1]
                if self._next_time and self._next_time[0] == block.number
                else max(block.timestamp + 1, int(time.time()) + self._offset)
            )
            block = block.model_copy(update={"timestamp": timestamp})
        return block

    @property
    def pending_timestamp(self) -> int:
        return self.get_block("pending").timestamp

    @pending_timestamp.setter
    def pending_timestamp(self, timestamp: int) -> None:
        self.set_timestamp(timestamp)

    def set_balance(self, address: AddressType, amount: int) -> None:
        self._changed("zevm_setBalance", address, quantity(amount))

    def set_nonce(self, address: AddressType, nonce: int) -> None:
        self._changed("zevm_setNonce", address, quantity(nonce, 64))

    def set_code(self, address: AddressType, code: ContractCode) -> bool:
        try:
            data = HexBytes(code).to_0x_hex()
        except ValueError as err:
            raise ZevmProviderError(f"Invalid contract bytecode: {err}") from err
        return self._changed("zevm_setCode", address, data)

    def set_storage(self, address: AddressType, slot: int, value: HexBytes) -> None:
        quantity(slot)
        if len(value) > 32:
            raise ZevmProviderError("Storage value exceeds 32 bytes")
        self._changed("zevm_setStorageAt", address, f"0x{slot:064x}", f"0x{value.hex():0>64}")

    def unlock_account(self, address: AddressType) -> bool:
        return self._changed("zevm_impersonateAccount", address)

    def relock_account(self, address: AddressType) -> bool:
        return self._changed("zevm_stopImpersonatingAccount", address)

    def reset_fork(self, block_number: int | None = None) -> None:
        params = []
        if block_number is not None:
            metadata = self.make_request("zevm_metadata")
            if not isinstance(metadata, Mapping):
                raise ZevmProviderError("Invalid ZEVM fork metadata")
            url = metadata.get("forkUrl")
            if url is None or url == "":
                raise ZevmProviderError("Connect to a fork before specifying a reset block")
            follow = metadata.get("forkFollow")
            if not isinstance(url, str) or not isinstance(follow, bool):
                raise ZevmProviderError("Invalid ZEVM fork metadata")
            params.append(
                {
                    "url": url,
                    "blockNumber": quantity(block_number, 64),
                    "follow": follow,
                }
            )
        self._changed("zevm_reset", *params)
        self._next_time, self._offset = None, 0
        self._snapshot_times.clear()
        self._transaction_trace_cache.clear()


class ZevmForkProvider(ZevmProvider):
    def _fork_url(self, settings: ZevmConfig) -> str:
        if settings.fork.url:
            return str(settings.fork.url)
        upstream = cast(ForkedNetworkAPI, self.network).upstream_provider
        if not (url := upstream.connection_str):
            raise ZevmProviderError("Configure zevm.fork.url or an HTTP upstream Ape provider")
        return url
