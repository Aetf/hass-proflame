"""Receivers: ``radio_frequency`` receiver entities, and where legacy sources fit."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from awesomeversion import AwesomeVersion
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from proflame import Remote, State, encode_timings
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proflame import receiver
from custom_components.proflame.const import (
    CONF_FREQUENCY,
    CONF_KEY1,
    CONF_KEY2,
    CONF_RECEIVER,
    CONF_SERIAL1,
    CONF_SERIAL2,
    CONF_TRANSMITTER,
    CONF_VERSION,
    DOMAIN,
)
from custom_components.proflame.protocol import CE_FREQUENCY, FCC_FREQUENCY
from custom_components.proflame.receiver import (
    ReceiverEntitySource,
    async_get_source,
    async_list_sources,
    async_source_for_entry,
    async_upgrade_source_id,
)
from custom_components.proflame.receiver_legacy import HackrfProxySource
from tests.rf import MockRadio, record

HANDSET = Remote(serial1=0x21, serial2=0xDD, version=0x02, key1=0x3A, key2=0x9C)


def entity_source(hass: HomeAssistant, config_entry_id: str) -> ReceiverEntitySource:
    source = async_source_for_entry(hass, config_entry_id)
    assert isinstance(source, ReceiverEntitySource)
    return source


async def test_bursts_reach_the_handler(hass: HomeAssistant, mock_radio: MockRadio) -> None:
    radio = mock_radio()
    await radio.async_setup()
    heard: list[list[int]] = []
    unsubscribe = entity_source(hass, radio.entry.entry_id).async_subscribe(record(heard))

    radio.emit([1350, -450, 450, -6000])
    assert heard == [[1350, -450, 450, -6000]]

    unsubscribe()
    radio.emit([1, -2])
    assert heard == [[1350, -450, 450, -6000]]


async def test_the_subscription_follows_the_entity_across_reloads(
    hass: HomeAssistant, mock_radio: MockRadio
) -> None:
    """Nothing orders this integration after the radio's, and a reload replaces the entity."""
    radio = mock_radio()
    await radio.async_setup()
    source = entity_source(hass, radio.entry.entry_id)
    await radio.async_unload()

    # Subscribed while the radio is down, as on a restart where this
    # integration happens to set up first.
    heard: list[list[int]] = []
    unsubscribe = source.async_subscribe(record(heard))
    await radio.async_setup()
    radio.emit([1])
    replaced = radio.receivers[-1]
    await radio.async_reload()
    assert radio.receivers[-1] is not replaced
    radio.emit([2])
    unsubscribe()

    assert heard == [[1], [2]]


async def test_the_picker_lists_receivers_that_tune_to_the_band(
    hass: HomeAssistant, mock_radio: MockRadio
) -> None:
    both = mock_radio()
    await both.async_setup()
    ce_only = mock_radio(frequency_ranges=[(433_000_000, 435_000_000)])
    await ce_only.async_setup()

    fcc = await async_list_sources(hass, (FCC_FREQUENCY,))
    assert [s.id for s in fcc] == [entity_source(hass, both.entry.entry_id).id]
    assert fcc[0].name == "Receiver"
    assert {s.id for s in await async_list_sources(hass, (FCC_FREQUENCY, CE_FREQUENCY))} == {
        entity_source(hass, both.entry.entry_id).id,
        entity_source(hass, ce_only.entry.entry_id).id,
    }

    await both.async_unload()
    assert await async_list_sources(hass, (FCC_FREQUENCY,)) == [], "an unloaded radio hears nothing"


async def test_a_radio_with_a_receiver_entity_is_heard_through_it_alone(
    hass: HomeAssistant,
) -> None:
    """A legacy channel stands in only for radios that offer no receiver entity."""
    sdr = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    sdr.add_to_hass(hass)
    legacy_id = f"hackrf_proxy:{sdr.entry_id}"
    assert [s.id for s in await async_list_sources(hass, (FCC_FREQUENCY,))] == [legacy_id]
    assert async_upgrade_source_id(hass, legacy_id) == legacy_id

    rx = er.async_get(hass).async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency",
        "hackrf_proxy",
        "rx",
        config_entry=sdr,
        original_device_class="receiver",
    )
    assert await async_list_sources(hass, (FCC_FREQUENCY,)) == []
    assert async_upgrade_source_id(hass, legacy_id) == rx.id
    assert async_upgrade_source_id(hass, rx.id) == rx.id
    own = async_source_for_entry(hass, sdr.entry_id)
    assert isinstance(own, ReceiverEntitySource) and own.id == rx.id


async def test_persisted_ids_name_receivers_only(
    hass: HomeAssistant, mock_radio: MockRadio
) -> None:
    radio = mock_radio(transmitter=True)
    await radio.async_setup()
    registry = er.async_get(hass)
    rx = entity_source(hass, radio.entry.entry_id).id

    found = async_get_source(hass, rx)
    assert isinstance(found, ReceiverEntitySource) and found.id == rx
    transmitter = next(
        e
        for e in er.async_entries_for_config_entry(registry, radio.entry.entry_id)
        if e.original_device_class == "transmitter"
    )
    assert async_get_source(hass, transmitter.id) is None
    assert async_get_source(hass, "0123456789abcdef0123456789abcdef") is None

    sdr = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    sdr.add_to_hass(hass)
    assert isinstance(async_get_source(hass, f"hackrf_proxy:{sdr.entry_id}"), HackrfProxySource)


