"""Who has the fire: the handset's thermostats, ours, a person, or nobody."""

# pyright: reportUnknownMemberType=false

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from proflame import Remote, State, encode_timings
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.proflame.const import (
    CONF_FREQUENCY,
    CONF_KEY1,
    CONF_KEY2,
    CONF_RECEIVER,
    CONF_RECONCILE_INTERVAL,
    CONF_SERIAL1,
    CONF_SERIAL2,
    CONF_TEMPERATURE_SENSOR,
    CONF_TRANSMITTER,
    CONF_VERSION,
    DOMAIN,
)
from custom_components.proflame.device import HANDSET_SILENCE
from custom_components.proflame.protocol import FCC_FREQUENCY
from tests.rf import MockRadio, Radio

HANDSET = Remote(serial1=0x21, serial2=0xDD, version=0x02, key1=0x3A, key2=0x9C)
ROOM = "sensor.room"

OFF = State(flame=6)
MANUAL = State(power=True, flame=6)
ON_LIT = State(thermostat=True, flame=6)
ON_IDLE = State(thermostat=True, flame=0)
SMART_LIT = State(thermostat=True, power=True, flame=4)
SMART_IDLE = State(thermostat=True, power=True, flame=0)

#: How often a handset thermostat repeats itself.
REPEAT = timedelta(seconds=639)


@pytest.fixture
def sent() -> Iterator[AsyncMock]:
    """Everything handed to the transmitter."""
    with patch("custom_components.proflame.device.async_send_command") as send:
        yield send


