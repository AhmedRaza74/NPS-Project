#!/usr/bin/env python3
"""Measure policy request to verified flow-table state."""

import argparse
import csv
import shutil
import statistics
import subprocess
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
SWITCHES = ('s1', 's2', 's3')
PAIRS = (
    ('00:00:00:00:00:01', '00:00:00:00:00:08'),
    ('00:00:00:00:00:08', '00:00:00:00:00:01'),
)


def dump(switch):
    return subprocess.check_output(
        ['ovs-ofctl', '-O', 'OpenFlow13', 'dump-flows', switch],
        text=True, stderr=subprocess.STDOUT, timeout=2
    )


def policy_state(text, blocked):
    rules = [
        line for line in text.splitlines()
        if 'cookie=0xa108,' in line and 'priority=100,' in line
    ]
    if not blocked:
        return len(rules) == 0
    return len(rules) == 2 and all(
        any(
            'dl_src=' + src in line
            and 'dl_dst=' + dst in line
            and 'actions=drop' in line
            for line in rules
        )
        for src, dst in PAIRS
    )


def change_policy(value, label, output_dir):
    start = time.perf_counter()
    (BASE / 'policy.txt').write_text(value + '\n')
    blocked = value == 'block'

    while time.perf_counter() - start < 5:
        tables = {s: dump(s) for s in SWITCHES}
        if all(policy_state(t, blocked) for t in tables.values()):
            elapsed = (time.perf_counter() - start) * 1000
            for switch, text in tables.items():
                (output_dir / (label + '_' + switch + '.txt')).write_text(text)
            return elapsed
        time.sleep(0.01)

    raise RuntimeError('Policy state not confirmed within 5 seconds')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--controller', choices=('reactive', 'proactive'),
                        default='reactive', help='Controller currently running (default: reactive)')
    args = parser.parse_args(argv)
    log_path = BASE / (args.controller + '_logs.csv')
    if not log_path.is_file():
        parser.error('Controller log not found: {}; start the selected controller first'.format(log_path))
    prefix = 'proactive_' if args.controller == 'proactive' else ''
    output_dir = BASE / 'results' / (
        prefix + 'policy_timing_' + datetime.now().strftime('%Y%m%d_%H%M%S')
    )
    output_dir.mkdir(parents=True)
    rows = []

    try:
        # Establish an allowed starting state; exclude from measurements.
        change_policy('allow', 'initial', output_dir)
        time.sleep(0.3)

        for trial in range(1, 4):
            for policy in ('block', 'allow'):
                label = 'trial{}_{}'.format(trial, policy)
                elapsed = change_policy(policy, label, output_dir)
                rows.append([trial, policy, round(elapsed, 3)])
                print('{}: {:.3f} ms'.format(label, elapsed), flush=True)
                time.sleep(0.3)
    finally:
        # Restore allowed policy even if a measurement fails.
        (BASE / 'policy.txt').write_text('allow\n')
        with (output_dir / 'policy_timing.csv').open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['trial', 'policy', 'request_to_verified_state_ms'])
            writer.writerows(rows)
        shutil.copy2(log_path, output_dir / log_path.name)

    for policy in ('block', 'allow'):
        values = [r[2] for r in rows if r[1] == policy]
        if values:
            print('{} average: {:.3f} ms'.format(
                policy, statistics.mean(values)
            ))

    print('Saved results:', output_dir)


if __name__ == '__main__':
    main()
