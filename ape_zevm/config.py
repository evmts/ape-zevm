from pathlib import Path
from typing import Literal

from ape.api.config import PluginConfig
from ape.utils.testing import DEFAULT_TEST_HD_PATH, DEFAULT_TEST_MNEMONIC
from pydantic import Field, HttpUrl, model_validator
from pydantic_settings import SettingsConfigDict
from typing_extensions import Self

U64_MAX = (1 << 64) - 1
FORK_TIMES = ("shanghai", "cancun", "prague", "osaka")


class ForkConfig(PluginConfig):
    model_config = SettingsConfigDict(extra="forbid")
    url: HttpUrl | None = None
    block_number: int | None = Field(None, ge=0, le=U64_MAX)


class ZevmConfig(PluginConfig):
    model_config = SettingsConfigDict(extra="forbid")
    host: str = Field("127.0.0.1", min_length=1)
    port: int = Field(0, ge=0, le=65535)
    binary_path: Path | None = None
    evm_version: Literal["paris", "shanghai", "cancun", "prague", "osaka"] | None = None
    gas_limit: int | None = Field(None, gt=0, le=U64_MAX)
    mnemonic: str = Field(DEFAULT_TEST_MNEMONIC, repr=False, min_length=1)
    hd_path: str = DEFAULT_TEST_HD_PATH
    number_of_accounts: int = Field(10, gt=0)
    fork: ForkConfig = Field(default_factory=ForkConfig)
    manage_process: bool = True
    request_timeout: float = Field(10.0, gt=0, allow_inf_nan=False)
    datadir: Path | None = None
    storage_engine: Literal["flat_lsm", "legacy_disk"] | None = None
    cache_mb: int | None = Field(None, ge=16)
    history_retention: int | None = Field(None, ge=0, le=U64_MAX)
    era1_dir: Path | None = None
    metrics_port: int | None = Field(None, ge=1, le=65535)
    debug_shadow_rpc: HttpUrl | None = None
    debug_shadow_dump: Path | None = None
    extra_args: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_endpoint(self) -> Self:
        if not self.manage_process and not self.port:
            raise ValueError("Set port to the existing ZEVM listener when manage_process is false")
        if self.manage_process and self.host not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("ZEVM enables development RPCs only on a loopback listener")
        if (self.storage_engine or self.cache_mb or self.era1_dir) and self.datadir is None:
            raise ValueError("Set datadir when configuring storage_engine, cache_mb, or era1_dir")
        reserved = {
            "--host",
            "--port",
            "--mode",
            "--block-gas-limit",
            "--fork-url",
            "--fork-block-number",
            "--datadir",
            "--storage-engine",
            "--cache-mb",
            "--history-retention",
            "--era1-dir",
            "--metrics-port",
            "--debug-shadow-rpc",
            "--debug-shadow-dump",
        }
        # Custom node config and genesis files stay available until a setting
        # generates the same flag.
        if self.evm_version is not None:
            reserved.add("--config")
        if self.has_custom_wallet():
            reserved.add("--genesis")
        if conflict := next((v for v in self.extra_args if v.split("=")[0] in reserved), None):
            raise ValueError(f"Configure {conflict} through the provider settings")
        return self

    def has_custom_wallet(self) -> bool:
        return (
            self.mnemonic != DEFAULT_TEST_MNEMONIC
            or self.hd_path.rstrip("/") != DEFAULT_TEST_HD_PATH
            or self.number_of_accounts != 10
        )

    def hardfork_schedule(self) -> dict[str, int]:
        if self.evm_version is None:
            return {}
        forks = ("paris", *FORK_TIMES)
        return {
            f"{fork}Timestamp": 0
            if forks.index(fork) <= forks.index(self.evm_version)
            else (1 << 63) - 1
            for fork in FORK_TIMES
        }
