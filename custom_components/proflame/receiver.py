"""Where the bursts a radio hears come from.

A receiver is a ``radio_frequency`` receiver entity. The config entry stores its
entity registry id, as it does the transmitter's, and the bursts it hears
arrive through ``radio_frequency.async_subscribe_receiver``.

Radios that offer no receiver entity are reached through
:mod:`.receiver_legacy` instead. Every line here that reaches into it is
marked ``legacy:``; retiring that module means deleting those lines and
narrowing :data:`FrameSource` to :class:`ReceiverEntitySource`.

Timings are signed microseconds, positive for a mark and negative for a space,
and handset following and remote learning see nothing but that list.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from homeassistant.components import radio_frequency
from homeassistant.components.radio_frequency import ModulationType
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from . import receiver_legacy  # legacy:

if TYPE_CHECKING:
    from homeassistant.components.radio_frequency import RadioFrequencyReceivedSignal

_LOGGER = logging.getLogger(__name__)

#: Takes one burst; answers whether it held a Proflame frame meant for this
#: integration. A receiver entity counts a burst as heard only when one of its
#: consumers recognises it.
type FrameHandler = Callable[[list[int]], bool]

#: The registry's ``original_device_class`` of a receiver entity.
_RECEIVER_DEVICE_CLASS = "receiver"

# legacy: Home Assistant releases before 2026.11 have no receiver entities.
_HAS_RECEIVER_ENTITIES = hasattr(radio_frequency, "async_subscribe_receiver")


class ReceiverEntitySource:
    """A ``radio_frequency`` receiver entity."""

    def __init__(self, hass: HomeAssistant, entity_entry: er.RegistryEntry) -> None:
        """Bind to the receiver's registry entry."""
        self.hass = hass
        self.entity_entry = entity_entry

    @property
    def id(self) -> str:
        """The persisted name of this source: its entity registry id."""
        return self.entity_entry.id

    @property
    def name(self) -> str:
        """What to call this source in a picker."""
        state = self.hass.states.get(self.entity_entry.entity_id)
        return state.name if state is not None else self.entity_entry.entity_id

    async def async_available(self) -> bool:
        """Whether the entity exists and its radio is up."""
        state = self.hass.states.get(self.entity_entry.entity_id)
        return state is not None and state.state != STATE_UNAVAILABLE

    @callback
    def async_subscribe(self, handler: FrameHandler) -> CALLBACK_TYPE:
        """Hand every burst the entity hears to ``handler``; returns the unsubscribe.

        Subscribers live on the entity object, which the radio's integration
        replaces on every reload and which may not exist yet, since nothing
        orders this integration after the radio's. The subscription therefore
        follows availability, as Home Assistant's own receiver consumers do:
        made whenever the entity is available, let go whenever it is not —
        a reload passes through unavailable on its way to the new object.
        """
        hass = self.hass
        entity_id = self.entity_entry.entity_id
        unsub_signal: CALLBACK_TYPE | None = None

        @callback
        def on_signal(signal: RadioFrequencyReceivedSignal) -> bool:
            timings = list(signal.timings)
            _LOGGER.debug(
                "%s heard %d timings (signed µs): %s", entity_id, len(timings), timings
            )
            return handler(timings)

        @callback
        def attach() -> None:
            nonlocal unsub_signal
            try:
                unsub_signal = radio_frequency.async_subscribe_receiver(
                    hass, entity_id, on_signal  # pyright: ignore[reportArgumentType] -- the answer is what home-assistant/core#196465 counts as recognition
                )
            except HomeAssistantError:
                _LOGGER.debug("%s is not a loaded receiver; listening once it is", entity_id)
            else:
                _LOGGER.debug("listening to %s", entity_id)

        @callback
        def detach() -> None:
            nonlocal unsub_signal
            if unsub_signal is not None:
                unsub_signal()
                unsub_signal = None

        @callback
        def follow(state: State | None) -> None:
            if state is None or state.state == STATE_UNAVAILABLE:
                detach()
            elif unsub_signal is None:
                attach()

        @callback
        def on_state_change(event: Event[EventStateChangedData]) -> None:
            follow(event.data["new_state"])

        follow(hass.states.get(entity_id))
        unsub_state = async_track_state_change_event(hass, entity_id, on_state_change)

        @callback
        def unsubscribe() -> None:
            unsub_state()
            detach()

        return unsubscribe


