"""The state Home Assistant keeps for one fireplace, and how it sends it.

The appliance is stateless: every frame carries the complete state of every
field, it never asks what it is currently doing, and the levels that survive a
power cycle survive in the *handset*, not in the fireplace. So something has to
hold that state on Home Assistant's behalf, and this is it.

The consequence, spelled out in docs/PROTOCOL.md: Home Assistant and the
handset are two state holders that cannot hear each other. This one listens, so
it follows the handset. The handset cannot listen, so after a command from here
it is stale, and the next press on it will transmit that stale state.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from homeassistant.components.radio_frequency import async_send_command
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .protocol import Mode, ProflameCommand, Remote, State, decode_burst
from .receiver import FrameSource

_LOGGER = logging.getLogger(__name__)

_STORE_VERSION = 1

#: How long the handset may stay silent before its thermostat is presumed gone.
#: A running handset thermostat repeats itself about every 639 seconds, so this
#: spans two repeats and forgives missing one of them.
HANDSET_SILENCE = timedelta(minutes=22)


class Origin(StrEnum):
    """What caused a change to the believed state.

    Carried rather than inferred. Every bug this integration has had came from
    working out who had caused a change by comparing values, which cannot tell
    "I set it to 4" from "somebody else set it to 4" and is blind to any field
    the comparison does not happen to include. See docs/STATE.md.
    """

    #: One of the direct manual controls: the switch, flame, blower, light or
    #: pilot. Not split further, because nothing downstream needs to know which
    #: one a person reached for, and a distinction nobody consumes will rot.
    USER = "user"
    #: The thermostat, whether regulating or acting on its own controls.
    THERMOSTAT = "thermostat"
    #: The auto-off deadline.
    TIMER = "timer"
    #: A frame off the air that says something the handset had not said before:
    #: somebody pressed a button, or its thermostat decided something.
    HANDSET = "handset"
    #: The handset saying again what it said last, which it does by itself. The
    #: appliance obeys it like any other frame, but nobody asked for anything.
    HANDSET_REPEAT = "handset_repeat"
    #: Loaded from storage at startup. Believed, never transmitted.
    RESTORE = "restore"
    #: The reconciler re-asserting what was already believed.
    RECONCILE = "reconcile"


def state_to_data(state: State) -> dict[str, int]:
    """A state as plain JSON values, for the store and for config entry data."""
    return {
        "power": int(state.power),
        "flame": state.flame,
        "fan": state.fan,
        "light": state.light,
        "thermostat": int(state.thermostat),
        "aux": int(state.aux),
        "front": int(state.front),
        "pilot": int(state.pilot),
    }


def state_from_data(data: Mapping[str, Any]) -> State:
    """The inverse of `state_to_data`.

    Raises `KeyError` for a missing field and `ValueError` for a level the
    protocol cannot express.
    """
    return State(
        power=bool(data["power"]),
        flame=data["flame"],
        fan=data["fan"],
        light=data["light"],
        thermostat=bool(data["thermostat"]),
        aux=bool(data["aux"]),
        front=bool(data["front"]),
        pilot=bool(data["pilot"]),
    )


class Control(StrEnum):
    """Who decides whether the fire is lit, and how high."""

    #: Nobody, and the fire is out.
    OFF = "off"
    #: Nobody. The fire is lit and stays as it is until somebody changes it.
    MANUAL = "manual"
    #: The handset's plain thermostat, "ON" on its display.
    HANDSET_THERMOSTAT = "handset_thermostat"
    #: The handset's modulating thermostat, "SMART" on its display.
    HANDSET_SMART = "handset_smart"
    #: The thermostat in Home Assistant.
    HOME_ASSISTANT = "home_assistant"


class HandsetInControlError(ServiceValidationError):
    """The handset's thermostat is running, so the fire is not ours to change."""

    def __init__(self, translation_key: str = "handset_in_control") -> None:
        """Initialize the error."""
        super().__init__(translation_domain=DOMAIN, translation_key=translation_key)


