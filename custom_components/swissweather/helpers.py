"""Shared helpers for the Swiss Weather integration."""

import logging
from collections.abc import Hashable


class WarnOnce:
    """Log a warning once per key, downgrading repeats to debug until cleared."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._warned: set[Hashable] = set()

    def warn(self, key: Hashable, message: str, *args: object) -> None:
        if key not in self._warned:
            self._warned.add(key)
            self._logger.warning(message, *args)
        else:
            self._logger.debug(message, *args)

    def clear(self, key: Hashable) -> None:
        self._warned.discard(key)