class Fireplace:
    """A set-up entry, its handset, and its entities by key."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MockConfigEntry,
        radio: Radio,
        sent: AsyncMock,
        freezer: FrozenDateTimeFactory,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.radio = radio
        self._sent = sent
        self._freezer = freezer

    def entity(self, domain: str, key: str) -> str:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            domain, DOMAIN, f"{self.entry.entry_id}_{key}"
        )
        assert entity_id is not None
        return entity_id

    def shows(self, domain: str, key: str) -> str:
        state = self.hass.states.get(self.entity(domain, key))
        assert state is not None
        return state.state

    @property
    def fire(self) -> str:
        return self.shows("switch", "fireplace")

    @property
    def control(self) -> str:
        return self.shows("sensor", "control")

    @property
    def thermostat(self) -> str:
        return self.shows("climate", "thermostat")

    @property
    def sent(self) -> list[State]:
        return [call.args[2].state for call in self._sent.await_args_list]

    @property
    def reminder(self) -> ir.IssueEntry | None:
        return ir.async_get(self.hass).async_get_issue(
            DOMAIN, f"handset_in_control_{self.entry.entry_id}"
        )

    async def handset(self, state: State) -> None:
        """The handset transmits, five identical frames as it always does."""
        for _ in range(5):
            self.radio.emit(encode_timings(HANDSET, state))
        await self.hass.async_block_till_done()

    async def call(self, domain: str, service: str, key: str, **data: object) -> None:
        await self.hass.services.async_call(
            domain,
            service,
            {ATTR_ENTITY_ID: self.entity(domain, key), **data},
            blocking=True,
        )
        await self.hass.async_block_till_done()

    async def heat(self) -> None:
        """Ask the Home Assistant thermostat for heat."""
        await self.call("climate", "set_hvac_mode", "thermostat", hvac_mode="heat")

    async def wait(self, delta: timedelta) -> None:
        self._freezer.tick(delta)
        async_fire_time_changed(self.hass)
        await self.hass.async_block_till_done()


@pytest.fixture
async def fireplace(
    hass: HomeAssistant,
    mock_radio: MockRadio,
    sent: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> AsyncIterator[Fireplace]:
    """A fireplace in a cold room, re-sending its state every 15 minutes."""
    radio = mock_radio(transmitter=True)
    await radio.async_setup()
    ids = {
        e.original_device_class: e.id
        for e in er.async_entries_for_config_entry(er.async_get(hass), radio.entry.entry_id)
    }
    hass.states.async_set(ROOM, "15")
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        data={
            CONF_TRANSMITTER: ids["transmitter"],
            CONF_RECEIVER: ids["receiver"],
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: HANDSET.serial1,
            CONF_SERIAL2: HANDSET.serial2,
            CONF_VERSION: HANDSET.version,
            CONF_KEY1: HANDSET.key1,
            CONF_KEY2: HANDSET.key2,
        },
        options={CONF_TEMPERATURE_SENSOR: ROOM, CONF_RECONCILE_INTERVAL: 15},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield Fireplace(hass, entry, radio, sent, freezer)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("heard", "fire", "control"),
    [
        (OFF, "off", "off"),
        (MANUAL, "on", "manual"),
        (ON_LIT, "on", "handset_thermostat"),
        (ON_IDLE, "off", "handset_thermostat"),
        (SMART_LIT, "on", "handset_smart"),
        (SMART_IDLE, "off", "handset_smart"),
    ],
)
async def test_the_fire_and_who_has_it_follow_the_handset(
    fireplace: Fireplace, heard: State, fire: str, control: str
) -> None:
    await fireplace.handset(heard)

    assert (fireplace.fire, fireplace.control) == (fire, control)


@pytest.mark.parametrize(
    ("domain", "service", "key"),
    [("switch", "turn_off", "fireplace"), ("climate", "turn_off", "thermostat")],
)
async def test_off_under_a_handset_thermostat_is_refused_and_leaves_a_reminder(
    fireplace: Fireplace, domain: str, service: str, key: str
) -> None:
    await fireplace.handset(ON_LIT)
    with pytest.raises(ServiceValidationError):
        await fireplace.call(domain, service, key)

    assert fireplace.sent == []
    assert fireplace.fire == "on"
    assert fireplace.reminder is not None

    # The thermostat merely pausing settles nothing; switching it off does.
    await fireplace.handset(ON_IDLE)
    assert fireplace.reminder is not None
    await fireplace.handset(OFF)
    assert fireplace.reminder is None


async def test_auto_off_under_a_handset_thermostat_reminds_and_is_spent(
    fireplace: Fireplace,
) -> None:
    await fireplace.handset(SMART_LIT)
    await fireplace.call("select", "select_option", "auto_off", option="30_minutes")
    # The handset pausing in between does not cancel the timer.
    await fireplace.wait(REPEAT)
    await fireplace.handset(SMART_IDLE)
    assert fireplace.shows("select", "auto_off") == "30_minutes"
    await fireplace.wait(REPEAT)
    await fireplace.handset(SMART_LIT)
    await fireplace.wait(REPEAT)

    assert fireplace.sent == []
    assert fireplace.fire == "on"
    assert fireplace.reminder is not None
    assert fireplace.shows("select", "auto_off") == "none"


async def test_a_handset_gone_quiet_locks_nobody_out(fireplace: Fireplace) -> None:
    await fireplace.handset(SMART_LIT)
    with pytest.raises(ServiceValidationError):
        await fireplace.heat()
    assert fireplace.thermostat == "off"

    # One missed repeat is ordinary, and the handset still has the fire.
    await fireplace.wait(REPEAT * 2)
    with pytest.raises(ServiceValidationError):
        await fireplace.call("switch", "turn_off", "fireplace")

    await fireplace.wait(HANDSET_SILENCE - REPEAT * 2)
    await fireplace.call("switch", "turn_off", "fireplace")
    assert (fireplace.fire, fireplace.control) == ("off", "off")
    assert fireplace.reminder is None


async def test_taking_over_from_a_quiet_handset_leaves_its_mode(
    fireplace: Fireplace,
) -> None:
    """Even when the room is warm and there is no fire to change."""
    fireplace.hass.states.async_set(ROOM, "28")
    await fireplace.handset(SMART_IDLE)
    await fireplace.wait(HANDSET_SILENCE)
    await fireplace.heat()

    assert [(s.thermostat, s.power) for s in fireplace.sent] == [(False, False)]
    assert fireplace.control == "home_assistant"


@pytest.mark.parametrize("heard", [ON_LIT, ON_IDLE, SMART_LIT, SMART_IDLE])
async def test_a_handset_thermostat_takes_the_fire_from_ours(
    fireplace: Fireplace, heard: State
) -> None:
    await fireplace.heat()
    assert fireplace.control == "home_assistant"
    commands = len(fireplace.sent)

    await fireplace.handset(heard)
    await fireplace.wait(timedelta(minutes=6))

    assert fireplace.thermostat == "off"
    assert len(fireplace.sent) == commands


async def test_the_handset_repeating_itself_does_not_end_our_thermostat(
    fireplace: Fireplace,
) -> None:
    """Handset off, ours on, and two minutes later the handset says off again."""
    await fireplace.handset(ON_LIT)
    await fireplace.handset(OFF)
    await fireplace.heat()
    assert fireplace.fire == "on"

    await fireplace.wait(timedelta(seconds=60))
    await fireplace.handset(OFF)
    # The appliance obeyed, so the fire really is out until it is put right.
    assert fireplace.fire == "off"
    assert fireplace.control == "home_assistant"

    await fireplace.wait(timedelta(minutes=1))
    assert (fireplace.fire, fireplace.control) == ("on", "home_assistant")


async def test_switching_the_handset_off_ends_our_thermostat_even_between_fires(
    fireplace: Fireplace,
) -> None:
    fireplace.hass.states.async_set(ROOM, "28")
    await fireplace.heat()
    assert (fireplace.fire, fireplace.control) == ("off", "home_assistant")

    await fireplace.handset(OFF)

    assert (fireplace.thermostat, fireplace.control) == ("off", "off")


@pytest.mark.parametrize("heard", [ON_LIT, SMART_IDLE, MANUAL, OFF])
async def test_the_blower_leaves_the_fire_and_its_mode_alone(
    fireplace: Fireplace, heard: State
) -> None:
    await fireplace.handset(heard)
    await fireplace.call("fan", "set_percentage", "blower", percentage=50)

    assert fireplace.sent == [heard.evolve(fan=3)]


async def test_a_handset_thermostat_is_never_re_asserted(fireplace: Fireplace) -> None:
    await fireplace.handset(ON_IDLE)
    await fireplace.wait(timedelta(hours=2))

    assert fireplace.sent == []


async def test_re_sending_waits_out_the_handset(fireplace: Fireplace) -> None:
    """A repeat changes nothing, but the appliance has just been told."""
    await fireplace.handset(OFF)
    await fireplace.wait(timedelta(minutes=10))
    await fireplace.handset(OFF)
    await fireplace.wait(timedelta(minutes=10))
    assert fireplace.sent == []

    await fireplace.wait(timedelta(minutes=5))
    assert fireplace.sent == [OFF]


async def test_a_handset_frame_past_the_deadline_is_not_talked_over(
    fireplace: Fireplace,
) -> None:
    """With the fire lit nothing was scheduled, so the deadline is long past."""
    await fireplace.handset(MANUAL)
    await fireplace.wait(timedelta(hours=1))
    await fireplace.handset(OFF)

    assert fireplace.sent == []
