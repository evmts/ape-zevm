"""Check real schedules and commands against literal tables, without starting a node."""

import json
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from ape import networks
from hypothesis import example, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from ape_zevm.config import ZevmConfig

NEVER = 9223372036854775807
FORK_KEYS = ("shanghaiTimestamp", "cancunTimestamp", "pragueTimestamp", "osakaTimestamp")
SCHEDULES = {
    "paris": (NEVER, NEVER, NEVER, NEVER),
    "shanghai": (0, NEVER, NEVER, NEVER),
    "cancun": (0, 0, NEVER, NEVER),
    "prague": (0, 0, 0, NEVER),
    "osaka": (0, 0, 0, 0),
}
# Published addresses for the standard "test ... junk" development mnemonic.
DEV_ADDRESSES = (
    "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266",
    "0x70997970C51812dc3A010C7d01b50e0d17dc79C8",
    "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC",
)
# Several tokens only share a prefix with a managed flag, so they must pass through.
OPAQUE = ("--mining", "manual", "--portable=1", "--configure", "--host-label", "two words", "")
RESERVED = ("--host", "--port=1", "--mode=dev", "--datadir", "--fork-url=http://x?a=b")
U64 = st.integers(0, 2**64 - 1)
VERSIONS = st.sampled_from([None, *SCHEDULES])
OPTIONS = {
    "gas_limit": st.integers(1, 2**64 - 1),
    "evm_version": st.sampled_from(list(SCHEDULES)),
    "fork_url": st.sampled_from(["http://localhost:8100/rpc", "https://example.org/rpc?a=1&b=2"]),
    "fork_block": U64,
    "datadir": st.just("/srv/node state"),
    "storage_engine": st.sampled_from(["flat_lsm", "legacy_disk"]),
    "cache_mb": st.integers(16, 2**20),
    "history_retention": U64,
    "era1_dir": st.just("/srv/era files"),
    "metrics_port": st.integers(1, 65535),
    "debug_shadow_rpc": st.just("http://localhost:8545/reference"),
    "debug_shadow_dump": st.just("/srv/shadow dump.json"),
}


def expected_schedule(version):
    return dict(zip(FORK_KEYS, SCHEDULES[version], strict=True))


@pytest.mark.parametrize("version", SCHEDULES)
def test_schedule_activates_exactly_the_forks_up_to_the_selected_version(version):
    schedule = ZevmConfig(evm_version=version).hardfork_schedule()
    assert list(schedule.items()) == list(expected_schedule(version).items())


@pytest.mark.parametrize("version", ["", "london", "Cancun", "cancun ", "cancunTimestamp"])
def test_unknown_versions_are_rejected_instead_of_scheduled(version):
    with pytest.raises(ValidationError, match="evm_version"):
        ZevmConfig.model_validate({"evm_version": version})


@settings(max_examples=150, deadline=None, derandomize=True)
@given(
    st.fixed_dictionaries({name: st.none() | value for name, value in OPTIONS.items()}),
    st.sampled_from(["127.0.0.1", "localhost", "::1"]),
    st.integers(0, 65535),
    st.sampled_from([10, 1, 2, 3]),
    st.lists(st.sampled_from(OPAQUE), max_size=6),
)
def test_provider_command_matches_ordered_flag_table(options, host, port, count, extra):
    if options["datadir"] is None:
        options.update(storage_engine=None, cache_mb=None, era1_dir=None)
    if options["fork_url"] is None:
        options["fork_block"] = None
    version = options["evm_version"]
    config = {"mode": {"trusted": {"hardfork": expected_schedule(version)}}} if version else None
    alloc = {address: {"balance": "0x21e19e0c9bab2400000"} for address in DEV_ADDRESSES[:count]}
    table = [
        ("--host", host),
        ("--port", port),
        ("--block-gas-limit", options["gas_limit"]),
        ("--config", json.dumps(config) if config else None),
        ("--genesis", json.dumps({"alloc": alloc}) if count != 10 else None),
        ("--fork-url", options["fork_url"]),
        ("--fork-block-number", options["fork_block"]),
        ("--datadir", options["datadir"]),
        ("--storage-engine", options["storage_engine"]),
        ("--cache-mb", options["cache_mb"]),
        ("--history-retention", options["history_retention"]),
        ("--era1-dir", options["era1_dir"]),
        ("--metrics-port", options["metrics_port"]),
        ("--debug-shadow-rpc", options["debug_shadow_rpc"]),
        ("--debug-shadow-dump", options["debug_shadow_dump"]),
    ]
    expected = [token for flag, v in table if v is not None for token in (flag, str(v))]
    overrides = {k: v for k, v in options.items() if k not in ("fork_url", "fork_block")}
    overrides.update(host=host, port=port, number_of_accounts=count, extra_args=extra)
    overrides["fork"] = {"url": options["fork_url"], "block_number": options["fork_block"]}
    overrides["binary_path"] = sys.executable

    node = networks.ethereum.local.get_provider("zevm", provider_settings=overrides)
    try:
        args = node.build_command()
        assert node.build_command() == args
        files = {t: Path(t) for flag, t in pairwise(args) if flag in ("--config", "--genesis")}
        # Substitute file contents for temporary paths, keeping JSON key order significant.
        planned = [json.dumps(json.loads(files[t].read_text())) if t in files else t for t in args]
        assert planned == [sys.executable, *expected, *extra]
    finally:
        node.disconnect()
    assert not any(path.exists() for path in files.values())


@settings(max_examples=300, deadline=None, derandomize=True)
@given(
    st.lists(st.sampled_from([*OPAQUE, *RESERVED, "--config=a=b", "--genesis"]), max_size=6),
    VERSIONS,
    st.sampled_from([10, 1]),
)
@example(["--genesis", "--config=a=b"], None, 10)
@example(["--genesis", "--config=a=b"], "paris", 10)
@example(["--config=a=b", "--genesis"], None, 1)
def test_extra_args_conflict_only_with_flags_the_settings_generate(extra, version, count):
    managed = {*RESERVED}
    managed |= {"--config=a=b"} if version else set()
    managed |= {"--genesis"} if count != 10 else set()
    conflicts = [token for token in extra if token in managed]
    raw = {"extra_args": extra, "evm_version": version, "number_of_accounts": count}
    if conflicts:
        with pytest.raises(ValidationError) as caught:
            ZevmConfig.model_validate(raw)
        assert f"Configure {conflicts[0]} through the provider settings" in str(caught.value)
    else:
        assert ZevmConfig.model_validate(raw).extra_args == extra
