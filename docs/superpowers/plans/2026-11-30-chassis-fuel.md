# Chassis Fuel Level Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Broadcast the van's fuel level, read from obd2mqtt's MQTT topics, on the RV-C bus as CHASSIS_MOBILITY_STATUS_2 (DGN 1FEA8).

**Architecture:** One new plugin entity, `ChassisFuel`, that subscribes to two retained MQTT topics and queues one 1FEA8 frame per interval from `tick()`. Same shape as `rvc2mqtt/entity/virtual_inverter.py`, which is the reference for subscribing (`mqtt_support.register(topic, cb, retain_ok=True)`), timing (`self._clock`, `self.next_tx`) and sending (`self.send_queue.put({"dgn", "data", "source_id"})`). A spec entry makes the frame decodable.

**Tech Stack:** Python 3, paho-mqtt (via `MQTT_Support`), unittest + pytest, YAML spec.

**Spec:** `docs/superpowers/specs/2026-11-30-chassis-fuel-design.md`

## Global Constraints

- DGN `1FEA8`, 8 data bytes; byte 3 = fuel, uint8 whole percent 0-100, no scaling; `0xFF` = no reading; every other byte `0xFF`.
- Defaults: `source_topic_base` `obd`, `source_id` `'82'`, `interval` `5` seconds. Priority is left to the encoder default (6).
- Topics consumed: `<base>/fuel_level` (plain number 0.0-100.0) and `<base>/status` (`online` | `offline`), both retained, either may be absent.
- The entity sends every interval whether obd2mqtt is online or not, and whether or not a value has arrived.
- No Home Assistant discovery, no MQTT publishes, no other DGNs.
- `process_rvc_msg` returns `False` for every message.
- Commits end with a `Co-Authored-By` line only; no `Claude-Session` line.

## Review Focus

1. `obd/fuel_level` never published (no retained message at all): frames still go out, byte 3 = `0xFF`.
2. Garbage or out-of-range payload after a good one (`""`, `"nan"`, `"abc"`, `"-1"`, `"100.1"`, `b"92.9"` as bytes): previous value kept; bytes payloads are decoded, not rejected.
3. `tick()` runs about every millisecond: exactly one frame per interval, never a burst, and the first frame goes out on the first tick.
4. Rounding at the edges: `99.6` → 100, `0.4` → 0, `100.0` → 100; byte 3 never exceeds 100 for a valid value.
5. Bad floorplan values (`interval: 0`, negative, non-numeric; `source_id` not hex): fail at construction with a clear `ValueError`, not at the first tick.

Each is pinned by a test in Task 2.

---

### Task 1: Add 1FEA8 to the RV-C spec

**Files:**
- Modify: `rvc2mqtt/rvc-spec.yml` (insert before the `1FEA7:` entry, near line 4611)
- Test: `test/rvc_test.py`

**Interfaces:**
- Produces: decoded message with `name == 'CHASSIS_MOBILITY_STATUS_2'` and keys `fuel_level`, `dpf_level`, `def_level`.

- [ ] **Step 1: Write the failing test** in `test/rvc_test.py`, following how the existing tests there load the spec and call the decoder

```python
def test_chassis_mobility_status_2(self):
    # 19FEA882: priority 6, DGN 1FEA8, source 82
    msg = <decode arbitration id 0x19FEA882 with data FFFFFF5DFFFFFFFF>
    self.assertEqual(msg['name'], 'CHASSIS_MOBILITY_STATUS_2')
    self.assertEqual(msg['fuel_level'], 93)        # 0x5D, whole percent, NOT halved
    self.assertEqual(msg['dpf_level'], 'n/a')
    self.assertEqual(msg['def_level'], 'n/a')
```

- [ ] **Step 2: Run it** — `pytest test/rvc_test.py -k chassis_mobility_status_2 -v` — Expected: FAIL (unknown DGN / missing name).

- [ ] **Step 3: Add the spec entry**

