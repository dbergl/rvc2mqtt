# Configuration

There are three different files used for configuration.  These are in yaml format (json is valid yaml).  

## Floor plan 1 or 2

These two files are both optional but without some floor plan nodes this software doesn't do anything.  These files contain a `floorplan` node and then have subnodes with the different devices in your RV.  A device should only be defined in one floor plan file. The main reason to allow for
two input files is to easily support a "HA addon" where a main file might exist and then user entered
text from the WebUI might be written to floor plan 2.

### Common floorplan entry fields

| Field | Required | Description |
|-------|----------|-------------|
| `name` | yes | RV-C DGN name (e.g. `DC_LOAD_STATUS`) |
| `type` | yes | Entity type used to select the plugin (e.g. `light_switch`) |
| `instance` | yes* | RV-C instance number. Some entities omit this if the DGN has no instance field |
| `instance_name` | yes | Human-readable label shown in Home Assistant |
| `status_topic` | no | Override the default MQTT state topic |
| `command_topic` | no | Override the default MQTT command/set topic base |
| `source_id` | no | Hex string — only process CAN frames from this source node |
| `link_id` / `entity_links` | no | Cross-reference another entity by its `link_id` |

### Dimmer switch (`dimmer_switch`) and tank heater (`tank_heater`)

Both types are served by the same implementation in `rvc2mqtt/entity/dimmer_switch.py`
and drive a Firefly dimmer channel via `DC_DIMMER_STATUS_3` / `DC_DIMMER_COMMAND_2`.
They differ only in how the channel is presented to Home Assistant, so use whichever
matches the hardware behind the channel.

| Field | Required | Description |
|-------|----------|-------------|
| `dimmable` | no | Whether the channel supports brightness.  Defaults to `true` for `dimmer_switch` and `false` for `tank_heater` |
| `driver_index` | no | Channel number in the `DC_COMPONENT_DRIVER_STATUS_1`/`_4` telemetry DGNs (default: same as `instance`) |
| `group` | no | RV-C group bitmask sent with commands (default: `'11111111'`) |

A dimmable entity is published to Home Assistant as a `light` with brightness support;
a non-dimmable one as a `switch`.  Set `dimmable: false` on a `dimmer_switch` for a
channel that is really an on/off load such as a water pump or a fan.

**Topics**

| Topic | Direction | Description |
|-------|-----------|-------------|
| `{status_topic}` | publish | `on` / `off` |
| `{command_topic}` | subscribe | `on` / `off` |
| `{status_topic}/brightness` | publish | Brightness 0-100 (dimmable only) |
| `{command_topic}/brightness` | subscribe | Set brightness 0-100 (dimmable only) |
| `{status_topic}/current` | publish | Channel current in amps |
| `{status_topic}/cycle_count` | publish | On-cycle count (diagnostic) |
| `{status_topic}/on_time` | publish | Channel on time in minutes (diagnostic) |

The status topic is subscribed with retained values allowed on startup, so a bridge
restart reads back the last known state instead of republishing it.

#### Example

```yaml
floorplan:
  - name: DC_DIMMER_STATUS_3
    instance: 32
    type: dimmer_switch
    instance_name: main lights
    status_topic: rvc/state/lights/int/main
    command_topic: rvc/set/lights/int/main

  - name: DC_DIMMER_STATUS_3
    instance: 44
    type: dimmer_switch
    instance_name: water pump
    dimmable: false
    status_topic: rvc/state/waterpump
    command_topic: rvc/set/waterpump

  - name: DC_DIMMER_STATUS_3
    instance: 5
    type: tank_heater
    instance_name: tank heater fresh
    status_topic: rvc/state/tanks/fresh/heater
    command_topic: rvc/set/tanks/fresh/heater
```

### G12 tank level sensor (`g12_tank_level`)

Reads raw sensor counts broadcast by the Firefly G12 controller (`G12_TANK_LEVEL_SENSOR` DGN).

| Field | Required | Description |
|-------|----------|-------------|
| `minimum_change` | no | Minimum raw count change before publishing (default: `1`) |
| `33_custom_threshold` | no* | Raw sensor count at which the tank is considered 33% full |
| `66_custom_threshold` | no* | Raw sensor count at which the tank is considered 66% full |
| `100_custom_threshold` | no* | Raw sensor count at which the tank is considered 100% full |

\* All three thresholds must be provided together.  When set, the entity publishes a
`custlvl` percentage topic (`0`, `33`, `66`, or `100`) in addition to the raw
sensor value.  It also publishes the threshold values themselves as retained topics and
exposes them as editable `number` entities in Home Assistant.

