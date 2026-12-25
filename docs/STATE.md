# The fireplace as a state machine

Five separate bugs in this integration were the same bug. Each was found by
using it, fixed in the place it showed up, and each fix was reasoned out —
twice wrongly. That is a method failing, not luck running out, so this document
enumerates the states, the events and every edge between them, and the next
change to behavior should start here rather than in a file.

## The mistake they all share

Every one of them came from **inferring who caused a change by comparing
values**.

- The thermostat decided it had been overruled by comparing the flame against
  the level it last asked for. That cannot tell "I set it to 4" from "somebody
  else set it to 4", and it is blind to any field it does not compare — which
  is exactly how switching the fire off slipped past a check that only looked
  at the flame.
- The auto-off timer decided the fireplace was finished with by looking at
  `power`. A thermostat at temperature switches the fire off constantly, so a
  two-hour timer evaporated the first time the room got warm.
- The timer's expiry turned the fire off, and the thermostat lit it again a
  minute later, because nothing said the request itself had ended.

A value comparison answers *what* changed. Every one of these needed to know
*who* changed it, and reconstructing that from a diff is guesswork that gets
harder as fields are added.

**So the design principle is: classify at the source.** Every change to the
believed state carries its origin, and everything downstream reacts to a
classified event instead of re-deriving intent from a diff.

## What state there is

Three things, deliberately separate. Conflating the first two is what made
"turn the thermostat off" and "yield the flame" the same act, which put the
fire out when nobody asked.

### 1. The believed appliance state

`power`, `flame`, `fan`, `light`, `pilot` — and `thermostat`, `aux`, `front`,
which this integration never turns on. Not a state machine: any field may take any
legal value. What constrains it is where changes may come from, below.

