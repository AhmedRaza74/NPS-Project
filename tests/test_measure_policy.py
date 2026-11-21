from contextlib import redirect_stdout
import csv
import io
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class PolicyMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.base = Path(self.temp)
        self.script = self.base / 'measure_policy.py'
        source = Path(__file__).resolve().parents[1] / 'measure_policy.py'
        self.script.write_text(source.read_text())
        self.policy = self.base / 'policy.txt'
        self.policy.write_text('allow\n')
        (self.base / 'reactive_logs.csv').write_text('reactive evidence\n')
        (self.base / 'proactive_logs.csv').write_text('proactive evidence\n')
        self.dump = self.enterContext(patch('subprocess.check_output', side_effect=self.tables))
        self.enterContext(patch('time.sleep'))
        self.enterContext(redirect_stdout(io.StringIO()))

    def tables(self, command, **kwargs):
        self.assertEqual(command[:4], ['ovs-ofctl', '-O', 'OpenFlow13', 'dump-flows'])
        self.assertIn(command[4], ('s1', 's2', 's3'))
        if self.policy.read_text().strip() == 'allow':
            return 'cookie=0x0, priority=10,dl_dst=00:00:00:00:00:08 actions=output:5\n'
        return (
            'cookie=0xa108, priority=100,dl_src=00:00:00:00:00:01,'
            'dl_dst=00:00:00:00:00:08 actions=drop\n'
            'cookie=0xa108, priority=100,dl_src=00:00:00:00:00:08,'
            'dl_dst=00:00:00:00:00:01 actions=drop\n'
        )

    def load(self):
        namespace = runpy.run_path(str(self.script), run_name='measure_policy_test')
        self.assertTrue(callable(namespace.get('main')), 'Import-safe measurement main is missing')
        return namespace

    def test_import_does_not_change_policy_or_create_results(self):
        runpy.run_path(str(self.script), run_name='measure_policy_test')
        self.assertFalse((self.base / 'results').exists(), 'Import ran the experiment')
        self.dump.assert_not_called()
        self.assertEqual(self.policy.read_text(), 'allow\n')

    def test_default_reactive_measurement_keeps_existing_output_convention(self):
        self.load()['main']([])
        output, = (self.base / 'results').iterdir()
        self.assertTrue(output.name.startswith('policy_timing_'))
        self.assertEqual((output / 'reactive_logs.csv').read_text(), 'reactive evidence\n')
        self.assertFalse((output / 'proactive_logs.csv').exists())
        self.assert_measurements(output)

    def test_proactive_measurement_copies_proactive_log_and_separates_results(self):
        self.load()['main'](['--controller', 'proactive'])
        output, = (self.base / 'results').iterdir()
        self.assertTrue(output.name.startswith('proactive_policy_timing_'))
        self.assertEqual((output / 'proactive_logs.csv').read_text(), 'proactive evidence\n')
        self.assertFalse((output / 'reactive_logs.csv').exists())
        self.assert_measurements(output)

    def assert_measurements(self, output):
        with (output / 'policy_timing.csv').open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row['policy'] for row in rows], ['block', 'allow'] * 3)
        self.assertTrue(all(float(row['request_to_verified_state_ms']) >= 0 for row in rows))
        self.assertEqual(len(list(output.glob('*.txt'))), 21)
        self.assertEqual(self.policy.read_text(), 'allow\n')

    def test_failed_measurement_restores_allow_and_saves_partial_results(self):
        main = self.load()['main']
        real_dump = self.tables

        def fail_when_blocked(command, **kwargs):
            if self.policy.read_text().strip() == 'block':
                raise subprocess.CalledProcessError(1, command, 'switch unavailable')
            return real_dump(command, **kwargs)

        self.dump.side_effect = fail_when_blocked
        with self.assertRaises(subprocess.CalledProcessError):
            main(['--controller', 'proactive'])
        self.assertEqual(self.policy.read_text(), 'allow\n')
        output, = (self.base / 'results').iterdir()
        self.assertTrue((output / 'policy_timing.csv').exists())


if __name__ == '__main__':
    unittest.main()