Threshold values sent via MQTT command topics are **persisted automatically** to the
floorplan override file so they survive container restarts and reloads.

**Threshold topics** (when `command_topic: rvc/set/tanks/fresh` is set):

| Topic | Direction | Description |
|-------|-----------|-------------|
| `{status_topic}/sensorlvl` | publish | Raw sensor count |
| `{status_topic}/custlvl` | publish | Calculated fill percentage |
| `{status_topic}/cust_threshold_33` | publish | Current 33% threshold value |
| `{status_topic}/cust_threshold_66` | publish | Current 66% threshold value |
| `{status_topic}/cust_threshold_100` | publish | Current 100% threshold value |
| `{command_topic}/cust_threshold_33` | subscribe | Set the 33% threshold |
| `{command_topic}/cust_threshold_66` | subscribe | Set the 66% threshold |
| `{command_topic}/cust_threshold_100` | subscribe | Set the 100% threshold |

#### Example

```yaml
floorplan:
  - name: G12_TANK_LEVEL
    instance: 1
    type: g12_tank_level
    instance_name: fresh water tank
    status_topic: rvc/state/tanks/fresh
    command_topic: rvc/set/tanks/fresh
    minimum_change: 100
    33_custom_threshold: 57400
    66_custom_threshold: 44400
    100_custom_threshold: 22000
```

### G12 controller (`g12_configuration`)

Monitors and controls the Firefly G12 controller (source_id `9C`).  Decodes
`G12_CONFIGURATION` messages (AES settings, voltages, quiet time, tank thresholds,
floorplan selection, etc.) and assembles product identification from multi-packet
transport messages.

`source_id` is required so that only frames from the G12 node are matched.
`command_topic` is optional — omit it if you only want to monitor.

`engine_relay_instance` is optional and opt-in. The G12 drives its engine relay as
an ordinary dimmer channel, and the channel number varies by coach (18 on the
Ethos/Launch/Terrain). Set it to expose `/engine/running` and `/engine/start`:

```yaml
    engine_relay_instance: 18
```

Without it, this entity ignores `DC_DIMMER_STATUS_3` entirely and publishes no
engine entities. Do not guess the number: the entity claims that instance's
status messages, and a wrong value would take a light's status away from its own
`dimmer_switch` entry, since `app.py` stops at the first entity that claims a
message.

Note this key does *not* gate the AES-disable command sequence, which always
includes an engine-relay-off frame. That sequence is replayed byte-for-byte from
a capture of the touchscreen disabling AES, and a command frame cannot starve
another entity. It uses `engine_relay_instance` when set and otherwise falls back
to channel 18, which is correct for all AES 1-wire wiring.

`bms_source_id` is optional and opt-in. It names the source address of a Renogy BMS
running the patched firmware (`renogyBMS`, `0x70` on the coach). With it set, this entity
exposes the custom panel's **Battery Heater** and **Ignore Alarms** buttons. These are not
G12 messages: they are `0EF70` commands addressed to the BMS (`AA55…` heater lease,
`4D53…` alarm-mask lease), and the BMS answers each accepted command at once on its
`0FF70` status broadcast (`RENOGY_BMS_HEATER_STATUS`, also sent every ~2 s). `on` sends
the lease the panel sends (60 min heater, 10 min alarm mask), and `off` cancels it. A stock
BMS neither honours the commands nor sends the status, so leave this key out on one.

```yaml
    bms_source_id: '70'
```

`/pump/link` and `/pump/auto_off_minutes` decode selector `0xEE`, which only the custom
panel build uses (`myfirmware` v54, ops `pumplink` and `pumpauto`). It is one u16: the
Pump Link flag in the high byte and the Auto Off minutes in the low byte. The minutes are
`0` for disabled, or 5–60 in steps of 5. Stock firmware leaves it unset (`0xFFFF`), and
then nothing is published. A command rewrites the whole word, so it is refused until the
G12 has reported the current value. Each write is followed by a read-back, which the G12
answers within about 1 ms. The live countdown runs inside the panel and is never sent on
the bus, so it is not exposed.

**Status topics** (relative to `status_topic`):

