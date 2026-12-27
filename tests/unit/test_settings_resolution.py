"""Exercise the shape of overrides supplied by Ape's NetworkManager.fork()."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from ape_zevm.config import ZevmConfig
from ape_zevm.exceptions import ZevmProviderError
from ape_zevm.provider import ZevmForkProvider, ZevmProvider


class SettingsView:
    settings = ZevmProvider.settings
    network_choice = ZevmProvider.network_choice
    connection_id = ZevmProvider.connection_id
    uri = ZevmProvider.uri
    name = "zevm"
    _active_settings = None
    _port = None

    def __init__(self, **overrides):
        self.network = SimpleNamespace(
            ecosystem=SimpleNamespace(name="ethereum"),
            name="mainnet-fork",
            choice="ethereum:mainnet-fork",
        )
        self.config = ZevmConfig()
        self.provider_settings = overrides


def test_active_settings_take_priority_over_later_invalid_overrides():
    view = SettingsView(port=-1)
    active = ZevmConfig(port=7777)
    view._active_settings = active
    assert view.settings is active
    view._active_settings = None
    with pytest.raises(ValidationError, match="port"):
        _ = view.settings


def test_auto_host_discards_inherited_fixed_port():
    view = SettingsView(host="auto")
    view.config = ZevmConfig(host="::1", port=8765)
    assert view.uri == "http://127.0.0.1:0"
    assert view.config.port == 8765


def test_partial_fork_override_inherits_url_and_other_provider_options():
    view = SettingsView(fork={"block_number": 0})
    view.config = ZevmConfig.model_validate(
        {"fork": {"url": "https://example.org/rpc", "block_number": 20}, "gas_limit": 500}
    )
    merged = view.settings
    assert str(merged.fork.url) == "https://example.org/rpc"
    assert merged.fork.block_number == 0 and merged.gas_limit == 500
    assert view.config.fork.block_number == 20


def test_explicit_null_unpins_inherited_fork_without_dropping_url():
    view = SettingsView(fork={"block_number": None})
    view.config = ZevmConfig.model_validate(
        {"fork": {"url": "http://localhost:9000/rpc", "block_number": 42}}
    )
    assert view.settings.fork.block_number is None
    assert view.settings.fork.url == view.config.fork.url


def test_network_specific_overrides_take_priority_over_generic_fork_settings():
    view = SettingsView(
        fork={"block_number": 5, "ethereum": {"mainnet-fork": {"block_number": 10}}}
    )
    assert view.settings.fork.block_number == 10


def test_exact_fork_key_wins_when_alias_is_also_present():
    view = SettingsView(
        fork={
            "ethereum": {
                "mainnet": {"upstream_provider": "http://localhost:8000/wrong"},
                "mainnet-fork": {"upstream_provider": "http://localhost:8000/right"},
            }
        }
    )
    assert str(view.settings.fork.url) == "http://localhost:8000/right"


def test_base_network_alias_translates_upstream_and_ignores_unrelated_networks():
    view = SettingsView(
        fork={
            "ethereum": {
                "mainnet": {"upstream_provider": "https://example.org/rpc?chain=1"},
                "sepolia": {"block_number": 12},
            }
        }
    )
    assert str(view.settings.fork.url) == "https://example.org/rpc?chain=1"
    assert view.settings.fork.block_number is None


def test_standard_upstream_headers_are_accepted_case_insensitively_without_mutating_input():
    nested = {
        "upstream_provider": "http://localhost:9999/rpc",
        "upstream_provider_request_headers": {
            "User-Agent": "ape",
            "CONTENT-TYPE": "application/json",
            "Accept": "*/*",
        },
    }
    overrides = {"ethereum": {"mainnet": nested}}
    before = deepcopy(overrides)
    view = SettingsView(fork=overrides)
    assert str(view.settings.fork.url) == nested["upstream_provider"]
    assert overrides == before


def test_unsupported_upstream_headers_fail_before_command_construction():
    nested = {"upstream_provider_request_headers": {"X-Example": "unsupported"}}
    view = SettingsView(fork={"ethereum": {"mainnet": nested}})
    with pytest.raises(ZevmProviderError, match="fork URL"):
        _ = view.settings


def test_unknown_nested_setting_is_validated_after_network_selection():
    view = SettingsView(fork={"ethereum": {"mainnet": {"block_height": 1}}})
    with pytest.raises(ValidationError, match="block_height"):
        _ = view.settings


def test_fork_provider_uses_explicit_url_without_loading_an_upstream_provider():
    view = SettingsView(fork={"url": "http://localhost:8888/rpc"})
    assert ZevmForkProvider._fork_url(view, view.settings) == "http://localhost:8888/rpc"


def test_fork_provider_inherits_the_upstream_connection_when_unconfigured():
    view = SettingsView()
    view.network.upstream_provider = SimpleNamespace(connection_str="http://localhost:8888/proxy")
    assert ZevmForkProvider._fork_url(view, view.settings) == "http://localhost:8888/proxy"


def test_fork_provider_reports_missing_http_connection_on_upstream():
    view = SettingsView()
    view.network.upstream_provider = SimpleNamespace(connection_str=None)
    with pytest.raises(ZevmProviderError, match="HTTP upstream"):
        ZevmForkProvider._fork_url(view, view.settings)


def test_managed_connection_identity_is_unique_and_stable_across_port_assignment():
    first, second = SettingsView(), SettingsView()
    initial = first.connection_id
    assert initial != second.connection_id
    first._port = 19191
    assert first.connection_id == initial
    assert first.uri == "http://127.0.0.1:19191"


def test_attachments_use_the_network_and_endpoint_as_their_shared_identity():
    first = SettingsView(manage_process=False, host="::1", port=9191)
    other = SettingsView(manage_process=False, host="::1", port=9191)
    assert (
        first.connection_id == other.connection_id == "ethereum:mainnet-fork:zevm:http://[::1]:9191"
    )
    other.network.choice = "ethereum:sepolia-fork"
    assert first.connection_id != other.connection_id


def test_inherited_extra_args_are_revalidated_when_overrides_generate_config():
    view = SettingsView(evm_version="cancun")
    view.config = ZevmConfig(extra_args=["--config=node.json"])
    with pytest.raises(ValidationError, match="Configure --config"):
        _ = view.settings
