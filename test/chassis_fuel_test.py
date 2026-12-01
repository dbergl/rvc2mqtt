"""
Unit tests for the chassis fuel level entity.
"""
import os
import queue
import unittest
from unittest.mock import MagicMock
import context  # add rvc2mqtt package to the python path using local reference
import rvc2mqtt
from rvc2mqtt.entity.chassis_fuel import ChassisFuel
from rvc2mqtt.entity_factory_support import entity_factory
from rvc2mqtt.plugin_support import PluginSupport


def _make_mock():
    mock = MagicMock()
    mock.make_device_topic_string.return_value = 'test/topic'
    mock.TOPIC_BASE = 'rvc2mqtt'
    mock.client_id = 'bridge'
    return mock


def _make_entity(extra: dict = None):
    mock = _make_mock()
    data = {'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'}
    if extra:
        data.update(extra)
    entity = ChassisFuel(data, mock)
    entity.set_rvc_send_queue(queue.Queue())
    return entity, mock


def _registered(mock) -> dict:
    """topic -> (callback, retain_ok) from mock.register calls."""
    out = {}
    for c in mock.register.call_args_list:
        args, kwargs = c
        topic, func = args[0], args[1]
        retain_ok = kwargs.get('retain_ok', args[2] if len(args) > 2 else False)
        out[topic] = (func, retain_ok)
    return out


def _frames(entity) -> list:
    out = []
    while not entity.send_queue.empty():
        out.append(entity.send_queue.get_nowait())
    return out


class Test_Construction(unittest.TestCase):

    def test_defaults(self):
        e, mock = _make_entity()
        self.assertEqual((e.source_topic_base, e.source_id, e.interval), ('obd', '82', 5.0))
        reg = _registered(mock)
        self.assertTrue(reg['obd/fuel_level'][1])     # retain_ok
        self.assertTrue(reg['obd/status'][1])
        mock.client.publish.assert_not_called()

    def test_overrides(self):
        e, mock = _make_entity({'source_topic_base': 'van/obd/', 'source_id': '90', 'interval': 2})
        self.assertIn('van/obd/fuel_level', _registered(mock))
        self.assertIn('van/obd/status', _registered(mock))
        self.assertEqual(e.build_frame()['source_id'], '90')
        self.assertEqual(e.interval, 2.0)

    def test_bad_config_raises(self):
        for extra in ({'interval': 0}, {'interval': -1}, {'interval': 'x'},
                      {'source_id': 'zz'}, {'source_id': '1FF'}):
            with self.assertRaises(ValueError, msg=str(extra)):
                _make_entity(extra)

    def test_factory_match(self):
        self.assertEqual(ChassisFuel.FACTORY_MATCH_ATTRIBUTES,
                         {'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'})

    def test_plugin_loader_builds_it_from_a_floorplan_entry(self):
        p_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'rvc2mqtt', 'entity'))
        factory_map = []
        PluginSupport(p_path, {}).register_with_factory_the_entity_plugins(factory_map)
        obj = entity_factory({'name': 'CHASSIS_MOBILITY_STATUS_2', 'type': 'chassis_fuel'},
                             _make_mock(), factory_map)
        # plugin-loaded classes are distinct class objects: compare the match dict
        self.assertIsNotNone(obj)
        self.assertEqual(obj.FACTORY_MATCH_ATTRIBUTES, ChassisFuel.FACTORY_MATCH_ATTRIBUTES)