| Sub-topic | Description |
|-----------|-------------|
| `/aes/enabled` | AES on/off |
| `/aes/max_engine_run_time` | Max generator run time (minutes) |
| `/aes/time_at_start_volts` | Time at start voltage (seconds) |
| `/aes/stop_at_voltage` | Stop voltage (V) |
| `/aes/time_at_stop_volts` | Time at stop voltage (seconds) |
| `/aes/quiet_time_start` | Quiet time start (HH:MM) |
| `/aes/quiet_time_stop` | Quiet time stop (HH:MM) |
| `/aes/start_at_voltage` | Start voltage (V) |
| `/ags/low_volts_trigger` | AGS low voltage trigger |
| `/ags/gen_start_retries` | AGS start retry count |
| `/ags/config_mode` | AGS configuration mode |
| `/ags/retry_interval` | AGS retry interval |
| `/tanks/threshold_33_pct` | Global 33% tank threshold |
| `/tanks/threshold_66_pct` | Global 66% tank threshold |
| `/tanks/threshold_100_pct` | Global 100% tank threshold |
| `/tanks/black_setting` | Black tank setting |
| `/gen/mode` | Generator AES mode |
| `/floorplan` | Selected floorplan number |
| `/batteries/count` | Number of batteries |
| `/go_power/controller_count` | Go Power controller count |
| `/charger/max_charge_rate` | Max charge rate (%) — read-only, see note below |
| `/inverter/progressive` | Progressive inverter setting |
| `/fans/bath` | Bath fan setting |
| `/lights/cargo_bath_ch25` | Cargo/bath light channel 25 |
| `/lights/bunk_accent` | Bunk accent light setting |
| `/engine/running` | Engine relay state (on/off) — requires `engine_relay_instance` |
| `/pump/link` | Pump Link — water pump follows the bath light (on/off), selector `0xEE` |
| `/pump/auto_off_minutes` | Water Pump Auto Off minutes (`0` = disabled), selector `0xEE` |
| `/bms/battery_heater` | BMS manual heater session armed (on/off) — requires `bms_source_id` |
| `/bms/battery_heater_contactor` | BMS heater relay actually closed (on/off) — requires `bms_source_id` |
| `/bms/ignore_alarms` | BMS alarm-report mask active (on/off) — requires `bms_source_id` |
| `/fault/code` | DM_RV fault code |
| `/fault/description` | DM_RV fault description |
| `/fault/lamp` | DM_RV lamp state |
| `/product_id` | Product identification string |
| `/inputs/<n>/active` | G12 physical input n — `true`/`false`, see note below |
| `/aes/engine_command` | Last AES engine command the G12 announced — `start`/`stop`, see note below |

`/inputs/<n>/active` tracks the G12's physical input pins (`1FBDA`). Three things to know:
a pin is published only once it has been heard from, so **absent means unknown, not
inactive** — an idle pin is silent. A held pin refreshes once a second, which republishes
nothing because the state has not changed. And pin **10 is the ignition sense**, which the
G12 broadcasts under two instances (`0xAA` and `0xFB`); both are folded onto pin 10, so they
can never disagree. Confirmed on the coach 2026-08-24 — firefly-firmware `BUS-BASELINE.md`
PC.24.

`/aes/engine_command` comes from the G12's AES command pulse (`1FBDA` instance `0xBF`): `start`
when AES cranks the engine on low volts, `stop` when it stops the engine, gives up on a failed
start, is disabled, or the panel's AES Stop is pressed. It is the last command, not the engine
state — a start that never cranks still reads `start`, and the same command twice in a row
publishes once. Confirmed on the coach 2026-10-22 (firefly-firmware
`captures/2026-10-22-coach-tests/`).

`/charger/max_charge_rate` has no command topic. The selector behind it (`0x92`) takes a
*signed delta* rather than an absolute value, so a write would have to compute
`target - current` the way the tank-threshold path does, and that round trip has never
been driven from this code. Adjust it on the touchscreen.

**Command topics** (relative to `command_topic`):