`1FEA8`, `name: CHASSIS_MOBILITY_STATUS_2`, three `uint8` parameters: byte 3 `fuel level`, byte 4 `dpf level`, byte 5 `def level`. These are whole percent on the wire. Read the `pct` branch in `rvc2mqtt/rvc.py` (around line 290) first: if `unit: pct` scales the value (RV-C's usual 0.5 %/bit), do not use it here; pick the unit/type combination that yields the raw integer and `'n/a'` for 255, so the test above passes without changing the decoder. Add a YAML comment: layout from the Firefly Mira app's Mid City chassis-bridge decoder and an RVIA amendment proposal, whole percent, ratified table not checked.

- [ ] **Step 4: Run** `pytest test/rvc_test.py test/rvc-spec_test.py -v` — Expected: PASS.

- [ ] **Step 5: Commit** — `git add rvc2mqtt/rvc-spec.yml test/rvc_test.py && git commit -m "spec: add CHASSIS_MOBILITY_STATUS_2 (1FEA8) fuel/DPF/DEF levels"`

---

### Task 2: `ChassisFuel` entity

**Files:**
- Create: `rvc2mqtt/entity/chassis_fuel.py`
- Create: `test/chassis_fuel_test.py`
- Modify: `docs/configuration.md` (new `### Chassis fuel level (`chassis_fuel`)` section after the virtual inverter sections, before the `### Example` near line 498)

**Interfaces:**
- Consumes: `EntityPluginBaseClass` (`rvc2mqtt/entity/__init__.py`): `set_rvc_send_queue`, `self.send_queue`, `tick(now)`; `MQTT_Support.register(topic, func, retain_ok=False)` with callback `func(topic, payload, properties=None)`.
- Produces:
  - `class ChassisFuel(EntityPluginBaseClass)` with `FACTORY_MATCH_ATTRIBUTES = {"name": "CHASSIS_MOBILITY_STATUS_2", "type": "chassis_fuel"}`
  - `self.id = "chassis-fuel-1FEA8"` (set before `super().__init__`; no `instance` in the floorplan entry)
  - attributes `source_topic_base: str`, `source_id: str`, `interval: float`, `fuel_level: float | None`, `next_tx: float`
  - `process_mqtt_msg(self, topic, payload, properties=None) -> None`
  - `build_frame(self) -> dict` returning `{"dgn": "1FEA8", "data": bytes(8), "source_id": self.source_id}`
  - `tick(self, now: float) -> None`
  - `process_rvc_msg(self, new_message: dict) -> bool` (always `False`)

- [ ] **Step 1: Write the failing tests** in `test/chassis_fuel_test.py`. Copy the `_make_mock`, `_make_entity` and `_registered` helpers' shape from `test/virtual_inverter_test.py` (entity data: `{'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'}` plus extras). Helper `_frames(e)` drains `e.send_queue` into a list.

```python
# construction
def test_defaults(self):
    e, mock, _ = _make_entity()
    self.assertEqual((e.source_topic_base, e.source_id, e.interval), ('obd', '82', 5.0))
    reg = _registered(mock)
    self.assertTrue(reg['obd/fuel_level'][1])     # retain_ok
    self.assertTrue(reg['obd/status'][1])
    mock.client.publish.assert_not_called()

def test_overrides(self):
    e, mock, _ = _make_entity({'source_topic_base': 'van/obd/', 'source_id': '90', 'interval': 2})
    self.assertIn('van/obd/fuel_level', _registered(mock))
    self.assertEqual(e.build_frame()['source_id'], '90')

def test_bad_config_raises(self):
    for extra in ({'interval': 0}, {'interval': -1}, {'interval': 'x'}, {'source_id': 'zz'}, {'source_id': '1FF'}):
        with self.assertRaises(ValueError):
            _make_entity(extra)

def test_factory_match(self):
    self.assertEqual(ChassisFuel.FACTORY_MATCH_ATTRIBUTES,
                     {'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'})

# frame
def test_no_reading_is_not_available(self):
    e, _, _ = _make_entity()
    self.assertEqual(e.build_frame(), {'dgn': '1FEA8', 'data': bytes([0xFF] * 8), 'source_id': '82'})

def test_value_in_byte_3(self):
    e, _, _ = _make_entity()
    e.process_mqtt_msg('obd/fuel_level', '92.9')
    self.assertEqual(e.build_frame()['data'], bytes.fromhex('FFFFFF5DFFFFFFFF'))

def test_rounding_and_edges(self):
    for payload, byte3 in (('99.6', 100), ('0.4', 0), ('0.0', 0), ('100.0', 100), ('50', 50), (b'92.9', 93), (' 12.3 ', 12)):
        e, _, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', payload)
        self.assertEqual(e.build_frame()['data'][3], byte3, payload)

def test_bad_payload_keeps_previous(self):
    e, _, _ = _make_entity()
    e.process_mqtt_msg('obd/fuel_level', '40.0')
    for bad in ('', 'abc', 'nan', 'inf', '-1', '100.1', None):
        e.process_mqtt_msg('obd/fuel_level', bad)
        self.assertEqual(e.build_frame()['data'][3], 40, repr(bad))

def test_bad_payload_logged_once(self):
    e, _, _ = _make_entity()
    with self.assertLogs(e.Logger, level='WARNING') as cm:
        e.process_mqtt_msg('obd/fuel_level', 'abc')
        e.process_mqtt_msg('obd/fuel_level', 'abc')
        e.process_mqtt_msg('obd/fuel_level', 'xyz')
    self.assertEqual(len(cm.output), 2)

def test_status_does_not_change_frame(self):
    e, _, _ = _make_entity()
    e.process_mqtt_msg('obd/fuel_level', '40.0')
    e.process_mqtt_msg('obd/status', 'offline')
    self.assertEqual(e.build_frame()['data'][3], 40)
    e.process_mqtt_msg('obd/status', 'garbage')   # must not raise

# timing
def test_one_frame_per_interval(self):
    e, _, _ = _make_entity()
    for t in (1000.0, 1000.001, 1002.5, 1004.999):
        e.tick(t)
    self.assertEqual(len(_frames(e)), 1)          # first tick sends, rest inside the interval
    e.tick(1005.0)
    self.assertEqual(len(_frames(e)), 1)

def test_sends_with_no_value_and_while_offline(self):
    e, _, _ = _make_entity()
    e.process_mqtt_msg('obd/status', 'offline')
    e.tick(1000.0)
    self.assertEqual(_frames(e)[0]['data'][3], 0xFF)

# bus
def test_process_rvc_msg_never_claims(self):
    e, _, _ = _make_entity()
    self.assertFalse(e.process_rvc_msg({'dgn': '1FEA8', 'name': 'CHASSIS_MOBILITY_STATUS_2', 'source_id': '82'}))
```

- [ ] **Step 2: Run** `pytest test/chassis_fuel_test.py -v` — Expected: FAIL (module not found).

- [ ] **Step 3: Implement `rvc2mqtt/entity/chassis_fuel.py`** to the Interfaces block above.

Decisions the tests don't fully pin:
- Validate in `__init__`: `interval` via `float()` and `> 0`; `source_id` via `int(str, 16)` in `0..0xFF`; raise `ValueError` naming the field. Strip a trailing `/` from `source_topic_base`.
- Payload parsing: decode `bytes`, strip, `float()`, reject non-finite and anything outside `0.0..100.0`. Byte 3 is `min(100, int(value + 0.5))`.
- Bad payloads: keep a set of already-warned payload reprs (cap it at 20 entries; past that, stop adding and stop warning) so each distinct one logs one WARNING.
- Status: remember the last status string and log at INFO only when it changes. It never affects `build_frame()`.
- `tick`: `next_tx` starts at `0.0`; if `now < next_tx` return; else `next_tx = now + interval` and put one frame. The MQTT callback runs on the paho thread and only assigns `self.fuel_level` (a single attribute assignment, atomic in CPython — same reasoning as the comment in `virtual_inverter.py`), so no lock.
- Module docstring: what it does, the two topics, the frame layout, and that it consumes no bus messages.
- Do not publish anything to MQTT and do not add HA discovery.

- [ ] **Step 4: Run** `pytest test/chassis_fuel_test.py -v` — Expected: PASS.

- [ ] **Step 5: Add a plugin-loader check** to `test/chassis_fuel_test.py`: look at how `test/plugin_support_test.py` / `test/entity_factory_test.py` load the built-in entity directory, and assert that a floorplan entry `{'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'}` produces an object whose `FACTORY_MATCH_ATTRIBUTES` equals `ChassisFuel.FACTORY_MATCH_ATTRIBUTES` (compare the dict, not `isinstance` — plugin-loaded classes are distinct class objects). Run it — Expected: PASS.

- [ ] **Step 6: Document** in `docs/configuration.md`: one paragraph (what it sends, that it keeps sending the last good value while the van is off and sends not-available until a first reading arrives, that the source is obd2mqtt) and this example:

```yaml
  - name: CHASSIS_MOBILITY_STATUS_2
    type: chassis_fuel
    source_topic_base: obd     # default; reads <base>/fuel_level and <base>/status
    source_id: '82'            # default; CAN source address, hex
    interval: 5                # seconds between transmissions (default 5)
```

- [ ] **Step 7: Run the whole suite** — `pytest -v` — Expected: all pass, no new warnings.

- [ ] **Step 8: Commit** — `git add rvc2mqtt/entity/chassis_fuel.py test/chassis_fuel_test.py docs/configuration.md && git commit -m "chassis fuel: broadcast OBD fuel level as CHASSIS_MOBILITY_STATUS_2 (1FEA8)"`

---

## After the plan

Not part of the code change, and each needs the owner's go-ahead:

- Add the floorplan entry on the Pi and restart rvc2mqtt.
- Confirm on the bus with `candump can1,19FEA882:1FFFFFFF` (one frame every 5 s; byte 3 `FF` until the van has been started with the dongle in range).
- Tell the firefly-firmware session the frame is live.
