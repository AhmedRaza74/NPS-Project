import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.ryu_doubles import datapath, ryu_modules

with patch.dict('sys.modules', ryu_modules()):
    import reactive_controller
    try:
        import proactive_controller
    except ModuleNotFoundError as exc:
        if exc.name != 'proactive_controller':
            raise
        proactive_controller = None


def mac(number):
    return '00:00:00:00:00:{:02x}'.format(number)


def event(switch):
    return SimpleNamespace(msg=SimpleNamespace(datapath=switch))


def active_flows(switch):
    flows = {}
    for message in switch.messages:
        key = (message.cookie, message.priority, tuple(sorted(message.match.items())))
        if message.command == switch.ofproto.OFPFC_DELETE_STRICT:
            flows.pop(key, None)
        else:
            flows[key] = message
    return list(flows.values())


def actions_for(switch, source, destination):
    matching = [flow for flow in active_flows(switch)
                if all({'eth_src': source, 'eth_dst': destination}.get(key) == value
                       for key, value in flow.match.items())]
    winner = max(matching, key=lambda flow: flow.priority)
    return [action.port for instruction in winner.instructions
            for action in instruction.actions]


class ProactiveControllerTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(proactive_controller, 'Proactive controller is missing')
        self.temp = self.enterContext(TemporaryDirectory())
        self.base = Path(self.temp)
        self.policy = self.base / 'policy.txt'
        self.policy.write_text('allow\n')
        self.enterContext(patch.object(reactive_controller, '__file__',
                                      str(self.base / 'reactive_controller.py')))
        self.controller = proactive_controller.ProactiveController()
        self.addCleanup(self.controller.close)

    def connect(self, switch_id):
        switch = datapath(switch_id)
        self.controller.switch_connected(event(switch))
        return switch

    def test_all_132_directed_host_routes_reach_the_correct_port(self):
        switches = {number: self.connect(number) for number in (1, 2, 3)}
        hosts = ((1, 1), (1, 2), (1, 3), (1, 4),
                 (2, 1), (2, 2), (2, 3), (2, 4),
                 (3, 1), (3, 2), (3, 3), (3, 4))
        links = {(1, 5): 2, (2, 5): 1, (2, 6): 3, (3, 5): 2}
        for source, start in enumerate(hosts, 1):
            for destination, endpoint in enumerate(hosts, 1):
                if source == destination:
                    continue
                with self.subTest(source=source, destination=destination):
                    current = start[0]
                    for _ in range(3):
                        ports = actions_for(switches[current], mac(source), mac(destination))
                        self.assertEqual(len(ports), 1)
                        hop = (current, ports[0])
                        if hop not in links:
                            self.assertEqual(hop, endpoint)
                            break
                        current = links[hop]
                    else:
                        self.fail('Forwarding loop or route longer than topology')

    def test_broadcast_floods_and_unknown_unicast_drops_on_each_switch(self):
        for number in (1, 2, 3):
            switch = self.connect(number)
            self.assertEqual(actions_for(switch, mac(1), 'ff:ff:ff:ff:ff:ff'),
                             [switch.ofproto.OFPP_FLOOD])
            self.assertEqual(actions_for(switch, mac(1), mac(99)), [])
            self.assertEqual(len([f for f in active_flows(switch)
                                  if f.priority == 10]), 12)

    def test_packet_in_is_logged_without_learning_or_sending_messages(self):
        switch = self.connect(1)
        count = len(switch.messages)
        self.controller.packet_received(SimpleNamespace(msg=SimpleNamespace(
            datapath=switch, match={'in_port': 1}, data=b'')))
        self.assertEqual(self.controller.packet_in_count, 1)
        self.assertEqual(len(switch.messages), count)
        self.assertEqual(self.controller.mac_tables, {})
        log = (self.base / 'proactive_logs.csv').read_text()
        self.assertIn('UNEXPECTED_PACKET_DROP', log)

    def test_live_policy_drops_both_directions_and_unblocks_exact_policy_rules(self):
        for number in (1, 2, 3):
            switch = self.connect(number)
            before = len(active_flows(switch))
            self.controller.apply_policy(switch, True)
            self.assertEqual(actions_for(switch, mac(1), mac(8)), [])
            self.assertEqual(actions_for(switch, mac(8), mac(1)), [])
            self.assertTrue(actions_for(switch, mac(2), mac(8)))
            self.controller.apply_policy(switch, False)
            self.assertEqual(len(active_flows(switch)), before)
            self.assertTrue(actions_for(switch, mac(1), mac(8)))
            self.assertTrue(actions_for(switch, mac(8), mac(1)))
            for message in switch.messages[-2:]:
                self.assertEqual(message.cookie, 0xa108)
                self.assertEqual(message.cookie_mask, 0xffffffffffffffff)

    def poll_once(self):
        with patch.object(reactive_controller.hub, 'sleep',
                          create=True, side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                self.controller.watch_policy()

    def test_policy_file_changes_update_all_connected_switches(self):
        switches = [self.connect(number) for number in (1, 2, 3)]
        self.policy.write_text('block\n')
        self.poll_once()
        for switch in switches:
            self.assertEqual(actions_for(switch, mac(1), mac(8)), [])
        self.policy.write_text('allow\n')
        self.poll_once()
        for switch in switches:
            self.assertTrue(actions_for(switch, mac(1), mac(8)))

    def test_invalid_live_policy_keeps_previous_blocked_state(self):
        switch = self.connect(1)
        self.policy.write_text('block\n')
        self.poll_once()
        count = len(switch.messages)
        self.policy.write_text('invalid\n')
        with self.assertLogs('ProactiveController', level='WARNING'):
            self.poll_once()
        self.assertTrue(self.controller.blocked)
        self.assertEqual(len(switch.messages), count)
        self.assertEqual(actions_for(switch, mac(1), mac(8)), [])

    def test_startup_block_precedes_forwarding_rules(self):
        self.controller.close()
        self.policy.write_text('block\n')
        self.controller = proactive_controller.ProactiveController()
        self.addCleanup(self.controller.close)
        switch = self.connect(1)
        self.assertEqual(actions_for(switch, mac(1), mac(8)), [])
        policy_index = next(i for i, m in enumerate(switch.messages) if m.priority == 100)
        forwarding_index = next(i for i, m in enumerate(switch.messages) if m.priority == 10)
        self.assertLess(policy_index, forwarding_index)

    def test_invalid_or_missing_startup_policy_starts_blocked(self):
        for value in ('invalid', None):
            self.controller.close()
            if value is None:
                self.policy.unlink()
            else:
                self.policy.write_text(value)
            with self.assertLogs('ProactiveController', level='WARNING'):
                self.controller = proactive_controller.ProactiveController()
            self.addCleanup(self.controller.close)
            self.assertTrue(self.controller.blocked)

    def test_dead_connection_is_removed_without_removing_a_replacement(self):
        old = self.connect(1)
        new = self.connect(1)
        self.controller.switch_disconnected(SimpleNamespace(datapath=old, state='dead'))
        self.assertIs(self.controller.datapaths[1], new)
        self.controller.switch_disconnected(SimpleNamespace(datapath=new, state='dead'))
        self.assertNotIn(1, self.controller.datapaths)

    def test_unknown_switch_gets_no_forwarding(self):
        with self.assertLogs('ProactiveController', level='ERROR'):
            switch = self.connect(4)
        self.assertNotIn(4, self.controller.datapaths)
        self.assertTrue(all(not m.instructions or
                            all(not i.actions for i in m.instructions)
                            for m in switch.messages))

    def test_proactive_logging_preserves_reactive_log(self):
        self.assertTrue((self.base / 'proactive_logs.csv').exists())
        self.assertFalse((self.base / 'reactive_logs.csv').exists())
        self.connect(1)
        with (self.base / 'proactive_logs.csv').open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(int(rows[-1]['flow_mod_count']), len(rows))
        self.assertTrue(all(row['event'] == 'FLOW_MOD_SENT' for row in rows))

    def test_reactive_log_default_is_unchanged(self):
        reactive = reactive_controller.ReactiveController()
        self.addCleanup(reactive.close)
        self.assertTrue((self.base / 'reactive_logs.csv').exists())


if __name__ == '__main__':
    unittest.main()