| Sub-topic | Description |
|-----------|-------------|
| `/aes/enabled` | Enable/disable AES (`on`/`off`) |
| `/aes/max_engine_run_time` | Set max engine run time |
| `/aes/time_at_start_volts` | Set time at start voltage |
| `/aes/stop_at_voltage` | Set stop voltage |
| `/aes/time_at_stop_volts` | Set time at stop voltage |
| `/aes/quiet_time_start` | Set quiet time start |
| `/aes/quiet_time_stop` | Set quiet time stop |
| `/aes/start_at_voltage` | Set start voltage |
| `/ags/low_volts_trigger` | Set AGS low voltage trigger |
| `/tanks/threshold_33_pct` | Set global 33% threshold |
| `/tanks/threshold_66_pct` | Set global 66% threshold |
| `/tanks/threshold_100_pct` | Set global 100% threshold |
| `/tanks/black_setting` | Set black tank setting |
| `/gen/mode` | Set generator AES mode |
| `/floorplan` | Set selected floorplan |
| `/batteries/count` | Set battery count |
| `/go_power/controller_count` | Set Go Power controller count |
| `/inverter/progressive` | Set progressive inverter |
| `/fans/bath` | Set bath fan |
| `/lights/cargo_bath_ch25` | Set cargo/bath light channel |
| `/lights/bunk_accent` | Set bunk accent light |
| `/ags/retry_interval` | Set AGS retry interval |
| `/engine/start` | Start/stop engine — requires `engine_relay_instance` |
| `/pump/link` | Set Pump Link (`on`/`off`) |
| `/pump/auto_off_minutes` | Set Auto Off minutes (0–60, rounded to 5) |
| `/bms/battery_heater` | `on` = 60-min heater lease, `off` = cancel — requires `bms_source_id` |
| `/bms/ignore_alarms` | `on` = 10-min alarm mask, `off` = cancel — requires `bms_source_id` |

**Floorplan entry example:**

```yaml
floorplan:
  - name: G12
    type: g12_configuration
    source_id: '9C'
    instance_name: Generator Controller
    status_topic: rvc/state/g12
    command_topic: rvc/set/g12
    engine_relay_instance: 18   # optional; omit to disable the engine entities
    bms_source_id: '70'         # optional; patched Renogy BMS heater / alarm mask
```

### G12 DC system (`dc_system` / `DC_SOURCE_STATUS_G12`)

Reads voltage and current from the Firefly G12's proprietary `DC_SOURCE_STATUS_G12`
DGN (functionally equivalent to the standard `DC_SOURCE_STATUS_1`).

**Status topics:**

| Sub-topic | Description |
|-----------|-------------|
| `/voltage` | DC voltage (V, 2 decimal places) |
| `/current` | DC current (A) |

Both sensors are exposed as Home Assistant sensor entities with device class
`voltage` / `current`.

**Floorplan entry example:**

```yaml
floorplan:
  - name: DC_SOURCE_STATUS_G12
    type: dc_system
    instance: 1
    instance_name: G12 Battery
    status_topic: rvc/state/g12/battery
```

### Virtual inverter (`virtual_inverter`)

