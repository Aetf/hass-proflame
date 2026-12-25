"""The SIT Proflame fireplace integration.

The consumer half of the split: it knows the appliance and owns no radio. Any
`radio_frequency` transmitter that reaches the band will do — ours, a Broadlink,
or an ESPHome node with a CC1101 beside the fireplace.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_FREQUENCY,
    CONF_KEY1,
    CONF_KEY2,
    CONF_LEARNED_STATE,
    CONF_RECEIVER,
    CONF_RECONCILE_CONTINUOUS_PILOT,
    CONF_RECONCILE_INTERVAL,
    CONF_SERIAL1,
    CONF_SERIAL2,
    CONF_TRANSMITTER,
    CONF_VERSION,
    DATA_ENTRY_ID,
    DEFAULT_RECONCILE_CONTINUOUS_PILOT,
    DEFAULT_RECONCILE_INTERVAL,
    DOMAIN,
)
from .device import Change, ProflameDevice, state_from_data
from .protocol import FCC_FREQUENCY, Remote, State
from .receiver import async_get_source, async_source_for_entry, async_upgrade_source_id
from .reconciler import ProflameReconciler

_LOGGER = logging.getLogger(__name__)

type ProflameConfigEntry = ConfigEntry[ProflameDevice]

ISSUE_TRANSMITTER_MISSING = "transmitter_missing"
ISSUE_RECEIVER_MISSING = "receiver_missing"
#: The fire was to be put out, but the handset's thermostat has it.
ISSUE_HANDSET_IN_CONTROL = "handset_in_control"

PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.FAN,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: ProflameConfigEntry) -> bool:
    """Set up a fireplace from a config entry."""
    # Issues survive restarts; each setup decides afresh which still apply.
    _async_clear_issues(hass, entry)
    registry = er.async_get(hass)
    entity_entry = registry.async_get(entry.data[CONF_TRANSMITTER])
    if entity_entry is None:
        # Stored as a registry id so that renaming the transmitter does not
        # break the link. A deleted one does not come back under the same id,
        # so retrying is pointless: the entry waits for a reconfigure.
        _async_create_issue(hass, entry, ISSUE_TRANSMITTER_MISSING, ir.IssueSeverity.ERROR)
        raise ConfigEntryError("the configured transmitter no longer exists")

    _async_remove_stale_entities(hass, entry)

    device = ProflameDevice(
        hass,
        entry.entry_id,
        entity_entry.entity_id,
        Remote(
            serial1=entry.data[CONF_SERIAL1],
            serial2=entry.data[CONF_SERIAL2],
            version=entry.data[CONF_VERSION],
            key1=entry.data[CONF_KEY1],
            key2=entry.data[CONF_KEY2],
        ),
        entry.data.get(CONF_FREQUENCY, FCC_FREQUENCY),
    )
    await device.async_load(_learned_state(entry))

    # Follow the handset when it is used. A missing receiver is not worth
    # refusing to set up over: commands still go out, the fireplace is
    # merely deaf to the handset, and the log says so.
    if (receiver := entry.data.get(CONF_RECEIVER)) is not None:
        # legacy: once the radio offers a receiver entity, listen through it.
        if (upgraded := async_upgrade_source_id(hass, receiver)) != receiver:
            entity_entry = er.async_get(hass).async_get(upgraded)
            _LOGGER.info(
                "the radio behind %s now has a receiver entity, %s; listening through it",
                receiver,
                entity_entry.entity_id if entity_entry is not None else upgraded,
            )
            hass.config_entries.async_update_entry(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
                entry, data={**entry.data, CONF_RECEIVER: upgraded}
            )
            receiver = upgraded
        source = async_get_source(hass, receiver)
        if source is None:
            _LOGGER.warning(
                "the configured receiver %s no longer exists; the handset is not followed",
                receiver,
            )
            _async_create_issue(hass, entry, ISSUE_RECEIVER_MISSING, ir.IssueSeverity.WARNING)
        else:
            entry.async_on_unload(device.async_start_listening(source))

    @callback
    def sync_off_refused(_change: Change) -> None:
        if device.off_refused:
            _async_create_issue(
                hass,
                entry,
                ISSUE_HANDSET_IN_CONTROL,
                ir.IssueSeverity.WARNING,
                is_fixable=False,
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, _issue_id(entry, ISSUE_HANDSET_IN_CONTROL))

    # Before the platforms: an auto-off that expired while Home Assistant was
    # down acts as soon as its entity is added, and may be refused.
    entry.async_on_unload(device.async_add_listener(sync_off_refused))

    entry.runtime_data = device
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Started after the platforms, so that the first re-assertion has entities
    # to update rather than landing on a device nothing is listening to.
    reconciler = ProflameReconciler(
        hass,
        device,
        timedelta(
            minutes=entry.options.get(
                CONF_RECONCILE_INTERVAL, DEFAULT_RECONCILE_INTERVAL
            )
        ),
        continuous_pilot=entry.options.get(
            CONF_RECONCILE_CONTINUOUS_PILOT, DEFAULT_RECONCILE_CONTINUOUS_PILOT
        ),
    )
    entry.async_on_unload(reconciler.async_start())
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ProflameConfigEntry) -> bool:
    """Bring an entry up to the flow's current shape.

    1.1 entries have no receiver of their own: they listened through whatever
    owned the transmitter. Recording that radio explicitly keeps them hearing
    the handset the way they did.
    """
    if entry.version != 1:
        return False
    if entry.minor_version < 2:
        data = dict(entry.data)
        entity_entry = er.async_get(hass).async_get(data[CONF_TRANSMITTER])
        if entity_entry is not None and entity_entry.config_entry_id is not None:
            source = async_source_for_entry(hass, entity_entry.config_entry_id)
            if source is not None:
                data[CONF_RECEIVER] = source.id
        hass.config_entries.async_update_entry(entry, data=data, minor_version=2)  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ProflameConfigEntry) -> None:
    """Drop the entry's repair issues along with it."""
    _async_clear_issues(hass, entry)


