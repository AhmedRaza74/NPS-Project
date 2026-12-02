import importlib.util
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'dashboard.py'
spec = importlib.util.spec_from_file_location('dashboard', SOURCE)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

PING = """PING 10.0.0.8 (10.0.0.8) 56(84) bytes of data.
64 bytes from 10.0.0.8: icmp_seq=1 ttl=64 time=58.1 ms
64 bytes from 10.0.0.8: icmp_seq=2 ttl=64 time=0.329 ms
64 bytes from 10.0.0.8: icmp_seq=3 ttl=64 time=0.071 ms

--- 10.0.0.8 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 2003ms
"""

BLOCKED = """PING 10.0.0.8 (10.0.0.8) 56(84) bytes of data.

--- 10.0.0.8 ping statistics ---
3 packets transmitted, 0 received, 100% packet loss, time 2043ms
"""

HEADER = ('timestamp_utc,event,switch_id,source_mac,destination_mac,'
          'in_port,action,packet_in_count,flow_mod_count\n')


class ParserTests(unittest.TestCase):
    def test_ping_rtts_and_summary(self):
        result = dashboard.parse_ping(PING)
        self.assertEqual(result['rtts'], [58.1, 0.329, 0.071])
        self.assertEqual((result['transmitted'], result['received'], result['loss']), (3, 3, 0.0))

    def test_blocked_ping_has_no_replies(self):
        result = dashboard.parse_ping(BLOCKED)
        self.assertEqual(result['rtts'], [])
        self.assertEqual(result['loss'], 100.0)

    def test_pingall_summary(self):
        result = dashboard.parse_pingall('*** Results: 0% dropped (132/132 received)')
        self.assertEqual(result, {'dropped': 0.0, 'received': 132, 'total': 132})

    def test_missing_inputs(self):
        self.assertIsNone(dashboard.parse_ping(None))
        self.assertIsNone(dashboard.parse_pingall(''))


class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.results = Path(temp.name)
        patcher = patch.object(dashboard, 'RESULTS', self.results)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assertScriptsParse(self, page):
        """The page JavaScript must at least parse; uses Node.js when it is installed."""
        node = shutil.which('node')
        if not node:
            return
        script = re.findall(r'<script>(.*?)</script>', page, re.S)[-1]
        path = self.results / 'page.js'
        path.write_text(script, encoding='utf-8')
        result = subprocess.run([node, '--check', str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def make_trial(self, controller, before, after):
        folder = self.results / 'linux_{}_trial01'.format(controller)
        folder.mkdir()
        (folder / 'ping.txt').write_text(PING)
        (folder / 'log_before_ping.csv').write_text(HEADER + 'x,FLOW_MOD_SENT,1,,,,A,{},{}\n'.format(*before))
        (folder / 'log_after_ping.csv').write_text(HEADER + 'x,FLOW_MOD_SENT,1,,,,A,{},{}\n'.format(*after))
        (folder / 'h1_h8_blocked.txt').write_text(BLOCKED)
        (folder / 'h2_h8_control.txt').write_text(PING)
        for switch in dashboard.SWITCHES:
            (folder / '{}_startup.txt'.format(switch)).write_text(
                'OFPST_FLOW reply\n cookie=0x0, priority=0 actions=CONTROLLER:65535\n')
            (folder / '{}_blocked.txt'.format(switch)).write_text(
                ' cookie=0xa108, priority=100 actions=drop\n'
                ' cookie=0xa108, priority=100 actions=drop\n'
                ' cookie=0x0, priority=0 actions=CONTROLLER:65535\n')
        return folder

    def test_trial_counts_and_policy(self):
        trial = dashboard.load_trial('reactive', self.make_trial('reactive', (0, 3), (7, 7)))
        self.assertEqual(trial['startup_flow_mods'], 3)
        self.assertEqual((trial['ping_packet_in'], trial['ping_flow_mod']), (7, 4))
        self.assertEqual(trial['startup_rules'], 1)
        self.assertEqual(trial['blocked_policy_rules'], [2, 2, 2])
        self.assertIsNone(trial['restored_policy_rules'])
        self.assertTrue(trial['policy_tests']['h1_h8_blocked']['passed'])
        self.assertTrue(trial['policy_tests']['h2_h8_control']['passed'])
        self.assertIsNone(trial['policy_tests']['h8_h1_restored'])

    def test_restored_state_falls_back_to_measure_policy_snapshots(self):
        self.make_trial('reactive', (0, 3), (7, 7))
        timing = self.results / 'policy_timing_20260101_000000'
        timing.mkdir()
        (timing / 'policy_timing.csv').write_text(
            'trial,policy,request_to_verified_state_ms\n1,block,90.0\n1,allow,110.0\n')
        for switch in dashboard.SWITCHES:
            (timing / 'trial1_allow_{}.txt'.format(switch)).write_text(
                ' cookie=0x0, priority=10,dl_dst=00:00:00:00:00:08 actions=output:5\n')
        trial = dashboard.load_all()['reactive']['trials'][0]
        self.assertEqual(trial['restored_policy_rules'], [0, 0, 0])
        self.assertIn('policy_timing_20260101_000000', trial['restored_source'])
        self.assertIn('restored:s1', trial['tables'])

    def test_html_is_generated_from_results(self):
        self.make_trial('reactive', (0, 3), (7, 7))
        self.make_trial('proactive', (0, 48), (0, 48))
        timing = self.results / 'proactive_policy_timing_20260101_000000'
        timing.mkdir()
        (timing / 'policy_timing.csv').write_text(
            'trial,policy,request_to_verified_state_ms\n1,block,100.0\n1,allow,120.0\n')
        data = dashboard.load_all()
        summary = {c: dashboard.summarize(data[c]) for c in dashboard.CONTROLLERS}
        self.assertEqual(summary['proactive']['ping_packet_in'], 0)
        self.assertEqual(summary['proactive']['block_avg'], 100.0)
        self.assertIsNone(summary['reactive']['block_avg'])
        page = dashboard.build_html(data, summary)
        self.assertIn('Reactive vs Proactive Flow Installation', page)
        self.assertIn('id="walk"', page)
        self.assertIn('id="w-layer"', page)
        for control in ('w-rules', 'w-radd', 'w-l12-down', 'w-l23-down', 'w-src', 'w-dst'):
            self.assertIn('id="{}"'.format(control), page)
        self.assertScriptsParse(page)
        measured = dashboard.walk_measured(data, summary)
        self.assertEqual(measured['reactive|allow|h1-h8|first']['v'], '58.1 ms')
        self.assertEqual(measured['reactive|block|h1-h8|next']['v'], '100% loss')
        self.assertEqual(measured['proactive|block|h2-h8|next']['v'], '0% loss')
        self.assertIn('58.1 ms', page)
        self.assertNotIn('<script src', page)


if __name__ == '__main__':
    unittest.main()
