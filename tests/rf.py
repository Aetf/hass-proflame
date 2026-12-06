"""A radio integration that offers a receiver entity, and a recorder for bursts."""

# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

import itertools
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack

import pytest
from homeassistant.components.radio_frequency import RadioFrequencyReceivedSignal
from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    mock_config_flow,
    mock_integration,
    mock_platform,
)
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
)

from custom_components.proflame.receiver import FrameHandler

#: Each radio is its own integration, so that several can coexist.
_DOMAINS = (f"radio_test_{n}" for n in itertools.count())

#: Covers both Proflame bands.
BOTH_BANDS = [(300_000_000, 450_000_000)]


def record(heard: list[list[int]]) -> FrameHandler:
    """A handler that keeps every burst and recognises all of them."""

    def handler(timings: list[int]) -> bool:
        heard.append(timings)
        return True

    return handler


class _RadioFlow(ConfigFlow):
    """Entries of a mock radio are added directly; the flow only has to exist."""

    VERSION = 1


class Radio:
    """A config entry whose ``radio_frequency`` platform offers a receiver.

    Every setup builds a fresh entity, as a real integration does on reload.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        stack: ExitStack,
        frequency_ranges: Sequence[tuple[int, int]],
        transmitter: bool,
    ) -> None:
        domain = next(_DOMAINS)
        stack.enter_context(mock_config_flow(domain, _RadioFlow))
        self.hass = hass
        self.entry = MockConfigEntry(domain=domain, title="radio")
        self.receivers: list[MockRadioFrequencyReceiverEntity] = []

        async def setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
            await hass.config_entries.async_forward_entry_setups(
                entry, [Platform.RADIO_FREQUENCY]
            )

        async def unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
            assert await hass.config_entries.async_unload_platforms(
                entry, [Platform.RADIO_FREQUENCY]
            )

        async def setup_platform(
            hass: HomeAssistant,
            entry: ConfigEntry,
            async_add_entities: AddEntitiesCallback,
        ) -> None:
            receiver = MockRadioFrequencyReceiverEntity(
                "rx", list(frequency_ranges), name="Receiver"
            )
            self.receivers.append(receiver)
            entities: list[Entity] = [receiver]
            if transmitter:
                entities.append(MockRadioFrequencyEntity("tx", list(frequency_ranges)))
            async_add_entities(entities)

        mock_integration(
            hass,
            MockModule(domain, async_setup_entry=setup_entry, async_unload_entry=unload_entry),
        )
        mock_platform(hass, f"{domain}.config_flow")
        mock_platform(
            hass,
            f"{domain}.{Platform.RADIO_FREQUENCY}",
            MockPlatform(async_setup_entry=setup_platform),
        )
        self.entry.add_to_hass(hass)

    async def async_setup(self) -> None:
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()

    async def async_unload(self) -> None:
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()

    async def async_reload(self) -> None:
        assert await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.hass.async_block_till_done()

    def emit(self, timings: list[int]) -> None:
        """The newest receiver entity hears a burst, as its platform reports it."""
        self.receivers[-1]._handle_received_signal(  # pyright: ignore[reportPrivateUsage] -- the platform-facing entry point
            RadioFrequencyReceivedSignal(timings=timings)
        )


type MockRadio = Callable[..., Radio]


@pytest.fixture
def mock_radio(hass: HomeAssistant) -> Iterator[MockRadio]:
    """Make radio integrations, each with its config entry added and not yet set up.

    Takes ``frequency_ranges`` (default: both Proflame bands) and
    ``transmitter`` (default: receiver only).
    """
    with ExitStack() as stack:

        def make(
            frequency_ranges: Sequence[tuple[int, int]] = BOTH_BANDS,
            transmitter: bool = False,
        ) -> Radio:
            return Radio(hass, stack, frequency_ranges, transmitter)

        yield make
