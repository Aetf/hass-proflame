"""Receivers reached through another integration's private channel.

For radios that offer no ``radio_frequency`` receiver entity: Home Assistant
releases before 2026.11 have none at all, and neither do hass-hackrf-proxy
releases before its receiver entity. Each private channel is one
:class:`LegacySource` implementation, named by the config entry that owns the
radio: ``"<domain>:<config entry id>"``, which is what a config entry stores.
The domain says which implementation applies, the entry id which radio.

The one channel is ``hackrf_proxy``: the dispatcher signal
:data:`SIGNAL_RX_FRAME`, formatted with the config entry id, on which
hass-hackrf-proxy re-broadcasts the daemon's ``rx_frame`` payload verbatim:
``{"timings": [...]}``.

A stored id can also name a radio whose domain has no implementation here
(``esphome:<entry id>``, stored by earlier releases). It still names that
radio's config entry, which :func:`async_entry_of` resolves so the receiver
can move onto that entry's receiver entity.

This module is deleted whole once the minimum Home Assistant has receiver
entities for every radio it serves; :mod:`.receiver` marks each line that
reaches into it with ``legacy:``.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

if TYPE_CHECKING:
    from .receiver import FrameHandler

_LOGGER = logging.getLogger(__name__)

#: Dispatcher signal the hackrf_proxy integration re-broadcasts frames on,
#: formatted with its config entry id. A cross-repository contract kept as a
#: literal on purpose: hass-hackrf-proxy declares the same string, and
#: importing it would couple this integration to one particular transmitter.
#: The learn-flow test pins the format.
SIGNAL_RX_FRAME = "hackrf_proxy_rx_frame_{}"


def _log_heard(name: str, timings: list[int]) -> None:
    """Record a burst verbatim: enough to replay it through ``decode_burst``."""
    _LOGGER.debug("%s heard %d timings (signed µs): %s", name, len(timings), timings)


class LegacySource(ABC):
    """The receive side of one radio, as seen through its own integration."""

    #: The config entry domain whose radios this implementation listens through.
    domain: ClassVar[str]

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Bind to the config entry that owns the radio."""
        self.hass = hass
        self.entry = entry

    @property
    def id(self) -> str:
        """The persisted name of this source, ``"<domain>:<config entry id>"``."""
        return f"{self.domain}:{self.entry.entry_id}"

    @property
    def name(self) -> str:
        """What to call this source in a picker."""
        return self.entry.title

    @abstractmethod
    async def async_available(self) -> bool:
        """Whether the radio can hear anything right now.

        Decides what the picker lists and preselects, so a source whose radio
        cannot be asked (not loaded, offline) answers no rather than guessing.
        """

    @abstractmethod
    @callback
    def async_subscribe(self, handler: FrameHandler) -> CALLBACK_TYPE:
        """Hand every burst the radio hears to ``handler``; returns the unsubscribe.

        These channels have no use for whether the handler recognised a burst,
        so its answer is dropped.
        """


class HackrfProxySource(LegacySource):
    """Frames from hass-hackrf-proxy, re-broadcast on a dispatcher signal."""

    domain = "hackrf_proxy"

    async def async_available(self) -> bool:
        """Always: the daemon receives whenever it is not transmitting."""
        return True

    @callback
    def async_subscribe(self, handler: FrameHandler) -> CALLBACK_TYPE:
        """Connect to the signal keyed by the proxy's config entry."""

        @callback
        def on_frame(frame: dict[str, Any]) -> None:
            timings = list(frame.get("timings", []))
            _log_heard(self.entry.title, timings)
            handler(timings)

        return async_dispatcher_connect(
            self.hass, SIGNAL_RX_FRAME.format(self.entry.entry_id), on_frame
        )


_IMPLEMENTATIONS: dict[str, type[LegacySource]] = {
    HackrfProxySource.domain: HackrfProxySource,
}


def is_legacy_id(source_id: str) -> bool:
    """Whether a persisted receiver id names a source of this module.

    Entity registry ids are bare hex, so the ``:`` is unambiguous.
    """
    return ":" in source_id


async def async_list_sources(hass: HomeAssistant, exclude: set[str]) -> list[LegacySource]:
    """Every source whose radio can hear right now, for the picker.

    ``exclude`` holds config entry ids whose radios offer a receiver entity;
    the entity stands for them instead.
    """
    candidates = [
        _IMPLEMENTATIONS[entry.domain](hass, entry)
        for entry in hass.config_entries.async_entries()
        if entry.domain in _IMPLEMENTATIONS and entry.entry_id not in exclude
    ]
    return [source for source in candidates if await source.async_available()]


@callback
def async_entry_of(hass: HomeAssistant, source_id: str) -> ConfigEntry | None:
    """The config entry a persisted id names, whether or not it has a channel here.

    Reads only the config entry registry, never the entry's own runtime data.
    """
    domain, _, entry_id = source_id.partition(":")
    entry = hass.config_entries.async_get_entry(entry_id)
    return entry if entry is not None and entry.domain == domain else None


@callback
def async_get_source(hass: HomeAssistant, source_id: str) -> LegacySource | None:
    """The source a persisted id names, or None if its radio is gone."""
    entry = async_entry_of(hass, source_id)
    if entry is None or entry.domain not in _IMPLEMENTATIONS:
        return None
    return _IMPLEMENTATIONS[entry.domain](hass, entry)


@callback
def async_source_for_entry(hass: HomeAssistant, entry_id: str) -> LegacySource | None:
    """The source a config entry offers, if its integration has a channel here."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain not in _IMPLEMENTATIONS:
        return None
    return _IMPLEMENTATIONS[entry.domain](hass, entry)