class Test_Frame(unittest.TestCase):

    def test_no_reading_is_not_available(self):
        e, _ = _make_entity()
        self.assertEqual(e.build_frame(),
                         {'dgn': '1FEA8', 'data': bytes([0xFF] * 8), 'source_id': '82'})

    def test_value_in_byte_3(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '92.9')
        self.assertEqual(e.build_frame()['data'], bytes.fromhex('FFFFFFBAFFFFFFFF'))   # 92.9 % -> 186 half-percent steps

    def test_rounding_and_edges(self):
        # RV-C Table 5.3 percent: 0.5 % per bit, nearest step
        for payload, byte3 in (('99.6', 199), ('0.4', 1), ('0.2', 0), ('0.0', 0), ('100.0', 200),
                               ('99.9', 200), ('50', 100), (b'92.9', 186), (' 12.3 ', 25)):
            e, _ = _make_entity()
            e.process_mqtt_msg('obd/fuel_level', payload)
            self.assertEqual(e.build_frame()['data'][3], byte3, payload)

    def test_bad_payload_keeps_previous(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '40.0')
        for bad in ('', 'abc', 'nan', 'inf', '-1', '100.1', None, b'\xff\xfe'):
            e.process_mqtt_msg('obd/fuel_level', bad)
            self.assertEqual(e.build_frame()['data'][3], 80, repr(bad))

    def test_bad_payload_logged_once(self):
        e, _ = _make_entity()
        with self.assertLogs(e.Logger, level='WARNING') as cm:
            e.process_mqtt_msg('obd/fuel_level', 'abc')
            e.process_mqtt_msg('obd/fuel_level', 'abc')
            e.process_mqtt_msg('obd/fuel_level', 'xyz')
        self.assertEqual(len(cm.output), 2)

    def test_status_does_not_change_frame(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '40.0')
        e.process_mqtt_msg('obd/status', 'offline')
        self.assertEqual(e.build_frame()['data'][3], 80)
        e.process_mqtt_msg('obd/status', 'garbage')   # must not raise
        e.process_mqtt_msg('obd/status', None)
        self.assertEqual(e.build_frame()['data'][3], 80)


class Test_Timing(unittest.TestCase):

    def test_one_frame_per_interval(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '50.0')
        for t in (1000.0, 1000.001, 1002.5, 1004.999):
            e.tick(t)
        self.assertEqual(len(_frames(e)), 1)          # first tick sends, rest inside the interval
        e.tick(1005.0)
        self.assertEqual(len(_frames(e)), 1)

    def test_silent_until_a_first_reading(self):
        # The panel draws a received 0xFF as "255%"; no frame at all is its
        # "no reading" signal (dashes after 10 s).
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/status', 'online')
        e.process_mqtt_msg('obd/fuel_level', 'abc')
        for t in (1000.0, 1005.0, 1010.0):
            e.tick(t)
        self.assertEqual(_frames(e), [])

    def test_keeps_sending_last_value_while_offline(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '40.0')
        e.process_mqtt_msg('obd/status', 'offline')
        e.tick(1000.0)
        e.tick(1005.0)
        self.assertEqual([f['data'][3] for f in _frames(e)], [80, 80])

    def test_tick_sends_latest_value(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '10.0')
        e.tick(1000.0)
        e.process_mqtt_msg('obd/fuel_level', '75.2')
        e.tick(1005.0)
        self.assertEqual([f['data'][3] for f in _frames(e)], [20, 150])

    def test_first_reading_goes_out_without_waiting_an_interval(self):
        # After a restart the first tick usually beats the retained value
        # off the broker; the reading must not then sit for a whole interval.
        e, _ = _make_entity()
        e.tick(1000.0)
        e.process_mqtt_msg('obd/fuel_level', '61.0')
        e.tick(1000.001)
        self.assertEqual([f['data'][3] for f in _frames(e)], [122])
        e.tick(1000.002)
        e.tick(1005.0)
        self.assertEqual(len(_frames(e)), 0)      # regular cadence resumes from the early send
        e.tick(1005.001)
        self.assertEqual(len(_frames(e)), 1)

    def test_later_readings_do_not_send_early(self):
        e, _ = _make_entity()
        e.process_mqtt_msg('obd/fuel_level', '61.0')
        e.tick(1000.0)
        e.process_mqtt_msg('obd/fuel_level', '60.0')
        e.tick(1000.001)
        self.assertEqual(len(_frames(e)), 1)


class Test_Bus(unittest.TestCase):

    def test_process_rvc_msg_never_claims(self):
        e, _ = _make_entity()
        self.assertFalse(e.process_rvc_msg(
            {'dgn': '1FEA8', 'name': 'CHASSIS_MOBILITY_STATUS_2', 'source_id': '82'}))


if __name__ == '__main__':
    unittest.main()
