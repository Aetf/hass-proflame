"""Where a fresh fireplace's belief starts: the frame the handset was learned from."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from proflame import Remote, State
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proflame.const import (
    CONF_FREQUENCY,
    CONF_KEY1,
    CONF_KEY2,
    CONF_LEARNED_STATE,
    CONF_SERIAL1,
    CONF_SERIAL2,
    CONF_TRANSMITTER,
    CONF_VERSION,
    DOMAIN,
)
from custom_components.proflame.device import (
    Origin,
    ProflameDevice,
    state_from_data,
    state_to_data,
)
from custom_components.proflame.protocol import FCC_FREQUENCY

HANDSET = Remote(serial1=0x21, serial2=0xDD, version=0x02, key1=0x3A, key2=0x9C)

#: The setup button press: somebody pressed power, and it carried everything
#: else the handset holds along with it.
LEARNED = State(power=True, flame=4, fan=2, light=3, pilot=True)


@pytest.fixture
def sent() -> Iterator[AsyncMock]:
    """Everything handed to the transmitter."""
    with patch("custom_components.proflame.device.async_send_command") as send:
        yield send


def states_sent(send: AsyncMock) -> list[State]:
    return [call.args[2].state for call in send.await_args_list]


def device(hass: HomeAssistant, entry_id: str = "entry") -> ProflameDevice:
    return ProflameDevice(hass, entry_id, "radio_frequency.sdr", HANDSET, FCC_FREQUENCY)


def test_state_data_round_trips() -> None:
    state = State(power=True, flame=6, fan=1, light=2, thermostat=True, aux=True, front=True)
    assert state_from_data(state_to_data(state)) == state


async def test_a_fresh_entry_believes_the_learned_frame_but_not_its_power(
    hass: HomeAssistant,
) -> None:
    fireplace = device(hass)
    await fireplace.async_load(LEARNED)

    assert fireplace.state == State(power=False, flame=4, fan=2, light=3, pilot=True)


async def test_a_frame_learned_from_a_handset_thermostat_also_starts_off(
    hass: HomeAssistant,
) -> None:
    fireplace = device(hass)
    await fireplace.async_load(LEARNED.evolve(thermostat=True))

    assert fireplace.state == State(power=False, flame=4, fan=2, light=3, pilot=True)


async def test_the_first_command_carries_what_the_handset_last_said(
    hass: HomeAssistant, sent: AsyncMock
) -> None:
    """The review's case: changing one field must not reset the others."""
    fireplace = device(hass)
    await fireplace.async_load(LEARNED)

    await fireplace.async_set(Origin.USER, light=5)
    await fireplace.async_set_fire(Origin.USER, lit=True)

    assert states_sent(sent) == [
        State(power=False, flame=4, fan=2, light=5, pilot=True),
        State(power=True, flame=4, fan=2, light=5, pilot=True),
    ]


async def test_what_was_stored_outranks_what_was_learned(hass: HomeAssistant) -> None:
    """The learned frame is only a first guess; anything since is newer."""
    first = device(hass)
    await first.async_load(LEARNED)
    with patch("custom_components.proflame.device.async_send_command"):
        await first.async_set_fire(Origin.USER, flame=1)
        await first.async_set(Origin.USER, fan=0)

    restarted = device(hass)
    await restarted.async_load(LEARNED)

    assert restarted.state == State(power=False, flame=1, fan=0, light=3, pilot=True)


async def test_an_unusable_store_falls_back_to_the_learned_frame(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage["entry_state"] = {"version": 1, "data": {"power": 1, "flame": 99}}
    fireplace = device(hass)
    await fireplace.async_load(LEARNED)

    assert fireplace.state == LEARNED.evolve(power=False)


async def test_without_a_learned_frame_nothing_changes(hass: HomeAssistant) -> None:
    """Entries set up before the frame was recorded start where they always did."""
    fireplace = device(hass)
    await fireplace.async_load()

    assert fireplace.state == State()


def fireplace_entry(hass: HomeAssistant, **data: Any) -> MockConfigEntry:
    transmitter_entry = MockConfigEntry(domain="hackrf_proxy", data={})
    transmitter_entry.add_to_hass(hass)
    transmitter = er.async_get(hass).async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency", "hackrf_proxy", "test-radio", config_entry=transmitter_entry
    )
    hass.states.async_set(transmitter.entity_id, "idle")
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        unique_id="21dd",
        data={
            CONF_TRANSMITTER: transmitter.id,
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: HANDSET.serial1,
            CONF_SERIAL2: HANDSET.serial2,
            CONF_VERSION: HANDSET.version,
            CONF_KEY1: HANDSET.key1,
            CONF_KEY2: HANDSET.key2,
            **data,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_setting_up_a_learned_entry_transmits_nothing_and_shows_the_fire_off(
    hass: HomeAssistant, sent: AsyncMock
) -> None:
    entry = fireplace_entry(hass, **{CONF_LEARNED_STATE: state_to_data(LEARNED)})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    fireplace: ProflameDevice = entry.runtime_data
    assert fireplace.state == LEARNED.evolve(power=False)
    assert states_sent(sent) == []
    switch = er.async_get(hass).async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, f"{entry.entry_id}_fireplace"
    )
    assert switch is not None
    state = hass.states.get(switch)
    assert state is not None
    assert state.state == "off"

    # Switching it on lights it at the levels the handset left, not at zero.
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: switch}, blocking=True
    )
    assert states_sent(sent) == [LEARNED]


async def test_an_unusable_learned_state_is_ignored(
    hass: HomeAssistant, sent: AsyncMock
) -> None:
    entry = fireplace_entry(hass, **{CONF_LEARNED_STATE: {"power": 0, "flame": 42}})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    fireplace: ProflameDevice = entry.runtime_data
    assert fireplace.state == State()
    assert states_sent(sent) == []
