"""Diagnostics safe to display: only schema names and developer-controlled text.

Never include configuration values, arbitrary TOML keys, paths or underlying
exception messages in ConfigurationError.
"""


class ConfigurationError(ValueError):
    """A configuration diagnostic containing no user-supplied content."""
