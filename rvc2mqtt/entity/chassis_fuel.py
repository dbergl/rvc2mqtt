"""
Chassis fuel level: puts the vehicle's fuel level, read from MQTT, on the
RV-C bus as CHASSIS_MOBILITY_STATUS_2 (DGN 1FEA8).

Subscribes to two retained topics published by obd2mqtt:

    <source_topic_base>/fuel_level   plain number, percent 0.0-100.0
    <source_topic_base>/status       online | offline

and transmits one frame every `interval` seconds:

    byte 3      fuel level, whole percent 0-100, 0xFF = no reading yet
    all others  0xFF (byte 4 DPF and byte 5 DEF are diesel-only)

The last good value keeps going out while the vehicle is off or obd2mqtt is
offline, and 0xFF goes out until a first reading arrives, so the bus never
goes quiet and never shows a false 0 %.  `status` is only logged.

This entity consumes no bus messages.

Design: docs/superpowers/specs/2026-11-30-chassis-fuel-design.md

Copyright 2022 Sean Brogan
SPDX-License-Identifier: Apache-2.0

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

"""
import logging
import math
from rvc2mqtt.mqtt import MQTT_Support
from rvc2mqtt.entity import EntityPluginBaseClass

DGN = "1FEA8"
DEFAULT_SOURCE_TOPIC_BASE = "obd"
DEFAULT_SOURCE_ID = "82"
DEFAULT_INTERVAL = 5.0
NOT_AVAILABLE = 0xFF
MAX_WARNED_PAYLOADS = 20


class ChassisFuel(EntityPluginBaseClass):
    FACTORY_MATCH_ATTRIBUTES = {"name": "CHASSIS_MOBILITY_STATUS_2", "type": "chassis_fuel"}

    def __init__(self, data: dict, mqtt_support: MQTT_Support):
        self.id = "chassis-fuel-" + DGN
        super().__init__(data, mqtt_support)
        self.Logger = logging.getLogger(__class__.__name__)

        self.source_topic_base = str(
            data.get('source_topic_base', DEFAULT_SOURCE_TOPIC_BASE)).rstrip('/')

        self.source_id = str(data.get('source_id', DEFAULT_SOURCE_ID))
        try:
            source = int(self.source_id, 16)
        except ValueError:
            raise ValueError(f"source_id must be a hex byte, got {self.source_id!r}") from None
        if not 0 <= source <= 0xFF:
            raise ValueError(f"source_id must be a hex byte, got {self.source_id!r}")

        try:
            self.interval = float(data.get('interval', DEFAULT_INTERVAL))
        except (TypeError, ValueError):
            raise ValueError(f"interval must be a number, got {data.get('interval')!r}") from None
        if not (math.isfinite(self.interval) and self.interval > 0):
            raise ValueError(f"interval must be > 0, got {self.interval}")

        # Written by the MQTT callback (paho thread), read by tick() (main
        # thread).  A single attribute assignment is atomic in CPython, so
        # no lock is needed.
        self.fuel_level = None      # last good reading, percent; None until one arrives
        self.next_tx = 0.0
        self._send_now = False      # set on the first reading; tick() sends without waiting
        self._status = None
        self._warned_payloads = set()

        self.fuel_level_topic = f"{self.source_topic_base}/fuel_level"
        self.source_status_topic = f"{self.source_topic_base}/status"
        # retain_ok: the retained value is the whole point, it is the last
        # good reading from before this process started.
        self.mqtt_support.register(self.fuel_level_topic, self.process_mqtt_msg, retain_ok=True)
        self.mqtt_support.register(self.source_status_topic, self.process_mqtt_msg, retain_ok=True)

    # ---- MQTT in --------------------------------------------------------

    @staticmethod
    def _text(payload) -> str:
        if isinstance(payload, (bytes, bytearray)):
            return bytes(payload).decode('utf-8', errors='replace')
        return "" if payload is None else str(payload)

    def process_mqtt_msg(self, topic, payload, properties=None):
        text = self._text(payload).strip()
        if topic == self.fuel_level_topic:
            self._ingest_fuel_level(text)
        elif topic == self.source_status_topic:
            if text != self._status:
                self._status = text
                self.Logger.info(f"{self.source_status_topic} is {text!r}")

    def _ingest_fuel_level(self, text: str):
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if math.isfinite(value) and 0.0 <= value <= 100.0:
            first = self.fuel_level is None
            self.fuel_level = value
            if first:
                # After a restart the first tick usually beats the retained
                # value off the broker and sends 0xFF.  Don't make the real
                # reading wait out a whole interval behind it.
                self._send_now = True
            return
        # Keep the previous reading.  Warn once per distinct bad payload,
        # and stop altogether once the set is full, so a misbehaving
        # publisher cannot flood the log or grow the set without bound.
        if text in self._warned_payloads or len(self._warned_payloads) >= MAX_WARNED_PAYLOADS:
            return
        self._warned_payloads.add(text)
        self.Logger.warning(
            f"ignoring {self.fuel_level_topic} payload {text!r}: expected a number 0-100")

    # ---- RV-C out -------------------------------------------------------

    def build_frame(self) -> dict:
        level = self.fuel_level
        byte3 = NOT_AVAILABLE if level is None else min(100, int(level + 0.5))
        data = bytes([0xFF, 0xFF, 0xFF, byte3, 0xFF, 0xFF, 0xFF, 0xFF])
        return {"dgn": DGN, "data": data, "source_id": self.source_id}

    def tick(self, now: float):
        if now < self.next_tx and not self._send_now:
            return
        self._send_now = False
        self.next_tx = now + self.interval
        self.send_queue.put(self.build_frame())

    # ---- RV-C in --------------------------------------------------------

    def process_rvc_msg(self, new_message: dict) -> bool:
        # Nothing on the bus is ours to consume, including our own echo.
        return False