@dataclass(frozen=True, slots=True)
class Change:
    """One transition of the believed state, and where it came from."""

    origin: Origin
    previous: State
    current: State

    def moved(self, field: str) -> bool:
        """Whether one field, or `lit` or `mode`, differs across this change."""
        return getattr(self.previous, field) != getattr(self.current, field)


class ProflameDevice:
    """Holds the believed appliance state and puts changes on the air."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        transmitter: str,
        remote: Remote,
        frequency: int,
    ) -> None:
        """Initialize the device."""
        self.hass = hass
        self.entry_id = entry_id
        self.transmitter = transmitter
        self.remote = remote
        self.frequency = frequency
        self.state = State()
        #: When the auto-off timer should fire, if one is armed. Persisted so
        #: a restart cannot quietly drop it and leave the fire burning.
        self.auto_off_at: datetime | None = None
        #: The last transmission the radio accepted, the last that it did not,
        #: and how many have failed. Deliberately not persisted: after a restart
        #: nothing has been said to the appliance yet.
        self.last_success: datetime | None = None
        self.last_failure: datetime | None = None
        self.last_error: str | None = None
        self.failures = 0
        #: When the handset was last heard, whether or not it said anything new.
        self.last_heard: datetime | None = None
        #: Somebody asked for the fire to be put out while the handset's
        #: thermostat had it. Stands until that thermostat stops.
        self.off_refused = False
        #: What the handset said last, to tell its repeats from news.
        self._handset_state: State | None = None
        self._started = dt_util.utcnow()
        self._listeners: list[Callable[[Change], None]] = []
        #: Anything holding a standing request on the appliance, by name, with
        #: the callback that withdraws it and a predicate saying whether it is
        #: currently the one acting.
        #:
        #: The two are not the same and conflating them breaks something either
        #: way. A yielded thermostat holds its request but is not driving: it
        #: must still be reachable when heating is called off, or an expiring
        #: timer cannot stop it and the next resume relights the fire. And a
        #: thermostat that has merely reached temperature *is* driving even
        #: though the fire is out, or a timer would vanish the moment the room
        #: got warm.
        self._managers: dict[str, tuple[Callable[[], None], Callable[[], bool]]] = {}
        self._store = Store[dict[str, Any]](hass, _STORE_VERSION, f"{entry_id}_state")

    async def async_load(self, learned: State | None = None) -> None:
        """Restore the state believed current when Home Assistant last ran.

        A guess, and unavoidably so: nothing can be asked. It is a better guess
        than "everything off", which would have the first command turn the
        blower and light off as a side effect of adjusting the flame.

        With nothing stored, which is every entry's first start, ``learned``
        is the next best guess: the state in the frame the handset was learned
        from, the last thing the handset said before anything here was
        listening. Its levels, pilot and other settings are what the handset
        will send on its next press, so they are what a command from here
        should carry too.

        Except the mode, which is always seeded off. That frame is a button
        press made during setup to be heard, possibly the power button, and by
        the time the entry starts it may well be stale. A stale "on" is the
        dangerous kind: every command carries the whole state, so adjusting the
        light would relight a fire somebody had put out since, and the
        reconciler would stand down for a fire that is not burning. A stale
        "off" can only ever put a fire out, and is what an entry started with
        before this. A fire that really is lit corrects the belief the next
        time the handset is used.

        Either way this only sets the belief. Nothing is transmitted, and
        nothing is stored until something actually changes.
        """
        restored: State | None = None
        if (stored := await self._store.async_load()) is not None:
            try:
                restored = state_from_data(stored)
            except (KeyError, ValueError) as err:
                _LOGGER.warning("ignoring unusable stored state: %s", err)
            if (deadline := stored.get("auto_off_at")) is not None:
                self.auto_off_at = dt_util.parse_datetime(deadline)
        if restored is not None:
            self.state = restored
        elif learned is not None:
            self.state = learned.evolve(power=False, thermostat=False)
            _LOGGER.debug("nothing stored; seeded from the learned frame: %s", self.state)

    @callback
    def async_add_listener(
        self, listener: Callable[[Change], None]
    ) -> Callable[[], None]:
        """Subscribe to state changes, returning an unsubscribe."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    @callback
    def async_start_listening(self, source: FrameSource) -> Callable[[], None]:
        """Follow the handset by watching what the receiver hears."""

        @callback
        def handle_frame(timings: list[int]) -> bool:
            frames = decode_burst(timings)
            if not frames:
                _LOGGER.debug("heard a burst with no Proflame frame in it")
                return False
            ours = False
            for decoded in frames:
                # Somebody else's fireplace on the same band is not ours to follow.
                if (decoded.remote.serial1, decoded.remote.serial2) != (
                    self.remote.serial1,
                    self.remote.serial2,
                ):
                    _LOGGER.debug(
                        "ignoring handset %02x%02x, not the one this fireplace learned",
                        decoded.remote.serial1,
                        decoded.remote.serial2,
                    )
                    continue
                ours = True
                self.last_heard = dt_util.utcnow()
                repeat = decoded.state == self._handset_state
                self._handset_state = decoded.state
                if decoded.state == self.state:
                    continue
                _LOGGER.debug("following the handset: %s", decoded.state)
                # Persisted like any other change. What the handset tells us is
                # every bit as much the believed state as what we sent ourselves,
                # and forgetting it across a restart would leave the next command
                # built on a stale belief.
                self.hass.async_create_task(
                    self._async_adopt(
                        decoded.state, Origin.HANDSET_REPEAT if repeat else Origin.HANDSET
                    )
                )
            return ours

        return source.async_subscribe(handle_frame)

    @property
    def control(self) -> Control:
        """Who is deciding about the fire.

        A holder that has yielded does not count: it is waiting, not deciding.
        """
        match self.state.mode:
            case Mode.THERMOSTAT:
                return Control.HANDSET_THERMOSTAT
            case Mode.SMART:
                return Control.HANDSET_SMART
            case Mode.MANUAL | Mode.OFF as mode:
                if any(driving() for _, driving in self._managers.values()):
                    return Control.HOME_ASSISTANT
                return Control.MANUAL if mode is Mode.MANUAL else Control.OFF

    @property
    def handset_in_control(self) -> bool:
        """Whether the handset's thermostat would undo what we tell the fire.

        It repeats its state every few minutes and the appliance obeys, so
        while it is running a command about the fire from here would not last.
        One that has gone quiet for longer than its repeats allow has a flat
        battery or is out of reach, and must not lock anybody out. With nothing
        heard yet in this run, the silence counts from startup.
        """
        heard = self.last_heard or self._started
        return self.state.thermostat and dt_util.utcnow() - heard < HANDSET_SILENCE

    @callback
    def async_register_manager(
        self,
        name: str,
        stop: Callable[[], None],
        driving: Callable[[], bool],
    ) -> Callable[[], None]:
        """Declare a standing request, how to withdraw it, and whether it acts."""
        self._managers[name] = (stop, driving)
        self._notify()

        def unregister() -> None:
            if self._managers.pop(name, None) is not None:
                self._notify()

        return unregister

    async def async_reconcile(self) -> None:
        """Say the believed state again, so the appliance matches it.

        Nothing keeps the *appliance* correct on its own — a command the air
        carried but the appliance did not act on, a handset press during a
        receiver outage, a mains cut — and it cannot be asked. Saying it again
        is the only way to close a gap that has already opened.

        Verbatim, whatever is believed. Which beliefs are safe to say again
        unprompted is the reconciler's decision, not this method's. See
        docs/STATE.md.
        """
        await self._async_send(Origin.RECONCILE, self.state)

    async def async_shut_down(self) -> None:
        """Stop everything driving the appliance, then put the fire out.

        Turning the fire off is not enough on its own: whatever was managing it
        would simply light it again. Anything that means "stop heating" rather
        than "off for now" has to come through here.
        """
        for stop, _ in list(self._managers.values()):
            stop()
        self._managers.clear()
        self._notify()
        await self.async_extinguish(Origin.TIMER)

    async def async_extinguish(self, origin: Origin) -> None:
        """Put the fire out and leave the appliance in off, if it is not already.

        Refused while the handset's thermostat is in control, and the refusal
        is remembered in `off_refused`: somebody expects the fire to go out and
        it will not.
        """
        if self.handset_in_control:
            _LOGGER.warning(
                "not putting the fire out for %s: the handset's thermostat is in control",
                origin,
            )
            self.off_refused = True
            self._notify()
            raise HandsetInControlError("handset_in_control_off")
        if self.state.mode is not Mode.OFF:
            await self.async_set_fire(origin, lit=False)

    async def async_set_fire(
        self, origin: Origin, *, lit: bool | None = None, flame: int | None = None
    ) -> None:
        """Light the fire, put it out or set its level, in manual mode.

        Whatever is not given stays as it is. Leaves a handset thermostat mode
        whose handset has gone quiet; raises `HandsetInControlError` while that
        thermostat is still in control.
        """
        if self.handset_in_control:
            raise HandsetInControlError
        await self._async_send(
            origin,
            self.state.evolve(
                thermostat=False,
                power=self.state.lit if lit is None else lit,
                flame=self.state.flame if flame is None else flame,
            ),
        )

    async def async_set(
        self,
        origin: Origin,
        *,
        fan: int | None = None,
        light: int | None = None,
        pilot: bool | None = None,
    ) -> None:
        """Change what is not the fire, leaving the fire and its mode alone."""
        await self._async_send(
            origin,
            self.state.evolve(
                fan=self.state.fan if fan is None else fan,
                light=self.state.light if light is None else light,
                pilot=self.state.pilot if pilot is None else pilot,
            ),
        )

    async def _async_send(self, origin: Origin, target: State) -> None:
        """Transmit a whole state, and believe it once the radio has taken it."""
        command = ProflameCommand(self.remote, target, frequency=self.frequency)

        # At info, and naming what changed. Several things can command this
        # appliance — the switch, the slider, the thermostat, a timer — and
        # when one of them does something surprising, the first question is
        # always which one, and the log has to be able to answer it.
        before, after = state_to_data(self.state), state_to_data(target)
        changed = ", ".join(
            f"{name}={value}" for name, value in after.items() if value != before[name]
        )
        _LOGGER.info("commanding %s from %s (changed: %s)", target, origin, changed or "nothing")
        try:
            await async_send_command(self.hass, self.transmitter, command)
        except Exception as err:
            # A radio that has been refusing everything for an hour looks
            # exactly like a fireplace nobody has touched, so failures are
            # counted rather than only raised. The belief is left untouched:
            # nothing was said, so nothing changed.
            self.failures += 1
            self.last_failure = dt_util.utcnow()
            self.last_error = str(err) or type(err).__name__
            _LOGGER.warning("transmission failed (%d so far): %s", self.failures, err)
            self._notify()
            raise

        self.last_success = dt_util.utcnow()
        await self._async_adopt(target, origin)

    async def async_set_auto_off(self, deadline: datetime | None) -> None:
        """Remember when the fire should be put out, or that it should not."""
        self.auto_off_at = deadline
        await self._async_save()

    async def _async_adopt(self, state: State, origin: Origin) -> None:
        """Believe this state, remember it, and tell the entities why."""
        change = Change(origin=origin, previous=self.state, current=state)
        self.state = state
        if not state.thermostat:
            self.off_refused = False
        await self._async_save()
        self._notify(change)

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                **state_to_data(self.state),
                "auto_off_at": self.auto_off_at.isoformat() if self.auto_off_at else None,
            }
        )

    @callback
    def _notify(self, change: Change | None = None) -> None:
        """Tell the entities what happened.

        A change with no transition — a manager registering, say — reports
        itself as a reconcile of the current state, since that is exactly what
        it is from a listener's point of view: nothing moved.
        """
        if change is None:
            change = Change(Origin.RECONCILE, self.state, self.state)
        for listener in list(self._listeners):
            listener(change)
