"""Receivers reached through another integration's private channel.

For radios that offer no ``radio_frequency`` receiver entity: Home Assistant
releases before 2026.11 have none at all, ESPHome devices get one from 2026.12,
and hass-hackrf-proxy releases before its receiver entity. Each private
channel is one :class:`LegacySource` implementation, named by the config entry
that owns the radio: ``"<domain>:<config entry id>"``, which is what a config
entry stores. The domain says which implementation applies, the entry id which
radio.

The channels:

- ``hackrf_proxy``: the dispatcher signal :data:`SIGNAL_RX_FRAME`, formatted
  with the config entry id, on which hass-hackrf-proxy re-broadcasts the
  daemon's ``rx_frame`` payload verbatim: ``{"timings": [...]}``.
- ``esphome``: the native API's ``InfraredRFReceiveEvent``, which a device
  emits for every burst its ``radio_frequency`` receiver hears and
  aioesphomeapi exposes as a subscription; reached through the esphome
  integration's ``runtime_data``. The same event carries infrared
  receptions, which are set aside.

This module is deleted whole once the minimum Home Assistant has receiver
entities for every radio it serves; :mod:`.receiver` marks each line that
reaches into it with ``legacy:``.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

if TYPE_CHECKING:
    from aioesphomeapi import InfraredRFReceiveEvent
    from homeassistant.components.esphome.entry_data import RuntimeEntryData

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


class EsphomeSource(LegacySource):
    """Frames from an ESPHome device, off the native API's receive event.

    Nothing orders this integration after esphome, so the device's entry may
    not be loaded when the subscription is asked for, and it is unloaded and
    set up again whenever the user reloads it. The subscription therefore
    follows the entry's state: attached to the entry's runtime data when it
    is loaded, let go when it stops being loaded. Within a loaded entry, a
    native API subscription lives on one connection and dies with it, so it
    is made again on every reconnect.
    """

    domain = "esphome"

    async def async_available(self) -> bool:
        """Ask the device whether it has a ``radio_frequency`` receiver.

        Home Assistant releases without ESPHome receiver entities file only
        RF transmitters in their record of the device (``runtime_data.info``),
        so the device itself is asked for its entity list — the same round
        trip the esphome integration makes on every connect. It is paid only
        here, on the user-paced picker path.
        """
        # Deferred so the integration imports on installs without ESPHome.
        from aioesphomeapi import RadioFrequencyCapability, RadioFrequencyInfo  # noqa: PLC0415

        if self.entry.state is not ConfigEntryState.LOADED:
            return False
        entry_data: RuntimeEntryData = self.entry.runtime_data
        if not entry_data.available:
            return False
        infos, _ = await entry_data.client.list_entities_services()
        return any(
            isinstance(info, RadioFrequencyInfo)
            and info.capabilities & RadioFrequencyCapability.RECEIVER
            for info in infos
        )

    @callback
    def async_subscribe(self, handler: FrameHandler) -> CALLBACK_TYPE:
        """Subscribe to receive events for as long as the device entry lives."""
        # Deferred so the integration imports on installs without ESPHome.
        from aioesphomeapi import InfraredInfo  # noqa: PLC0415

        entry = self.entry
        unsub_update: CALLBACK_TYPE | None = None
        unsub_receive: CALLBACK_TYPE | None = None

        @callback
        def on_event(event: InfraredRFReceiveEvent) -> None:
            # One event carries both infrared and RF receptions. RF is
            # recognised as "not one of the infrared entities", which Home
            # Assistant does keep a record of. Whatever else slips through is
            # not a Proflame frame and fails to decode.
            entry_data: RuntimeEntryData = entry.runtime_data
            if (event.device_id, event.key) in entry_data.info.get(InfraredInfo, {}):
                _LOGGER.debug("%s: set aside an infrared reception", entry.title)
                return
            timings = list(event.timings)
            _log_heard(entry.title, timings)
            handler(timings)

        @callback
        def on_device_update() -> None:
            nonlocal unsub_receive
            entry_data: RuntimeEntryData = entry.runtime_data
            if not entry_data.available:
                if unsub_receive is not None:
                    _LOGGER.debug("%s is offline; listening again once it is back", entry.title)
                unsub_receive = None
            elif unsub_receive is None:
                unsub_receive = entry_data.client.subscribe_infrared_rf_receive(on_event)
                _LOGGER.debug("listening to %s", entry.title)

        @callback
        def attach() -> None:
            nonlocal unsub_update
            if unsub_update is not None:
                return
            entry_data: RuntimeEntryData = entry.runtime_data
            unsub_update = entry_data.async_subscribe_device_updated(on_device_update)
            on_device_update()

        @callback
        def detach() -> None:
            nonlocal unsub_update, unsub_receive
            if unsub_update is not None:
                unsub_update()
                unsub_update = None
            if unsub_receive is not None:
                unsub_receive()
                unsub_receive = None

        @callback
        def on_state_change() -> None:
            if entry.state is ConfigEntryState.LOADED:
                attach()
            else:
                detach()

        if entry.state is ConfigEntryState.LOADED:
            attach()
        else:
            _LOGGER.debug("%s is not loaded; listening once it is", entry.title)
        unsub_state = entry.async_on_state_change(on_state_change)

        @callback
        def unsubscribe() -> None:
            unsub_state()
            detach()

        return unsubscribe


_IMPLEMENTATIONS: dict[str, type[LegacySource]] = {
    HackrfProxySource.domain: HackrfProxySource,
    EsphomeSource.domain: EsphomeSource,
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
def async_get_source(hass: HomeAssistant, source_id: str) -> LegacySource | None:
    """The source a persisted id names, or None if its radio is gone."""
    domain, _, entry_id = source_id.partition(":")
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != domain or domain not in _IMPLEMENTATIONS:
        return None
    return _IMPLEMENTATIONS[domain](hass, entry)


@callback
def async_source_for_entry(hass: HomeAssistant, entry_id: str) -> LegacySource | None:
    """The source a config entry offers, if its integration has a channel here."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain not in _IMPLEMENTATIONS:
        return None
    return _IMPLEMENTATIONS[entry.domain](hass, entry)
