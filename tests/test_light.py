"""The accent light's six levels as seen through Home Assistant's brightness."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_BRIGHTNESS_PCT
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from proflame import Remote
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proflame.const import (
    CONF_FREQUENCY,
    CONF_KEY1,
    CONF_KEY2,
    CONF_SERIAL1,
    CONF_SERIAL2,
    CONF_TRANSMITTER,
    CONF_VERSION,
    DOMAIN,
)
from custom_components.proflame.device import Origin, ProflameDevice
from custom_components.proflame.protocol import FCC_FREQUENCY, MAX_LEVEL

HANDSET = Remote(serial1=0x21, serial2=0xDD, version=0x02, key1=0x3A, key2=0x9C)
LEVELS = range(1, MAX_LEVEL + 1)


@pytest.fixture
def sent() -> Iterator[AsyncMock]:
    """Everything handed to the transmitter."""
    with patch("custom_components.proflame.device.async_send_command") as send:
        yield send


@pytest.fixture
async def light(hass: HomeAssistant, sent: AsyncMock) -> tuple[ProflameDevice, str]:
    """A set-up fireplace with a working transmitter, and its light's entity id."""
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
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN, DOMAIN, f"{entry.entry_id}_accent_light"
    )
    assert entity_id is not None
    return entry.runtime_data, entity_id


async def turn_on(hass: HomeAssistant, sent: AsyncMock, entity_id: str, **data: int) -> int:
    """Turn the light on through the service; the level that went on the air."""
    await hass.services.async_call(
        LIGHT_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )
    assert sent.await_args is not None
    return sent.await_args.args[2].state.light


@pytest.mark.parametrize("level", LEVELS)
async def test_a_level_reported_as_a_brightness_is_set_back_to_that_level(
    hass: HomeAssistant, sent: AsyncMock, light: tuple[ProflameDevice, str], level: int
) -> None:
    # A scene or automation restoring the brightness it saw has to get back
    # the level that brightness stood for.
    device, entity_id = light
    await device.async_set(Origin.USER, light=level)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None
    brightness = state.attributes[ATTR_BRIGHTNESS]
    assert await turn_on(hass, sent, entity_id, **{ATTR_BRIGHTNESS: brightness}) == level


@pytest.mark.parametrize("level", LEVELS)
async def test_a_percentage_of_k_sixths_is_level_k(
    hass: HomeAssistant, sent: AsyncMock, light: tuple[ProflameDevice, str], level: int
) -> None:
    _, entity_id = light
    percentage = round(100 * level / MAX_LEVEL)
    assert await turn_on(hass, sent, entity_id, **{ATTR_BRIGHTNESS_PCT: percentage}) == level