Presents an inverter that only speaks Modbus (published on MQTT by
[modbus2mqtt](https://github.com/dbergl/modbus2mqtt)) as an RV-C inverter, so
the coach panel can show and switch it.  rvc2mqtt transmits
`INVERTER_STATUS`, `INVERTER_AC_STATUS_1` (line 1 input and output),
`CHARGER_AC_STATUS_1` (line 1 input: the same AC input volts, amps and Hz on
the charger DGN, for panels that read shore power from the charger side of an
inverter-charger), `CHARGER_CONFIGURATION_STATUS` (battery type and bank
size), `INVERTER_DC_STATUS` and `DM_RV` every `interval` seconds, and answers `INVERTER_COMMAND`
(inverter enable/disable) by writing modbus2mqtt's `set/onoff` topic.  State is
also mirrored to the same `rvc/state/inverter/*` topics the real `inverter`
entity uses, and `rvc/set/inverter/enable` (`on`/`off`) works the same way.

A coach has either a real RV-C inverter or a virtual one on a given instance,
never both.  On Lithium coaches put this in the override floorplan and
`_remove` the factory `INVERTER_STATUS` entry.

```yaml
overrides:
  - name: INVERTER_STATUS
    type: inverter
    instance: 1
    _remove: true

  - name: VIRTUAL_INVERTER
    type: virtual_inverter
    instance: 1
    instance_name: renogy
    status_topic: rvc/state/inverter
    command_topic: rvc/set/inverter
    source_topic_base: modbus/inverter     # default
    interval: 1.0                          # seconds between transmissions (default 1.0)
    stale_timeout: ~                       # disabled (default); liveness comes from <base>/connected
    source_id: "42"                        # RV-C source address, hex (default "42")
    fields:
      dc_voltage: {topic: state/battery_voltage, scale: 0.1}
      dc_current: state/battery_current
```

| Field | Required | Description |
|---|---|---|
| `source_topic_base` | no | modbus2mqtt device base topic. The entity subscribes to `<base>/connected` and writes `<base>/set/onoff`. Default `modbus/inverter` |
| `interval` | no | Seconds between RV-C status transmissions. Default `1.0` |
| `stale_timeout` | no | **Disabled by default.** Liveness comes from `<base>/connected`, which modbus2mqtt sets `offline` on poll failures and via its MQTT last-will — message recency is not liveness, because modbus2mqtt publishes on change only. Set a number of seconds here only when the source has no `connected`/LWT topic; transmission then also stops when no `status`/`enabled` update arrives within that window |
| `source_id` | no | Hex source address used for transmitted frames. Default `42`, the inverter address the Lyra panel expects; the bridge's other frames stay on `82`. The virtual inverter does not perform RV-C address claiming, so nothing on the bus will contest a duplicate — confirm `42` (or whatever you set) is unclaimed on your coach before deploying, e.g. `candump can0 \| grep -iE '[0-9a-f]{6}42\b'` (arbitration IDs ending in the source address byte) |
| `charger_config_2_instance` | no | Instance byte of the transmitted `CHARGER_CONFIGURATION_STATUS_2`. Default: the entity's `instance`. See [shore breaker size](#shore-breaker-size-and-charge-rate) |
| `shore_breaker_set_topic` | no | Topic the AC input limit is written to, relative to `source_topic_base`. Default `set/max_ac_input_current` |
| `shore_breaker_min` / `shore_breaker_max` | no | Clamp, in amps, applied to a commanded shore breaker size. Default `5` / `30` |
| `shore_breaker_g12_sync` | no | Keep a Firefly G12's copy of the shore breaker size (config selector 0x90) equal to the inverter's. Default `false` |
| `g12_source_id` | no | Hex source address of the G12, for `shore_breaker_g12_sync`. Default `9C` |
| `shore_breaker_settle` | no | Seconds to wait after a panel press or a change of the inverter's value before pushing it to the G12. Default `2.0` |
| `charger_rated_current` | with `charge_current_limit` | The charger's maximum DC output in amps; the charge rate is reported as a percentage of it. Startup fails if `charge_current_limit` is mapped without it |
| `fields` | no | Map of RV-C field → MQTT topic. A value is either a topic string (scale 1.0) or `{topic: …, scale: …}`. Relative topics are joined to `source_topic_base`. Set a field to `~` to unmap it. Unmapped fields are sent as RV-C "not available" |

Fields, with defaults:

| Field | Default topic | Scale | Used in |
|---|---|---|---|
| `status` | `state/status` | — | `INVERTER_STATUS.status` (SRNE code, see below) |
| `enabled` | `state/onoff` | — | `INVERTER_STATUS` inverter-enabled bits |
| `fault` | `state/fault` | — | forces status `disabled`; mirrored to `…/fault` |
| `ac_in_voltage` | `state/AC_Input_Voltage` | `0.1` | `INVERTER_AC_STATUS_1` (input), `CHARGER_AC_STATUS_1` |
| `ac_in_current` | unmapped | `1.0` | `INVERTER_AC_STATUS_1` (input), `CHARGER_AC_STATUS_1` |
| `ac_in_frequency` | `state/AC_Input_Frequency` | `0.01` | `INVERTER_AC_STATUS_1` (input), `CHARGER_AC_STATUS_1` |
| `ac_out_voltage` | unmapped | `1.0` | `INVERTER_AC_STATUS_1` (output) |
| `ac_out_current` | unmapped | `1.0` | `INVERTER_AC_STATUS_1` (output) |
| `ac_out_frequency` | unmapped | `1.0` | `INVERTER_AC_STATUS_1` (output) |
| `dc_voltage` | unmapped | `1.0` | `INVERTER_DC_STATUS` |
| `dc_current` | unmapped | `1.0` | `INVERTER_DC_STATUS` |
| `battery_type` | `state/battery_type` | — | `CHARGER_CONFIGURATION_STATUS.battery type` (SRNE code, see below) |
| `battery_capacity` | `state/BattCapacity` | `0.1` | `CHARGER_CONFIGURATION_STATUS.battery bank size` (Ah) |
| `shore_breaker_size` | unmapped | `1.0` | `CHARGER_CONFIGURATION_STATUS_2.shore breaker size` (A); enables `CHARGER_CONFIGURATION_COMMAND_2` |
| `charge_current_limit` | unmapped | `1.0` | `CHARGER_CONFIGURATION_STATUS_2.maximum charge current as percent` |

`scale` multiplies the raw MQTT payload (modbus2mqtt publishes raw register
values; the `/10` in the CSV templates only affects Home Assistant display).

The `DM_RV` diagnostic frame reports "on normal"/"off normal" with lamps off
and no active fault (SPN/FMI all-1s) while healthy, and "off fault" with the
red lamp plus FMI 11 (*failure not identifiable*) when the `fault` field is on
or the Modbus status is 11.  Panels latch fault codes until the device's DM_RV
says all-clear, so this also releases stale faults (e.g. an E2 held from a
previous configuration) once the virtual inverter is on the bus.

Modbus status code (SRNE register 4405) → RV-C status:

| Code | Meaning | RV-C status |
|---|---|---|
| 4 | Mains powered operation | 2 `ac passthru` |
| 5 | Inverter powered operation | 1 `invert` |
| 3, 6, 7 | Soft start / transitions | 5 `waiting to invert` |
| 0, 1, 2, 10 | Power-up, waiting, init, shutdown | 0 `disabled` |
| 11 or `fault` on | Fault | 0 `disabled` |
| other | unknown (warned once) | 0 `disabled` |

Modbus battery type code (SRNE register 4424) → RV-C battery type. RV-C only
defines four chemistries, so codes without an equivalent are sent as "not
available" (and mirrored as `Unknown`):

| Code | Meaning | RV-C battery type |
|---|---|---|
| 2 | Flooded Lead-Acid | 0 `flooded` |
| 3 | Gel Lead-Acid | 1 `gel` |
| 1 | Sealed Lead-Acid | 2 `agm` |
| 4, 5, 6 | Lithium Iron Phosphate (14s/15s/16s) | 3 `lithium iron phosphate` |
| 0 | UserDef | not available |
| 12, 13 | Lithium-Ion (13s/14s) | not available |
| other | unknown (warned once) | not available |

The rest of `CHARGER_CONFIGURATION_STATUS` (charging algorithm, charger mode,
battery sensor, maximum charging current) is sent "not available"; the
installation line is 1, matching the AC status frames.

Mirrored topics under `status_topic`: `status`, `status_definition`, `onoff`,
`fault`, `line1/input/{rms_voltage,rms_current,frequency}`, `line1/output/{rms_voltage,rms_current,frequency}`,
`dc_voltage`, `dc_amperage`, `battery_type` (RV-C chemistry name or `Unknown`),
`battery_capacity` (Ah), `shore_breaker_size` (A), `charge_current_limit` (A) —
only for fields that are mapped.

#### Shore breaker size and charge rate

Off unless the fields are mapped.  With them, the coach panel's Shore Brkr
Size button sets the inverter's AC input current limit and the panel shows the
value the inverter actually holds.

```yaml
  - name: VIRTUAL_INVERTER
    type: virtual_inverter
    instance: 1
    charger_config_2_instance: 3
    charger_rated_current: 40
    shore_breaker_g12_sync: true
    fields:
      shore_breaker_size: {topic: state/max_ac_input_current, scale: 0.1}
      charge_current_limit: {topic: state/current, scale: 0.1}
```

* **Status.** `CHARGER_CONFIGURATION_STATUS_2` (1FF96) is added to the frames
  sent every `interval`: byte 3 is the shore breaker size in whole amps, byte 1
  the charge current limit as a percentage of `charger_rated_current` (0.5 %
  per bit, capped at 100 %).  A value that is unmapped or not yet received is
  sent "not available"; no frame is sent until one of them is known.
* **Command.** `CHARGER_CONFIGURATION_COMMAND_2` (1FF95) at the entity's
  `instance`: byte 3 is clamped to `shore_breaker_min`..`shore_breaker_max` and
  written to `shore_breaker_set_topic` as the raw register value (25 A →
  `250` at scale 0.1).  `0xFF` means no change.  No other byte is ever acted
  on — the G12 relays a charge-rate soft-start ramp in byte 1.
* **The inverter is the authority.** A command equal to the inverter's current
  (clamped) value is not written, and nothing is written while the inverter's
  value is unknown or the Modbus source is offline — a panel press in that
  state is dropped.
* **G12 sync** (`shore_breaker_g12_sync`).  The panel's +/− step the G12's own
  copy of the value (config selector 0x90), so that copy has to follow the
  inverter.  Once the inverter's value has been stable for
  `shore_breaker_settle` seconds, rvc2mqtt asks the G12 what it holds (a
  `1FED9` read-back request, answered with a `15FCE` report) and writes the
  clamped inverter value (a `1FED9` absolute set plus read-back) only when the
  two differ — at startup, and whenever the inverter's value changes from Home
  Assistant or on the inverter itself.  The G12's report within 1 s confirms
  each exchange.  A report rvc2mqtt did not ask for (the panel reads the
  value back on every press) restarts the settle time, so a press in progress
  is never overwritten.  The G12 also relays a change as 1FF95; a relay carrying a
  different value inside that second is not written to the inverter, so a
  real panel press landing in that window is dropped.  Three exchanges in a
  row that are unanswered or answered with the wrong value turn the sync off,
  with an error in the log, until rvc2mqtt restarts or the floorplan is
  reloaded.  `g12_source_id` (default `9C`) is the address the report must
  come from.  The `g12_configuration` entity leaves the selector 0x90 report
  unclaimed so that it reaches this entity.

Notes for a Firefly coach:

* Set `charger_config_2_instance` to something other than 1 or 2.  The G12
  copies byte 1 of a 1FF96 at instances 1 and 2 into one of its own cells, and
  what that cell does is not known.  The panel reads 1FF96 at any instance.
* The absolute write to selector 0x90 was verified on a coach on 2026-11-17
  (set to 15 from 30; relayed and read back as 15).
* Without `shore_breaker_g12_sync`, the panel's first press steps from the
  G12's own value (factory 30 A), not from the inverter's.

### Chassis fuel level (`chassis_fuel`)

Puts the vehicle's fuel level on the RV-C bus as `CHASSIS_MOBILITY_STATUS_2`
(DGN 1FEA8), for coaches whose heater or generator burns chassis fuel.  The
level comes from MQTT, published by obd2mqtt from the vehicle's OBD port:
`<source_topic_base>/fuel_level` (retained, percent 0-100) and
`<source_topic_base>/status` (retained, `online` or `offline`, logged only).

One frame is sent every `interval` seconds with the fuel level in byte 3 as a
standard RV-C percent (0.5 % per bit, so 93 % is sent as 186) and every other
byte not-available.  Nothing is sent until
a first reading arrives (the Firefly panel shows dashes when no frame has come
for 10 s, and would draw a not-available byte as a number), so a missing reading
is never shown as a number.  After that the last good value keeps going out
while the vehicle is off.
The entry takes no `instance` and publishes nothing to MQTT.

```yaml
  - name: CHASSIS_MOBILITY_STATUS_2
    type: chassis_fuel
    source_topic_base: obd     # default; reads <base>/fuel_level and <base>/status
    source_id: '82'            # default; CAN source address, hex
    interval: 5                # seconds between transmissions (default 5)
```

### Example

``` yaml

floorplan:
  - name: DC_LOAD_STATUS
    instance: 1
    type: light_switch
    instance_name: bedroom light

  - name: DC_LOAD_STATUS
    instance: 2
    type: light_switch
    instance_name: living room light

  - name: DC_LOAD_STATUS
    instance: 8
    type: light_switch
    instance_name: awning light

  - name: THERMOSTAT_AMBIENT_STATUS
    instance: 2
    type: temperature
    instance_name: bedroom temperature

  - name: TANK_STATUS
    instance: 0
    type: tank_level
    instance_name: fresh water tank

  - name: TANK_STATUS
    instance: 1
    type: tank_level
    instance_name: black waste tank

  - name: TANK_STATUS
    instance: 2
    type: tank_level
    instance_name: rear gray waste tank

  - name: TANK_STATUS
    instance: 18
    type: tank_level
    instance_name: galley gray waste tank

  - name: TANK_STATUS
    instance: 20
    type: tank_level
    instance_name: what tank is this 20

  - name: TANK_STATUS
    instance: 21
    type: tank_level
    instance_name: what tank is this 21

  - name: WATER_PUMP_STATUS
    type: water_pump
    instance_name: fresh water pump

  - name: WATERHEATER_STATUS
    type: waterheater
    instance: 1
    instance_name: main waterheater

  - name: DC_LOAD_STATUS
    type: tank_warmer
    instance: 34
    instance_name: waste tank heater

  - name: DC_LOAD_STATUS
    type: tank_warmer
    instance: 35
    instance_name: fresh water tank heater

```


## Floorplan override file

When `FLOORPLAN_FILE_1` is set, the app automatically checks for a companion override
file named `<basename>.override.<ext>` in the same directory (e.g.
`floorplan.yml` → `floorplan.override.yml`).  No extra configuration is needed.

The override file lets you customise the primary floorplan without editing it — useful
when the base file is shared or managed externally.  It uses an `overrides:` top-level
key (not `floorplan:`).

Overrides are matched by **`name` + `type` + `instance`** (all three; `instance`
defaults to `null` when omitted).  Only the fields you list are changed; all other
fields from the base entry are preserved.

All three are part of the key, so an override that gets any of them wrong does not
fail — it stops matching and is **appended as a new entry** instead (see "Add a new
entry" below).  Omitting `type` when you meant to amend an existing entry is the
usual way to trip this: the base entry is left untouched and the new entry cannot be
built, producing `Unsupported entry in <base floorplan>` at startup — naming the base
floorplan, not this file.  A warning that does name the override file is logged when
an appended entry has no `type`.

The override file is re-read on every SIGHUP reload, so changes take effect without
restarting the container.

### Override operations

**Update fields** — list only the keys you want to change:

```yaml
overrides:
  - name: DC_LOAD_STATUS
    type: light_switch
    instance: 1
    instance_name: "Master Bedroom"   # only this field is changed
```

**Remove an entry** — add `_remove: true`:

```yaml
overrides:
  - name: DC_LOAD_STATUS
    type: light_switch
    instance: 3
    _remove: true
```

**Add a new entry** — include an entry that doesn't match anything in the base file;
it is appended:

```yaml
overrides:
  - name: TANK_STATUS
    type: tank_level
    instance: 5
    instance_name: "Gray Tank 2"
    status_topic: rvc/state/tanks/gray2
```

### Full example

```yaml
overrides:
  # Rename an existing light
  - name: DC_LOAD_STATUS
    type: light_switch
    instance: 1
    instance_name: "Master Bedroom"

  # Remove an entry that doesn't exist in this coach
  - name: SOLAR_CONTROLLER_STATUS
    type: solar
    instance: 1
    _remove: true

  # Override tank thresholds with coach-specific calibration values
  - name: G12_TANK_LEVEL
    type: g12_tank_level
    instance: 1
    command_topic: rvc/set/tanks/fresh
    33_custom_threshold: 57400
    66_custom_threshold: 44400
    100_custom_threshold: 22000
```

## Log Config File

This is optional and allows for complex logging to be setup.  If provided the yaml file needs to follow 
<https://docs.python.org/3/library/logging.config.html#logging-config-dictschema>

If not provided the app will do basic docker logging.


## Example

This example setups up 3 log files and a basic logger to console.  It assumes you have a volume mapped at 
`/config` of the container.  

`RVC2MQTT.log` is a basic INFO level logger for the app
`RVC_FULL_BUS_TRACE.log` will capture all rvc messages (in/out)  
`UNHANDLED_RVC.log` will capture all the rvc messages that are not handled by an object.

``` yaml
#
# Logging info
# See https://docs.python.org/3/library/logging.config.html#logging-config-dictschema
#
logger:
  version: 1
  handlers:
    debug_console_handler:
      level: INFO
      class: logging.StreamHandler
      formatter: brief
      stream: ext://sys.stdout

    debug_file_handler:
      class : logging.handlers.RotatingFileHandler
      formatter: default
      maxBytes: 10485760   #10 mb
      backupCount: 1
      level: INFO
      filename: /config/RVC2MQTT.log
      mode: w

    unhandled_file_handler:
      class : logging.handlers.RotatingFileHandler
      formatter: trace
      maxBytes: 10485760   #10 mb
      backupCount: 1
      level: DEBUG
      filename: /config/UNHANDLED_RVC.log

    rvc_bus_trace_handler:
      class : logging.handlers.RotatingFileHandler
      formatter: trace
      filename: /config/RVC_FULL_BUS_TRACE.log
      maxBytes: 10485760   #10 mb
      backupCount: 3
      level: DEBUG

  loggers:
    "": # root logger
      handlers:
        - debug_console_handler
        - debug_file_handler
      level: DEBUG
      propagate: False

    "unhandled_rvc": # unhandled messages
      handlers:
        - unhandled_file_handler
      level: DEBUG
      propagate: False

    "rvc_bus_trace": # all bus messages
      handlers:
        - rvc_bus_trace_handler
      level: DEBUG
      propagate: False

  formatters:
    brief:
      format: "%(message)s"
    default:
      format: "%(asctime)s %(levelname)-8s %(name)-15s %(message)s"
      datefmt: "%Y-%m-%d %H:%M:%S"
    trace:
      format: "%(asctime)s %(message)s"
      datefmt: "%Y-%m-%d %H:%M:%S"


```
