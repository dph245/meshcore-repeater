"""Configuration for bounded redundant DIRECT acknowledgements."""
from dataclasses import dataclass
from .config_errors import ConfigurationError


@dataclass(frozen=True)
class AckConfig:
    extra_transmissions: int = 0
    spacing_ms: int = 300

    def __post_init__(self):
        # Four bits on wire; deliberately cap experiments to four total frames.
        if type(self.extra_transmissions) is not int or not 0 <= self.extra_transmissions <= 3:
            raise ConfigurationError('ack.extra_transmissions: expected integer 0..3')
        if type(self.spacing_ms) is not int or not 100 <= self.spacing_ms <= 5000:
            raise ConfigurationError('ack.spacing_ms: expected integer 100..5000')
