"""Repair flows: every issue this integration raises is fixed by reconfiguring.

A repair explains what is missing and then hands over to the entry's
reconfigure flow, where the radios are picked again. It aborts rather than
finishes, so the issue stays raised until the reconfigured entry sets up
without it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import FlowType, RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .const import DATA_ENTRY_ID, DOMAIN


class ReconfigureRepairFlow(RepairsFlow):
    """Confirm, then continue in the entry's reconfigure flow."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_known_entry(self._entry_id)
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", description_placeholders={"title": entry.title}
            )

        result = await self.hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
        )
        if result.get("type") is not FlowResultType.FORM:
            # The reconfigure flow ended before showing anything, so there is
            # nothing to hand over to; its reason is the answer.
            return self.async_abort(reason=result.get("reason", "unknown"))
        return self.async_abort(
            reason="reconfigure_started", next_flow=(FlowType.CONFIG_FLOW, result["flow_id"])
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the flow that fixes ``issue_id``."""
    assert data is not None, f"{issue_id} was raised without its entry"
    return ReconfigureRepairFlow(str(data[DATA_ENTRY_ID]))