async def test_without_receiver_entities_legacy_sources_are_all_there_is(
    hass: HomeAssistant, mock_radio: MockRadio
) -> None:
    radio = mock_radio()
    await radio.async_setup()
    sdr = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    sdr.add_to_hass(hass)

    with patch.object(receiver, "_HAS_RECEIVER_ENTITIES", False):
        listed = await async_list_sources(hass, (FCC_FREQUENCY,))
    assert [s.id for s in listed] == [f"hackrf_proxy:{sdr.entry_id}"]


async def test_a_fireplace_follows_its_handset_through_a_receiver_entity(
    hass: HomeAssistant, mock_radio: MockRadio
) -> None:
    """End to end, and a legacy receiver id is carried over to the entity on setup."""
    radio = mock_radio(transmitter=True)
    await radio.async_setup()
    registry = er.async_get(hass)
    transmitter = next(
        e
        for e in er.async_entries_for_config_entry(registry, radio.entry.entry_id)
        if e.original_device_class == "transmitter"
    )
    rx = entity_source(hass, radio.entry.entry_id).id
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        unique_id="21dd",
        data={
            CONF_TRANSMITTER: transmitter.id,
            CONF_RECEIVER: rx,
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: HANDSET.serial1,
            CONF_SERIAL2: HANDSET.serial2,
            CONF_VERSION: HANDSET.version,
            CONF_KEY1: HANDSET.key1,
            CONF_KEY2: HANDSET.key2,
        },
    )
    entry.add_to_hass(hass)
    with patch("custom_components.proflame.device.async_send_command", AsyncMock()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        lit = State(power=True, flame=3)
        radio.emit(encode_timings(HANDSET, lit))
        await hass.async_block_till_done()
        assert entry.runtime_data.state == lit

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    "domain",
    [
        "hackrf_proxy",
        # Stored by earlier releases; this integration no longer listens
        # through esphome's own channel, but the id still names the radio.
        "esphome",
    ],
)
async def test_setup_moves_a_legacy_receiver_onto_its_entity(
    hass: HomeAssistant, domain: str
) -> None:
    sdr = MockConfigEntry(domain=domain, title="sdr")
    sdr.add_to_hass(hass)
    registry = er.async_get(hass)
    transmitter = registry.async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency", domain, "tx", config_entry=sdr
    )
    hass.states.async_set(transmitter.entity_id, "idle")
    rx = registry.async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency", domain, "rx", config_entry=sdr, original_device_class="receiver"
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        unique_id="21dd",
        data={
            CONF_TRANSMITTER: transmitter.id,
            CONF_RECEIVER: f"{domain}:{sdr.entry_id}",
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: HANDSET.serial1,
            CONF_SERIAL2: HANDSET.serial2,
            CONF_VERSION: HANDSET.version,
            CONF_KEY1: HANDSET.key1,
            CONF_KEY2: HANDSET.key2,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.data[CONF_RECEIVER] == rx.id
    assert await hass.config_entries.async_unload(entry.entry_id)


def fireplace_entry(transmitter: str, receiver: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        unique_id="21dd",
        data={
            CONF_TRANSMITTER: transmitter,
            CONF_RECEIVER: receiver,
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: HANDSET.serial1,
            CONF_SERIAL2: HANDSET.serial2,
            CONF_VERSION: HANDSET.version,
            CONF_KEY1: HANDSET.key1,
            CONF_KEY2: HANDSET.key2,
        },
    )


async def test_a_missing_receiver_is_a_repair_issue_while_loaded(hass: HomeAssistant) -> None:
    """Setup still succeeds, since commands still go out."""
    sdr = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    sdr.add_to_hass(hass)
    transmitter = er.async_get(hass).async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency", "hackrf_proxy", "tx", config_entry=sdr
    )
    hass.states.async_set(transmitter.entity_id, "idle")
    entry = fireplace_entry(transmitter.id, "0123456789abcdef0123456789abcdef")
    entry.add_to_hass(hass)
    issue_id = f"receiver_missing_{entry.entry_id}"

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_a_missing_transmitter_fails_setup_with_a_repair_issue(
    hass: HomeAssistant,
) -> None:
    entry = fireplace_entry("0123456789abcdef0123456789abcdef", "unused")
    entry.add_to_hass(hass)
    issue_id = f"transmitter_missing_{entry.entry_id}"

    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_remove(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


def test_compatibility_layers_go_once_the_minimum_reaches_2026_12() -> None:
    """Tripwire: at a 2026.12 minimum every radio Home Assistant supports has a
    receiver entity, and climate's ``native_`` names exist. Then delete
    ``receiver_legacy`` with every ``legacy:`` line, and move ``climate`` onto
    the ``native_`` names.
    """
    hacs = json.loads((Path(__file__).parents[1] / "hacs.json").read_text())
    if AwesomeVersion(hacs["homeassistant"]) >= AwesomeVersion("2026.12.0"):
        pytest.fail("the minimum Home Assistant is 2026.12: retire the compatibility layers")
