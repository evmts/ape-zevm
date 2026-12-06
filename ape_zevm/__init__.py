from collections.abc import Iterator
from typing import TYPE_CHECKING

from ape import plugins
from ape.plugins.config import Config
from ape.plugins.network import ProviderPlugin

if TYPE_CHECKING:
    from .config import ZevmConfig
    from .provider import ZevmProvider


@plugins.register(Config)
def config_class() -> type["ZevmConfig"]:
    from .config import ZevmConfig

    return ZevmConfig


@plugins.register(ProviderPlugin)
def providers() -> Iterator[tuple[str, str, type["ZevmProvider"]]]:
    from ape.api.networks import LOCAL_NETWORK_NAME
    from ape_ethereum.ecosystem import NETWORKS

    from .provider import ZevmForkProvider, ZevmProvider

    yield "ethereum", LOCAL_NETWORK_NAME, ZevmProvider
    for network in NETWORKS:
        yield "ethereum", f"{network}-fork", ZevmForkProvider