# legacy: narrows to ReceiverEntitySource.
type FrameSource = ReceiverEntitySource | receiver_legacy.LegacySource


@callback
def _async_receiver_of(hass: HomeAssistant, config_entry_id: str) -> er.RegistryEntry | None:
    """The receiver entity a config entry provides, loaded or not."""
    registry = er.async_get(hass)
    return next(
        (
            entity_entry
            for entity_entry in er.async_entries_for_config_entry(registry, config_entry_id)
            if entity_entry.domain == radio_frequency.DOMAIN
            and entity_entry.original_device_class == _RECEIVER_DEVICE_CLASS
        ),
        None,
    )


async def async_list_sources(
    hass: HomeAssistant, frequencies: Iterable[int]
) -> list[FrameSource]:
    """Every source that tunes to one of ``frequencies`` and can hear right now."""
    registry = er.async_get(hass)
    entries: dict[str, er.RegistryEntry] = {}
    if _HAS_RECEIVER_ENTITIES:  # legacy: unconditional
        for frequency in frequencies:
            try:
                entity_ids = radio_frequency.async_get_receivers(
                    hass, frequency, ModulationType.OOK
                )
            except HomeAssistantError:
                # The platform is not loaded, or nothing has a receiver.
                break
            for entity_id in entity_ids:
                if (entity_entry := registry.async_get(entity_id)) is not None:
                    entries.setdefault(entity_entry.id, entity_entry)
    sources: list[FrameSource] = []
    for entity_entry in entries.values():
        source = ReceiverEntitySource(hass, entity_entry)
        if await source.async_available():
            sources.append(source)

    # legacy: radios with a receiver entity are heard through it alone.
    covered = {
        entry.entry_id
        for entry in hass.config_entries.async_entries()
        if _async_receiver_of(hass, entry.entry_id) is not None
    }
    sources.extend(await receiver_legacy.async_list_sources(hass, exclude=covered))  # legacy:
    return sources


@callback
def async_get_source(hass: HomeAssistant, source_id: str) -> FrameSource | None:
    """The source a persisted id names, or None if its radio is gone."""
    if receiver_legacy.is_legacy_id(source_id):  # legacy:
        return receiver_legacy.async_get_source(hass, source_id)  # legacy:
    entity_entry = er.async_get(hass).async_get(source_id)
    if (
        entity_entry is None
        or entity_entry.domain != radio_frequency.DOMAIN
        or entity_entry.original_device_class != _RECEIVER_DEVICE_CLASS
    ):
        return None
    return ReceiverEntitySource(hass, entity_entry)


@callback
def async_source_for_entry(hass: HomeAssistant, config_entry_id: str) -> FrameSource | None:
    """The source a config entry offers, if its radio receives at all.

    The radio that transmits usually hears too, so the transmitter's own entry
    is the receiver to try first.
    """
    if (entity_entry := _async_receiver_of(hass, config_entry_id)) is not None:
        return ReceiverEntitySource(hass, entity_entry)
    return receiver_legacy.async_source_for_entry(hass, config_entry_id)  # legacy:


@callback
def async_upgrade_source_id(hass: HomeAssistant, source_id: str) -> str:  # legacy:
    """The receiver entity that now stands for a legacy id, if there is one.

    Any ``"<domain>:<config entry id>"`` moves onto that entry's receiver
    entity, found in the entity registry, whether or not this integration can
    still listen through the domain's own channel.

    Checked on every setup rather than once in a migration: a radio's receiver
    entity appears only after its own integration has loaded on a release that
    has one, which need not precede the first setup of this integration there.
    """
    if not receiver_legacy.is_legacy_id(source_id):
        return source_id
    entry = receiver_legacy.async_entry_of(hass, source_id)
    if entry is None:
        return source_id
    entity_entry = _async_receiver_of(hass, entry.entry_id)
    return entity_entry.id if entity_entry is not None else source_id