It is a *belief*. The appliance is stateless, nothing can be queried, and the
levels that survive a power cycle survive in the handset. See
the protocol notes in the [proflame](https://github.com/Aetf/proflame) repository.

Where it starts: whatever was stored when Home Assistant last ran. A fresh
entry has nothing stored, so it starts from the frame the handset was learned
from during setup, the last thing the handset said before anything here was
listening. Every field is taken as heard **except the mode, which starts off**:
`power` and `thermostat` both clear. That frame was a button press made to be
heard, quite possibly on the power button, and it may be stale by the time the
entry starts. A stale "on" would ride along on every command and relight a fire
put out since, and would keep the reconciler standing down; a stale "off" can
only put a fire out. A fire that really is lit corrects the belief the next
time the handset is used. Seeding transmits nothing and stores nothing.

Two things are read off the belief and never stored beside it:

| `thermostat` | `power` | mode | the fire is lit |
|---|---|---|---|
| 0 | 0 | off | no |
| 0 | 1 | manual | yes |
| 1 | 0 | handset thermostat ON | when `flame` > 0 |
| 1 | 1 | handset thermostat SMART | when `flame` > 0 |

**`power` alone does not say whether the fire is lit.** Everything that needs
to know asks `lit`, and everything that needs to know the mode asks `mode`.

### 2. Control ownership

Two thermostats can want the fire: the handset's and the one in Home Assistant.
The diagnostic sensor shows which has it:

| control | when |
|---------|------|
| handset thermostat, ON or SMART | the mode says so |
| Home Assistant thermostat | the machine below is `REGULATING` |
| manual | neither, and the mode is manual |
| off | neither, and the mode is off |

**While the handset's thermostat has the fire, Home Assistant follows and does
not interfere.** The handset repeats its state about every 639 seconds and the
appliance obeys, so a command about the fire from here would be undone within
minutes. Refusing says so at once, and what Home Assistant shows stays what the
fire is doing. So:

- Lighting the fire, setting its level and starting the Home Assistant
  thermostat are refused with an error.
- Putting the fire out is refused with an error **and a repair issue**, because
  somebody expects the fire to go out and it will not. The issue goes away
  once the handset leaves its thermostat.
- The blower, the light and the pilot are not contested. They are sent with the
  handset's mode left as it is, and last until the handset next speaks.

A handset not heard for 22 minutes has missed two repeats: its battery is flat
or it is out of reach. From then on nothing is refused, so that a dead handset
locks nobody out, and the first command about the fire takes the appliance out
of the handset's mode.

What the Home Assistant thermostat is doing is a machine of its own:

| state | meaning |
|-------|---------|
| `IDLE` | Not wanted. The thermostat's mode is `off`. |
| `REGULATING` | The thermostat is driving. Mode `heat`, and it holds the flame. |
| `YIELDED` | The thermostat still wants to drive — mode stays `heat` — but somebody else took the flame. |

`YIELDED` is why `hvac_mode` and `hvac_action` are separate: the request stands,
the thermostat is simply not the one acting on it.

### 3. The auto-off timer

| state | meaning |
|-------|---------|
| `DISARMED` | No deadline. |
| `ARMED(t)` | At `t`, everything driving the appliance stops and the fire goes out. |

The deadline is persisted, because a restart that forgot it would leave the
fire burning exactly when the thing meant to stop it is gone.

## Origins

Every change to the belief carries exactly one:

| origin | raised by |
|--------|-----------|
| `user` | Any Home Assistant entity acting for a person: the switch, the flame number, the blower, the light, the pilot select, the thermostat's own controls. |
| `thermostat` | The control loop deciding for itself. |
| `timer` | The auto-off deadline expiring. |
| `handset` | A frame decoded off the air that says something new — somebody pressing the physical remote, or its own thermostat regulating. |
| `handset_repeat` | The handset saying again what it said last, which it does by itself. The appliance obeys it, so the belief follows, but nobody asked for anything. |
| `restore` | Loaded from storage at startup. Believed, never transmitted. |
| `reconcile` | The reconciler re-asserting a belief that was already held. Changes nothing, so nothing downstream reacts. |

`user` is deliberately not split per entity. Nothing downstream needs to know
*which* control a person used, only that a person used one — and a distinction
nobody consumes is a distinction that will rot.

## Events

Everything that can happen, in full. The tables that follow are indexed by
these.

**From a person, through Home Assistant**

| | event | effect on the belief |
|---|-------|------|
| U1 | switch on / off | mode: manual or off |
| U2 | flame number set | `flame` |
| U3 | blower on / off / speed, from the fan entity or the thermostat's fan mode | `fan` |
| U4 | light on / off / brightness | `light` |
| U5 | pilot select | `pilot` |
| U6 | thermostat mode set to `heat` | — |
| U7 | thermostat mode set to `off` | — |
| U8 | thermostat target temperature set | — |
| U9 | auto-off duration selected | — |
| U10 | auto-off set to none | — |

**From the system**

| | event |
|---|-------|
| S1 | The control loop decides whether the fire is lit, and at what level. |
| S2 | The auto-off deadline is reached. |
| S3 | A frame arrives from the handset, saying something new. |
| S3r | The handset repeats what it said last, and the belief had moved on. |
| S4 | Home Assistant starts and the belief is restored. |
| S5 | The transmitter becomes unavailable, or comes back. |
| S6 | A transmission fails. |
| S7 | The reconcile interval has passed since the appliance was last told anything, by either side, or since startup if there was neither, with a belief the reconciler may re-assert. |

## Control ownership: every edge

Blank means no change of state. U1, U2, U6 and U7 are refused while the
handset's thermostat has the fire, as above; the machine is then always in
`IDLE`, since the handset taking the fire put it there.

| event | from `IDLE` | from `REGULATING` | from `YIELDED` |
|-------|-------------|-------------------|----------------|
| U1 switch the fire | | → `IDLE`, fire left as the person set it | → `IDLE` |
| U2 set flame | | → `YIELDED`, fire untouched | |
| U3 blower | | | |
| U4 light | | | |
| U5 pilot | | | |
| U6 mode `heat` | → `REGULATING`, regulate now | regulate now | → `REGULATING`, regulate now |
| U7 mode `off` | | → `IDLE`, **and put the fire out** | → `REGULATING` first, then `IDLE`, **and put the fire out** |
| U8 set target | records it | regulate now | → `REGULATING`, regulate now |
| U9 U10 auto-off | | | |
| S1 own command | | | |
| S2 deadline | fire out, unless refused | → `IDLE`, fire out | → `IDLE`, fire out |
| S3 S3r handset thermostat, ON or SMART | | → `IDLE` | → `IDLE` |
| S3 handset switched off | | → `IDLE` | → `IDLE` |
| S3 handset lit the fire | | → `IDLE` | → `IDLE` |
| S3 handset changed `flame` | | → `YIELDED` | |
| S3 handset changed anything else | | | |
| S3r repeat in manual or off | | stays, and puts it right at the next tick | stays |
| S4 restore | → mode as stored, yield included | | |
| S5 transmitter gone | | stays, stops trying | stays |
| S6 send failed | | stays, belief unchanged | stays |
| S7 reconcile | | | |

These deserve their reasons written down.

**U1 and S3 switching the fire end the request; U2 and S3-flame only hand over.** Switching
the fire off says the fireplace is finished with; switching it on says it is
wanted whatever the thermostat thinks. Either way the request is withdrawn.
Moving the flame leaves the fire wanted and somebody else choosing the level.
Without the first rule the thermostat notices a cold room a minute later and
relights a fire somebody just switched off by hand.

**Switching the handset off ends the request even when the fire is already
out.** A regulating thermostat spends much of its time with the fire out, and
the button means the same thing then.

**The handset's thermostat always wins.** It cannot hear us and will not stop
repeating itself, so two running thermostats would take the fire from each
other all day.

**A repeat ends nothing.** About two minutes after it was last used, the
handset repeats its state once. Switching the handset's thermostat off in order
to start the one here produces exactly that: an "off" that nobody pressed,
arriving just after this one started. The appliance obeys it, so the belief
follows, and the thermostat corrects it instead of standing down.

**Any interaction with the thermostat ends a yield, and then the new mode
takes effect.** Setting the target resumes control; so does selecting heat; so
does selecting off — which then means stop heating, and the fire goes out.

This is one rule rather than three, on purpose. Making off the single
thermostat interaction that does *not* resume first — so that a yielded
thermostat could be switched off without touching the fire — would be a
special case, and special cases in this table are exactly what produce the
bugs it exists to prevent: reaching for the thermostat is reaching for the
thermostat, whichever of its controls you touch.

**A restore brings back the yield, not just the mode.** Restoring a
thermostat to `heat` while forgetting that somebody had taken the flame off it
would have it resume at the next tick and override a level a person set by
hand — the exact surprise the yield exists to prevent, delivered by a restart
rather than by a bug in the table. Nothing is transmitted on restore; the next
tick decides.

**U3 and U4 change nothing.** The blower and the light are not part of
regulating; the thermostat passes the blower through as a convenience. Only the
fire and its level are contested.

## Auto-off: every edge

| event | from `DISARMED` | from `ARMED(t)` |
|-------|------------------|------------------|
| U9 duration selected | → `ARMED(now + d)` | → `ARMED(now + d)`, restarting the clock |
| U10 none selected | | → `DISARMED` |
| S2 deadline reached | | stop every driver and put the fire out, then → `DISARMED` |
| S2 deadline reached, handset's thermostat has the fire | | → `DISARMED`, the fire stays, and a repair issue says so |
| U1 person switches fire off | | → `DISARMED` |
| U7 thermostat off, taking the fire with it | | → `DISARMED` |
| S3 handset switches fire off | | → `DISARMED` |
| S1 thermostat cycles the fire off, the handset's or ours | | **stays `ARMED`** |
| U1 person switches fire on | | stays; the clock runs from when it was set |
| S4 restore, deadline in the future | → `ARMED(t)` | |
| S4 restore, deadline already passed | → `DISARMED`, then shut down | |

The one that matters is the difference between the last-but-four and the
fourth: *the fire going out* is not the event. **The fire going out at somebody
else's hand** is. A thermostat at temperature switches it off all day.

The control state answers this directly: disarm when it becomes off.

A deadline refused because the handset has the fire is spent, not kept. Kept,
it would put the fire out at whatever moment somebody takes the handset off its
thermostat to go on using the fireplace.

## The reconciler

Everything above keeps the *belief* correct. Nothing above keeps the
**appliance** correct, and the two can drift: a transmission that was accepted
by the air but not by the appliance, a handset press during a radio outage, the
appliance losing mains power. There is no way to ask it, so the only way to
close the gap is to say it again.

So, if the user opts in, the belief is re-transmitted whenever **neither we nor
the handset have transmitted for the reconcile interval**. The interval defaults to zero,
which disables it: an unattended transmitter on a gas appliance is something a
user chooses, not something they get by installing the integration.

Timing it from the last transmission rather than from a fixed clock is what
keeps it from talking over itself: a fireplace being actively used resets the
timer with every command and never reconciles at all, and one nobody has
touched reconciles exactly as often as the interval says. No separate rule is
needed to suppress a re-assertion that has just been made redundant — the
mechanism cannot produce one. The handset counts because the appliance hears it
too, and because speaking while it is still sending would garble both.

With nothing transmitted yet in this run of Home Assistant, the interval counts
from startup. A restart transmits nothing: it is when the belief is least
certain, since the handset may have been used throughout it with nothing
listening, and that is a reason to stay quiet, not to speak.

A re-assertion carries origin `reconcile` and transmits the state already
believed, so it produces no change and nothing downstream reacts to it. It is
invisible to both state machines above, by construction.

### It only ever says "off"

Off means the mode: `power` and `thermostat` both clear. A handset thermostat
mode is left alone even with the fire out. The handset repeats that itself, and
a stale belief there asks for a fire just as `power = on` does.

Re-asserting off can only ever extinguish. If the belief is right it
changes nothing; if the belief is wrong, the error it corrects is a fire
burning that Home Assistant thinks is out — which is the one worth correcting.

Re-asserting `power = on` could relight. If the belief is stale — something
put the fire out, and we did not hear it — a re-assertion would light a gas
appliance that a person may have deliberately extinguished, possibly with
nobody there. So the reconciler never does it: while the fire is believed lit,
it schedules nothing, and a fire going out is a change of belief that brings it
back.

A continuous pilot is a standing flame as well. An `off` frame that says
continuous pilot asks the appliance to keep that pilot burning, and a stale
belief there asks for gas somebody may have turned off. So a belief with a
continuous pilot is left alone too, unless the user turns on the separate
option that includes it.

Both conditions are checked when the re-assertion is scheduled and again
immediately before it is transmitted, since a handset frame can light the fire
in between.

### Edges

| event | effect |
|-------|--------|
| S7, transmitter usable | Transmit the believed state. No state change, no listeners. |
| belief leaves off, or gains a continuous pilot not opted into | Schedule nothing. The next change of belief schedules again. |
| S7, transmitter unavailable | Schedule nothing. The transmitter's own state is watched instead, so the radio coming back is what triggers the catch-up. |
| any successful transmission, or any frame from the handset | Restart the interval from it. |
| a failed transmission | Restart the interval from it too. |

That last row is not what "time it from the last success" first suggests, and
the difference matters. A failed reconcile leaves the last success where it
was, so a deadline computed only from successes stays in the past and the retry
is immediate — forever, against a radio that is plainly not working. Counting
from the last *attempt* costs nothing when things work, since the last attempt
is then also the last success, and turns a spin into one retry per interval
when they do not. A failed attempt also leaves the belief untouched, so there
is no new divergence to hurry about.

The interval and the continuous-pilot option are in the same options flow as
the temperature sensor. Each re-assertion is about a second of air time, so
even a short interval costs a negligible share of the radio.

## Observability

Diagnostic entities, because the questions they answer were asked during
every bug above and could not be answered.

| entity | shows |
|--------|-------|
| `sensor`, diagnostic | Who has the fire: the control state above. |
| `sensor`, diagnostic | Transmissions that failed, counted since startup. |
| `sensor`, diagnostic, timestamp | When the last one failed, with the reason as an attribute. |
| `sensor`, diagnostic, timestamp | When the last one succeeded. |

A failed transmission leaves the belief untouched (invariant 2), which is
correct and also silent: without these, a radio that has been refusing
everything for an hour looks exactly like a fireplace nobody has touched.

## Invariants

1. The belief changes through exactly one function, which always receives an
   origin.
2. The belief is updated only after a transmission succeeds, or when a frame is
   received. A failed transmission changes nothing.
3. Every transmission carries the complete state. The appliance is stateless.
4. Every transmission *about the fire* is in manual mode or off, and none is
   made while the handset's thermostat has the fire. Every other transmission
   leaves the mode exactly as it is believed to be: clearing `thermostat` on
   its own turns ON into off and an idle SMART into a lit manual fire.
5. At most one automatic driver exists at a time: the handset's thermostat or
   the one in Home Assistant.
6. A re-assertion is not a change. The reconciler transmits what is already
   believed, so it raises no event and can never disturb either machine.
7. **A change originating from X never causes X to stand itself down.** This is
   the one every bug violated, and carrying the origin is what makes it hold by
   construction rather than by comparing values carefully enough.

## Consequences that are easy to get wrong

Three behaviors follow from the tables but deserve prose, because each replaced
a subtler wrong version:

- **The expiring timer stops everything, including a yielded thermostat.** A
  `YIELDED` thermostat is deliberately not registered as driving, but row S2
  still takes it to `IDLE` — otherwise its next resume would relight a fire the
  timer had just put out.
- **The auto-off expiry transmits first and disarms only on success.**
  Disarming first looks equivalent and is not: a radio outage at the deadline
  would leave the fire lit and delete the one thing meant to put it out. The
  deadline stays standing in the past and retries when the transmitter
  returns.
- **The control loop catches transmission failures rather than raising.** A
  control loop is the one caller with nobody to raise at; it is already
  rate-limited by `_MIN_INTERVAL`, which doubles as the backoff. Failures are
  counted and surfaced by the diagnostic sensors, so an outage is visible
  rather than merely logged.

One non-edge is worth recording so it is not "fixed" back in: turning off a
*yielded* thermostat does put the fire out. Every interaction with the
thermostat resumes control first, and the new mode then takes effect — making
off the one control that did not resume would be a special case, and special
cases in these tables are what produce bugs.
