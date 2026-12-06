"""What the reconciler is allowed to say on its own: only that the fire is off."""

from collections.abc import Callable, Iterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from proflame import INTER_FRAME_GAP_US, Remote, State, encode_timings
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.proflame.const import (
    DEFAULT_RECONCILE_CONTINUOUS_PILOT,
    DEFAULT_RECONCILE_INTERVAL,
)
from custom_components.proflame.device import Change, Origin, ProflameDevice
from custom_components.proflame.protocol import DEFAULT_REPEATS, FCC_FREQUENCY
from custom_components.proflame.receiver import async_source_for_entry
from custom_components.proflame.receiver_legacy import SIGNAL_RX_FRAME
from custom_components.proflame.reconciler import ProflameReconciler

TRANSMITTER = "radio_frequency.sdr"
HANDSET = Remote(serial1=0x21, serial2=0xDD, version=0x02, key1=0x3A, key2=0x9C)
INTERVAL = timedelta(minutes=15)


@pytest.fixture
def sent() -> Iterator[AsyncMock]:
    """Everything handed to the transmitter."""
    with patch("custom_components.proflame.device.async_send_command") as send:
        yield send


def states_sent(send: AsyncMock) -> list[State]:
    return [call.args[2].state for call in send.await_args_list]


@pytest.fixture
def start(
    hass: HomeAssistant,
) -> Iterator[Callable[..., ProflameDevice]]:
    """Start a reconciler over a device believed to be in `state`."""
    stops: list[Callable[[], None]] = []

    def _start(
        state: State,
        interval: timedelta = INTERVAL,
        continuous_pilot: bool = DEFAULT_RECONCILE_CONTINUOUS_PILOT,
    ) -> ProflameDevice:
        hass.states.async_set(TRANSMITTER, "idle")
        device = ProflameDevice(hass, "entry", TRANSMITTER, HANDSET, FCC_FREQUENCY)
        device.state = state
        reconciler = ProflameReconciler(
            hass, device, interval, continuous_pilot=continuous_pilot
        )
        stops.append(reconciler.async_start())
        return device

    yield _start
    for stop in stops:
        stop()


async def wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_starting_up_transmits_nothing(
    hass: HomeAssistant, sent: AsyncMock, start: Callable[..., ProflameDevice]
) -> None:
    start(State(power=False))
    await hass.async_block_till_done()

    assert states_sent(sent) == []


async def test_by_default_nothing_is_ever_re_sent(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    sent: AsyncMock,
    start: Callable[..., ProflameDevice],
) -> None:
    start(State(power=False), interval=timedelta(minutes=DEFAULT_RECONCILE_INTERVAL))
    await wait(hass, freezer, timedelta(days=1))

    assert states_sent(sent) == []


async def test_an_extinguished_fire_is_told_so_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    sent: AsyncMock,
    start: Callable[..., ProflameDevice],
) -> None:
    believed = State(power=False, light=2)
    start(believed)
    await wait(hass, freezer, INTERVAL)

    assert states_sent(sent) == [believed]


async def test_a_lit_fire_is_never_re_asserted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    sent: AsyncMock,
    start: Callable[..., ProflameDevice],
) -> None:
    device = start(State(power=True, flame=3))
    await wait(hass, freezer, INTERVAL * 4)
    assert states_sent(sent) == []

    # Putting it out is a change of belief, and from then on it is fair game.
    await device.async_set(Origin.USER, power=False)
    await wait(hass, freezer, INTERVAL)

    assert [state.power for state in states_sent(sent)] == [False, False]


async def test_a_handset_lighting_the_fire_stops_a_pending_re_assertion(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    sent: AsyncMock,
    start: Callable[..., ProflameDevice],
) -> None:
    device = start(State(power=False))
    radio = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    radio.add_to_hass(hass)
    source = async_source_for_entry(hass, radio.entry_id)
    assert source is not None
    stop_listening = device.async_start_listening(source)

    await wait(hass, freezer, INTERVAL / 2)
    timings = encode_timings(HANDSET, State(power=True, flame=3))
    async_dispatcher_send(hass, SIGNAL_RX_FRAME.format(radio.entry_id), {"timings": timings})
    await hass.async_block_till_done()
    assert device.state.power
    await wait(hass, freezer, INTERVAL)
    stop_listening()

    assert states_sent(sent) == []


async def test_a_whole_transmission_in_one_burst_is_followed_once(
    hass: HomeAssistant,
    start: Callable[..., ProflameDevice],
) -> None:
    """A receiver whose idle outlasts the gap delivers every repeat at once."""
    device = start(State(power=False))
    changes: list[Change] = []
    device.async_add_listener(changes.append)
    radio = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    radio.add_to_hass(hass)
    source = async_source_for_entry(hass, radio.entry_id)
    assert source is not None
    stop_listening = device.async_start_listening(source)

    lit = State(power=True, flame=3)
    burst = (encode_timings(HANDSET, lit) + [-INTER_FRAME_GAP_US]) * DEFAULT_REPEATS
    async_dispatcher_send(hass, SIGNAL_RX_FRAME.format(radio.entry_id), {"timings": burst})
    await hass.async_block_till_done()
    stop_listening()

    assert device.state == lit
    assert [(c.origin, c.current) for c in changes] == [(Origin.HANDSET, lit)]


@pytest.mark.parametrize(
    ("continuous_pilot", "expected"),
    [(False, []), (True, [State(power=False, pilot=True)])],
)
async def test_a_continuous_pilot_is_re_asserted_only_if_opted_into(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    sent: AsyncMock,
    start: Callable[..., ProflameDevice],
    continuous_pilot: bool,
    expected: list[State],
) -> None:
    start(State(power=False, pilot=True), continuous_pilot=continuous_pilot)
    await wait(hass, freezer, INTERVAL)

    assert states_sent(sent) == expected
