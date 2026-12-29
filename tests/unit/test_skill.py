"""Hold skills/ape-zevm/SKILL.md and the README to the code they describe."""

import contextlib
import io
import re
import sys
from pathlib import Path

import pytest
import yaml
from ape import networks
from ape.utils.testing import DEFAULT_TEST_MNEMONIC

from ape_zevm import exceptions
from ape_zevm.config import ZevmConfig
from ape_zevm.provider import ZevmForkProvider

ROOT = Path(__file__).parents[2]
SKILL = (ROOT / "skills" / "ape-zevm" / "SKILL.md").read_text(encoding="utf8")
README = (ROOT / "README.md").read_text(encoding="utf8")
INSTALL = 'pip install "ape-zevm @ git+https://github.com/evmts/ape-zevm"'
FENCE = re.compile(r"^```(\w+)\n(.*?)^```$", re.M | re.S)


def blocks(text: str, language: str) -> list[str]:
    return [body for name, body in FENCE.findall(text) if name == language]


def test_frontmatter_names_the_skill_directory():
    front = yaml.safe_load(SKILL.split("---\n")[1])
    assert front["name"] == "ape-zevm"
    assert 100 < len(front["description"]) <= 1024
    assert set(front) == {"name", "description"}


def test_install_command_matches_readme_and_no_pypi_install_is_documented():
    assert INSTALL in blocks(SKILL, "sh")[0]
    assert INSTALL in README
    # ape-zevm has no PyPI release. Remove this guard when release.yml has published one.
    for text in (SKILL, README):
        assert not [code for code in blocks(text, "sh") if re.search(r"install ape-zevm\b", code)]


@pytest.mark.parametrize(
    ("text", "header"),
    [(SKILL, "| Key | Default | Meaning |"), (README, "| Key under `zevm` |")],
    ids=["skill", "readme"],
)
def test_documented_defaults_match_the_plugin(text, header):
    settings = ZevmConfig().model_dump()
    fork = settings.pop("fork")
    settings.update({f"fork.{k}": v for k, v in fork.items()})
    rows = text.split(header, 1)[1].split("\n\n", 1)[0].splitlines()[2:]
    assert len(rows) == len(settings)
    table = {}
    for row in rows:
        _, key, default, *_ = row.split("|")
        table[key.strip().strip("`")] = default.strip()
    assert table.keys() == settings.keys()
    for key, value in settings.items():
        if key == "mnemonic":
            if text == SKILL:
                assert value == DEFAULT_TEST_MNEMONIC
                expected = "Ape's test mnemonic"
            else:
                assert value.split() == ["test"] * 11 + ["junk"]
                expected = "`test` × 11 + `junk`"
        elif value is None:
            delegated = {
                "evm_version",
                "gas_limit",
                "storage_engine",
                "cache_mb",
                "history_retention",
            }
            expected = "node default" if key in delegated else "unset"
        else:
            rendered = str(value).lower() if isinstance(value, bool) else str(value)
            expected = f"`{rendered}`"
        assert table[key] == expected, key


def local_args(settings):
    provider = networks.ethereum.local.get_provider(
        "zevm", provider_settings={**settings, "binary_path": sys.executable}
    )
    try:
        return provider.build_command()[1:]
    finally:
        provider.disconnect()


@pytest.mark.parametrize("text", [SKILL, README], ids=["skill", "readme"])
def test_fork_example_pins_the_documented_block_without_contacting_an_upstream(text):
    configs = [yaml.safe_load(body).get("zevm", {}) for body in blocks(text, "yaml")]
    (example,) = [cfg for cfg in configs if "fork" in cfg]
    base = ["--host", "127.0.0.1", "--port", "0"]
    assert local_args({}) == base
    assert local_args(example) == [
        *base,
        "--fork-url",
        "https://your-archive-node.example/rpc",
        "--fork-block-number",
        "21000000",
    ]


def test_readme_persistent_storage_example_builds_the_documented_command():
    configs = [yaml.safe_load(body).get("zevm", {}) for body in blocks(README, "yaml")]
    (example,) = [cfg for cfg in configs if "datadir" in cfg]
    args = local_args(example)
    assert len(args) == 20
    assert dict(zip(args[::2], args[1::2], strict=True)) == {
        "--host": "127.0.0.1",
        "--port": "0",
        "--datadir": str(Path.home() / ".local/share/ape-zevm/dev"),
        "--storage-engine": "flat_lsm",
        "--cache-mb": "256",
        "--history-retention": "10064",
        "--era1-dir": "/path/to/era1",
        "--metrics-port": "6060",
        "--debug-shadow-rpc": "http://127.0.0.1:18545/",
        "--debug-shadow-dump": "shadow-diff-dump.json",
    }


def test_yaml_examples_validate():
    seen = 0
    for text in (SKILL, README):
        for body in blocks(text, "yaml"):
            data = yaml.safe_load(body)
            assert set(data) <= {"zevm", "ethereum"}
            if "zevm" in data:
                ZevmConfig.model_validate(data["zevm"])
                seen += 1
    assert seen >= 4


def test_offline_examples_print_the_documented_output(tmp_path, monkeypatch):
    fake = tmp_path / "zevm"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    monkeypatch.setenv("ZEVM_BIN", str(fake))
    pairs = re.findall(
        r"^```python\n(# offline\n.*?)^```\n\n```text\n(.*?)^```$", SKILL, re.M | re.S
    )
    assert len(pairs) == 2
    for code, expected in pairs:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, "SKILL.md", "exec"), {"__name__": "skill"})
        printed = out.getvalue().replace(str(fake), "<zevm>")
        printed = re.sub(r"\S+/ape-zevm-[^/\s]+/", "<tmp>/", printed)
        assert printed == expected


def test_every_python_example_compiles_and_names_real_exceptions():
    for text in (SKILL, README):
        for body in blocks(text, "python"):
            compile(body, "example", "exec")
    named = set(re.findall(r"`(Zevm\w+Error)`", SKILL))
    assert named == {"ZevmNotFoundError", "ZevmSubprocessError", "ZevmProviderError"}
    assert all(
        issubclass(getattr(exceptions, name), exceptions.ZevmProviderError) for name in named
    )
    assert issubclass(exceptions.ZevmNotFoundError, exceptions.ZevmSubprocessError)


def test_method_table_names_real_provider_methods():
    table = SKILL.split("| Method | Effect |", 1)[1].split("\n\n", 1)[0]
    methods = re.findall(r"^\| `(\w+)\(", table, re.M)
    assert len(methods) == 12
    for name in methods:
        assert callable(getattr(ZevmForkProvider, name)), name
    assert isinstance(ZevmForkProvider.auto_mine, property)


@pytest.mark.parametrize("network", ["local", "mainnet-fork", "sepolia-fork", "holesky-fork"])
def test_documented_networks_are_registered(network):
    from ape_zevm import providers

    assert network in {name for _, name, _ in providers()}
    assert f"── {network}" in SKILL
