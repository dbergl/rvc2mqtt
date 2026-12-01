# Chassis fuel level on RV-C (short design)

Approved in conversation 2026-11-30.

## Intent

The Timberline heater burns fuel from the ProMaster's own tank, so the owner wants
the van's fuel level available on the coach's RV-C bus, with a view to showing it on
the Firefly panel's Climate screen. `obd2mqtt` (separate project, `~/projects/rv/fixd`)
reads the level from the OBD port into MQTT. rvc2mqtt broadcasts it as
CHASSIS_MOBILITY_STATUS_2 (DGN 1FEA8). The panel element is the firefly-firmware
project's work, not this one's.

## Goals

- Broadcast the last good fuel level on 1FEA8 at a steady rate.
- Keep broadcasting it while the van is parked with the ignition off.
- Have a reading on the bus straight after an rvc2mqtt restart.
- Decode 1FEA8 in `rvc-spec.yml` so the tools and logs show it.

## Non-goals

- Speed, RPM, ignition, gear or chassis voltage on the bus (1FFF4 and friends).
- A Home Assistant sensor from this entity; the value is already in MQTT from obd2mqtt.
- A TANK_STATUS (1FFB7) copy. Every instance the panel decodes already drives a
  fresh/black/grey/LPG gauge, and the G12 is the 1FFB7 publisher.
- Any ignition or "parked" flag in the frame. If wanted later, bytes 6-7 are spare;
  tell the firefly-firmware session before using them.

## Anti-goals

- Showing a number when there is simply no reading. Until a first reading arrives
  nothing is sent at all (amended 2026-11-30 at the panel side's request: the
  panel's stock readout draws a received 0xFF as "255%", and shows dashes when no
  frame has come for 10 s).
- Going silent because obd2mqtt is offline. The panel shows dashes after about 10 s
  without a frame, which should mean "bridge stopped", not "van is off".

## Interfaces (agreed with the other two sessions)

MQTT in, from obd2mqtt:

- `obd/fuel_level` — retained, plain number, percent 0.0-100.0, one decimal. Written
  only on a valid reading; re-published every 60 s while the van answers. May be
  absent entirely (never published yet).
- `obd/status` — retained, `online` | `offline`.

CAN out, to the panel:

- DGN 1FEA8, priority 6, 8 data bytes.
- Byte 3 = fuel level, uint8, standard RV-C percent (Table 5.3): 0.5 % per bit,
  0-200 for 0-100 %. Never 0xFF: with no reading the frame is not sent.
  (Amended 2026-11-30 at the owner's request to follow the spec; originally whole
  percent, after the Mira app's Mid City decoder. The panel displays (raw + 1) >> 1.)
- Every other byte 0xFF (the RVIA proposal puts an odometer in bytes 4-7; the Mid
  City bridge puts DPF and DEF in bytes 4 and 5; neither is sent).
- Source address `82` (the address rvc2mqtt already transmits from; the panel's
  receive filter ignores the sender). Not `C0`, which firefly-firmware uses as a
  probe address.
- Every 5 s.

Layout source: the RVIA amendment proposal for 1FEA8 (fuel level in byte 3, values
per Table 5.3). The ratified spec table has not been read.

## Approaches considered

1. **New entity in `rvc2mqtt/entity/`, following `virtual_inverter` — chosen.**
   That entity already subscribes to another bridge's retained topics
   (`register(..., retain_ok=True)`) and transmits from `tick()`. Same shape, far
   smaller.
2. Node-RED flow injecting raw frames. Puts bus logic outside this repo, untested.
3. obd2mqtt writing to CAN directly. Defeats the MQTT split the owner asked for and
   gives that container bus access it otherwise doesn't need.

## Design

- Entity `chassis_fuel` (`rvc2mqtt/entity/chassis_fuel.py`), matched from the
  floorplan by `name: CHASSIS_MOBILITY_STATUS_2`, `type: chassis_fuel`.
- Floorplan options, all optional: `source_topic_base` (default `obd`),
  `source_id` (default `82`), `interval` seconds (default 5).
- Subscribes to `<base>/fuel_level` and `<base>/status` with retained messages
  accepted.
- Holds the last good value in memory. Each interval, `tick()` queues one 1FEA8
  frame with the value rounded to the nearest half percent; if none has arrived yet it
  queues nothing.
- A payload that is non-numeric or outside 0-100 is ignored (the previous value is
  kept) and logged once per distinct bad payload, not every time.
- `obd/status` is logged on change only; it does not affect what is sent.
- `process_rvc_msg` returns `False` for everything: the entity consumes no bus
  messages, so it cannot starve other entities under first-match dispatch.
- `rvc-spec.yml`: add 1FEA8 with fuel level (byte 3, `unit: pct`).
- Test file `test/chassis_fuel_test.py`; a line in the docs where entity types and
  floorplan options are listed.

## Left to the builder

Rounding rule at .5, log wording, exact test layout, whether the frame is built by
hand or through `rvc_encode.py` (follow whatever `virtual_inverter` does).

Enabling it on the coach means adding the floorplan entry on the Pi; that is a
deployment step for the owner to approve, not part of the code change.