async def _async_reload(hass: HomeAssistant, entry: ProflameConfigEntry) -> None:
    """Reload after options change: the thermostat exists only when a
    temperature source does, so adding one has to create it."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ProflameConfigEntry) -> bool:
    """Unload a config entry, and the issues it raised."""
    _async_clear_issues(hass, entry)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def _async_remove_stale_entities(hass: HomeAssistant, entry: ProflameConfigEntry) -> None:
    """Drop entities this integration no longer creates.

    The pilot was a switch before it became a select, and who has the fire was
    a yes-or-no before it could name the handset. Without this the old entities
    linger in the registry as permanently unavailable leftovers, which look
    like a fault rather than a rename.
    """
    registry = er.async_get(hass)
    for domain, key in (
        (Platform.SWITCH, "continuous_pilot"),
        (Platform.BINARY_SENSOR, "managed"),
    ):
        unique_id = f"{entry.entry_id}_{key}"
        if (entity_id := registry.async_get_entity_id(domain, DOMAIN, unique_id)) is not None:
            registry.async_remove(entity_id)


def _learned_state(entry: ProflameConfigEntry) -> State | None:
    """The state heard when the handset was learned, if the entry recorded it."""
    if (data := entry.data.get(CONF_LEARNED_STATE)) is None:
        return None
    try:
        return state_from_data(data)
    except (KeyError, ValueError, TypeError) as err:
        _LOGGER.warning("ignoring unusable learned state: %s", err)
        return None


def _issue_id(entry: ProflameConfigEntry, kind: str) -> str:
    return f"{kind}_{entry.entry_id}"


@callback
def _async_create_issue(
    hass: HomeAssistant,
    entry: ProflameConfigEntry,
    kind: str,
    severity: ir.IssueSeverity,
    *,
    is_fixable: bool = True,
) -> None:
    """Raise a repair issue of ``kind`` (also its translation key) for the entry.

    The fixable kinds are fixed by reconfiguring the entry, which their repair
    flow opens.
    """
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry, kind),
        is_fixable=is_fixable,
        data={DATA_ENTRY_ID: entry.entry_id},
        severity=severity,
        translation_key=kind,
        translation_placeholders={"title": entry.title},
    )


@callback
def _async_clear_issues(hass: HomeAssistant, entry: ProflameConfigEntry) -> None:
    for kind in (ISSUE_TRANSMITTER_MISSING, ISSUE_RECEIVER_MISSING, ISSUE_HANDSET_IN_CONTROL):
        ir.async_delete_issue(hass, DOMAIN, _issue_id(entry, kind))
