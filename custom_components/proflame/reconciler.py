"""Periodically say the believed state again, so the appliance matches it.

Every other part of this integration transmits when something *changes*. That
is not enough on its own, because the appliance can drift away from the belief
without anything changing here: a frame the air carried but the appliance did
not act on, a handset press while the receiver was down, a mains interruption.
None of it can be detected — the appliance answers no questions — so the only
available repair is to say the whole state again and let the next frame carry
it.

It only ever says that the fireplace is **off**. A re-assertion is a transmission
nobody asked for, made by a timer, possibly with nobody in the room; saying
`power = on` there would light a gas appliance on the strength of a belief that
may have gone stale. Saying `off` can only put a fire out. A continuous pilot is
a standing flame too, so a belief that includes one is left alone as well
unless the user opts in. Both are off by default, along with the whole thing:
the interval defaults to zero.

Timed from the last time the appliance was told anything, by us or by the
handset, or from startup if there has been neither, rather than on a fixed
cadence. A fireplace being actively used is already being told its state
repeatedly; there is nothing to repair a minute after a command landed, and
speaking while the handset is still transmitting would garble both. And a
restart is not a reason to transmit: it is exactly when the belief is least
certain.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .device import Change, ProflameDevice
from .protocol import Mode

_LOGGER = logging.getLogger(__name__)


class ProflameReconciler:
    """Re-asserts the believed state once the radio has been quiet long enough."""

    def __init__(
        self,
        hass: HomeAssistant,
        device: ProflameDevice,
        interval: timedelta,
        *,
        continuous_pilot: bool,
    ) -> None:
        """Initialize the reconciler."""
        self.hass = hass
        self.device = device
        self.interval = interval
        self.continuous_pilot = continuous_pilot
        self._started = dt_util.utcnow()
        self._cancel_timer: Callable[[], None] | None = None
        self._running = False

    @callback
    def async_start(self) -> Callable[[], None]:
        """Begin reconciling, returning the callback that stops it."""
        unsubscribers = [
            # Any transmission, successful or not, moves the deadline.
            self.device.async_add_listener(self._handle_device_update),
            # And a radio coming back is the moment to catch up, rather than
            # whenever a timer that has been firing into a dead transmitter
            # happens to come round again.
            async_track_state_change_event(
                self.hass, [self.device.transmitter], self._handle_transmitter
            ),
        ]
        self._async_schedule()

        @callback
        def stop() -> None:
            for unsubscribe in unsubscribers:
                unsubscribe()
            self._async_cancel()

        return stop

    @callback
    def _handle_device_update(self, _change: Change) -> None:
        # Also how a fire going out brings this back after it stood down for
        # one that was lit: every change of belief arrives here.
        self._async_schedule()

    @callback
    def _handle_transmitter(self, _event: object) -> None:
        self._async_schedule()

    @property
    def _transmitter_usable(self) -> bool:
        state = self.hass.states.get(self.device.transmitter)
        return state is not None and state.state != STATE_UNAVAILABLE

    @property
    def _may_reassert(self) -> bool:
        """Whether the believed state is one a timer is allowed to say again.

        Only plain off, and only without a standing pilot unless that was
        opted into. A handset thermostat mode is not off even with the fire
        out: the handset repeats that itself, and it is not ours to say.
        Anything else asks for gas to burn, and that is
        for a person or something they set up to decide, not a timer acting
        on a belief nobody has confirmed.
        """
        state = self.device.state
        if state.mode is not Mode.OFF:
            return False
        return self.continuous_pilot or not state.pilot

    @callback
    def _async_cancel(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _async_deadline(self) -> datetime:
        """When the state should next be re-asserted.

        Counted from the last *attempt* rather than strictly from the last
        success. Counting only successes would spin: a failed reconcile leaves
        the last success where it was, so its deadline stays in the past and
        the retry is immediate, forever, against a radio that is plainly not
        working.

        The handset counts as well: whatever it said last, the appliance heard.

        With none of that yet in this run of Home Assistant, counted from
        startup, so that starting up transmits nothing.
        """
        device = self.device
        spoken = [at for at in (device.last_success, device.last_failure, device.last_heard) if at]
        return max([self._started, *spoken]) + self.interval

    @callback
    def _async_schedule(self) -> None:
        """Set the timer for the next re-assertion, replacing any pending one."""
        self._async_cancel()
        if not self.interval or self._running:
            return
        if not self._transmitter_usable:
            # Nothing to schedule against a radio that cannot transmit. The
            # state listener above brings this back when the radio does.
            return
        if not self._may_reassert:
            return

        deadline = self._async_deadline()
        if deadline <= dt_util.utcnow():
            self.hass.async_create_task(self._async_reconcile())
            return
        self._cancel_timer = async_track_point_in_utc_time(
            self.hass, self._async_fire, deadline
        )

    async def _async_fire(self, _now: datetime) -> None:
        self._cancel_timer = None
        # Not straight to the re-assertion: a handset repeating itself moves the
        # deadline without changing the belief, so nothing rescheduled this.
        self._async_schedule()

    async def _async_reconcile(self) -> None:
        """Re-assert the state, then arrange the next one either way."""
        # Checked again here, not only when scheduling: a frame from the handset
        # can light the fire between a task being created and it running.
        if self._running or not self._may_reassert:
            return
        self._running = True
        try:
            await self.device.async_reconcile()
        except HomeAssistantError as err:
            # Counted and timestamped by the device already; this is only to
            # stop it escaping into the event loop as an unhandled task.
            _LOGGER.debug("reconcile could not be transmitted: %s", err)
        finally:
            self._running = False
        self._async_schedule()
