from ape.exceptions import ProviderError, SubprocessError


class ZevmProviderError(ProviderError):
    """ZEVM rejected a request or returned an invalid response."""


class ZevmSubprocessError(ZevmProviderError, SubprocessError):
    """The managed ZEVM node could not start or stop cleanly."""


class ZevmNotFoundError(ZevmSubprocessError):
    """The selected ZEVM executable is missing or not executable."""
