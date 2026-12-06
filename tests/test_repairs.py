"""Repairs: fixing an issue continues in the entry's reconfigure flow."""

# Home Assistant test idioms: flow results are TypedDicts asserted key by key,
# and the flow manager's generics leave async_configure partially unknown.
# pyright: reportTypedDictNotRequiredAccess=false, reportUnknownMemberType=false

from collections.abc import Callable, Coroutine
from typing import Any
from unittest.mock import patch

from aiohttp.test_utils import TestClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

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
from custom_components.proflame.protocol import FCC_FREQUENCY

#: The ``hass_client`` fixture: an authenticated client of Home Assistant's HTTP API.
type ClientFactory = Callable[[], Coroutine[Any, Any, TestClient[Any, Any]]]

def a_transmitter(hass: HomeAssistant) -> er.RegistryEntry:
    owner = MockConfigEntry(domain="hackrf_proxy", title="sdr")
    owner.add_to_hass(hass)
    transmitter = er.async_get(hass).async_get_or_create(  # pyright: ignore[reportUnknownMemberType] -- Home Assistant's Undefined sentinel is opaque to pyright
        "radio_frequency", "hackrf_proxy", "tx", config_entry=owner
    )
    hass.states.async_set(transmitter.entity_id, "idle")
    return transmitter


def fireplace(transmitter_id: str, **data: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Fireplace",
        minor_version=2,
        data={
            CONF_TRANSMITTER: transmitter_id,
            CONF_FREQUENCY: FCC_FREQUENCY,
            CONF_SERIAL1: 0x21,
            CONF_SERIAL2: 0xDD,
            CONF_VERSION: 0x02,
            CONF_KEY1: 0x3A,
            CONF_KEY2: 0x9C,
            **data,
        },
    )
    return entry


async def fix(client: TestClient[Any, Any], issue_id: str) -> dict[str, Any]:
    """Start the issue's fix flow and submit its confirmation, as the frontend does."""
    resp = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert resp.status == 200
    shown = await resp.json()
    assert shown["type"] == "form"
    assert shown["step_id"] == "confirm"
    assert shown["description_placeholders"] == {"title": "Fireplace"}

    resp = await client.post(f"/api/repairs/issues/fix/{shown['flow_id']}", json={})
    assert resp.status == 200
    return await resp.json()


async def reconfigure(hass: HomeAssistant, flow_id: str, **user_input: Any) -> None:
    flow = hass.config_entries.flow.async_get(flow_id)
    assert flow["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_FREQUENCY: str(FCC_FREQUENCY), **user_input}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"


async def test_fixing_a_missing_receiver_continues_in_reconfigure(
    hass: HomeAssistant, hass_client: ClientFactory
) -> None:
    transmitter = a_transmitter(hass)
    entry = fireplace(transmitter.id, **{CONF_RECEIVER: "0123456789abcdef0123456789abcdef"})
    entry.add_to_hass(hass)
    issue_id = f"receiver_missing_{entry.entry_id}"
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()

    with patch(
        "custom_components.proflame.config_flow.async_get_transmitters",
        return_value=[transmitter.entity_id],
    ):
        result = await fix(await hass_client(), issue_id)
        assert result["type"] == "abort"
        assert result["next_flow"][0] == "config_flow"
        # Handing over is not fixing: the issue stays until the entry is fixed.
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

        await reconfigure(hass, result["next_flow"][1], **{CONF_TRANSMITTER: transmitter.entity_id})

    assert entry.state is ConfigEntryState.LOADED
    assert CONF_RECEIVER not in entry.data
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_fixing_a_missing_transmitter_loads_the_entry(
    hass: HomeAssistant, hass_client: ClientFactory
) -> None:
    entry = fireplace("0123456789abcdef0123456789abcdef")
    entry.add_to_hass(hass)
    issue_id = f"transmitter_missing_{entry.entry_id}"
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()
    transmitter = a_transmitter(hass)

    with patch(
        "custom_components.proflame.config_flow.async_get_transmitters",
        return_value=[transmitter.entity_id],
    ):
        result = await fix(await hass_client(), issue_id)
        await reconfigure(hass, result["next_flow"][1], **{CONF_TRANSMITTER: transmitter.entity_id})

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_a_fix_with_no_transmitter_to_pick_says_so(
    hass: HomeAssistant, hass_client: ClientFactory
) -> None:
    entry = fireplace("0123456789abcdef0123456789abcdef")
    entry.add_to_hass(hass)
    issue_id = f"transmitter_missing_{entry.entry_id}"
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()

    result = await fix(await hass_client(), issue_id)

    assert result["type"] == "abort"
    assert result["reason"] == "no_transmitters"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
