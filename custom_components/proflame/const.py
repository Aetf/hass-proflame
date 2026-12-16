"""Constants for the SIT Proflame integration."""

DOMAIN = "proflame"

CONF_TRANSMITTER = "transmitter"
#: The frame source that hears the handset, as a receiver.FrameSource id.
#: Absent on a transmit-only setup, which controls the fireplace but is deaf
#: to the handset.
CONF_RECEIVER = "receiver"
CONF_FREQUENCY = "frequency"
CONF_SERIAL1 = "serial1"
CONF_SERIAL2 = "serial2"
CONF_VERSION = "protocol_version"
CONF_KEY1 = "key1"
CONF_KEY2 = "key2"
#: The appliance state in the frame the handset was learned from, exactly as
#: heard. Seeds the belief of a fresh entry, which has nothing stored yet.
#: Absent on entries set up before it was recorded.
CONF_LEARNED_STATE = "learned_state"

#: How long the config flow listens for a button press while learning which
#: handset it is talking to.
LEARN_TIMEOUT = 60

CONF_TEMPERATURE_SENSOR = "temperature_sensor"

#: Auto-off durations offered by the timer, in minutes. "none" disarms it.
AUTO_OFF_NONE = "none"
AUTO_OFF_OPTIONS: dict[str, int] = {
    "30_minutes": 30,
    "1_hour": 60,
    "2_hours": 120,
    "3_hours": 180,
    "4_hours": 240,
}

#: How long the radio may stay quiet before the believed state is transmitted
#: again, in minutes. Zero, the default, disables it: re-sending is something a
#: user opts into once they have decided an unattended transmitter on a gas
#: appliance is what they want.
CONF_RECONCILE_INTERVAL = "reconcile_interval"
DEFAULT_RECONCILE_INTERVAL = 0

#: Whether re-sending also covers an appliance believed to be on a continuous
#: (standing) pilot. Off by default: an "off" frame that says continuous pilot
#: asks the appliance to keep a pilot flame burning, and a stale belief there
#: asks for gas to burn that somebody may have turned off.
CONF_RECONCILE_CONTINUOUS_PILOT = "reconcile_continuous_pilot"
DEFAULT_RECONCILE_CONTINUOUS_PILOT = False

#: Key in a repair issue's data naming the config entry its fix reconfigures.
DATA_ENTRY_ID = "entry_id"
