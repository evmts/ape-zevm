"""Hold skills/ape-zevm/SKILL.md and the README to the code they describe."""

import contextlib
import io
import re
from pathlib import Path

import pytest
import yaml

from ape_zevm import exceptions
from ape_zevm.config import ForkConfig, ZevmConfig
from ape_zevm.provider import ZevmForkProvider

ROOT = Path(__file__).parents[2]
SKILL = (ROOT / "skills" / "ape-zevm" / "SKILL.md").read_text(encoding="utf8")
README = (ROOT / "README.md").read_text(encoding="utf8")
INSTALL = 'pip install "ape-zevm @ git+https://github.com/evmts/ape-zevm"'
FENCE = re.compile(r"^```(\w+)\n(.*?)^```$", re.M | re.S)


def blocks(text: str, language: str) -> list[str]:
    return [body for name, body in FENCE.findall(text) if name == language]


def config_keys() -> set[str]:
    keys = set(ZevmConfig.model_fields) - {"fork"}
    return keys | {f"fork.{name}" for name in ForkConfig.model_fields}


def table_keys(text: str, heading: str) -> set[str]:
    table = text.split(heading, 1)[1].split("\n\n", 1)[0]
    return set(re.findall(r"^\| `([a-z_.0-9]+)` \|", table, re.M))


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


def test_key_tables_list_every_setting():
    assert table_keys(SKILL, "| Key | Default | Meaning |") == config_keys()
    assert table_keys(README, "| Key under `zevm` |") == config_keys()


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
