#!/usr/bin/env python3
"""Results dashboard for the reactive vs proactive experiments.

Reads the saved evidence in results/ and either writes an offline HTML page
(default: dashboard.html) or prints the same summary in the terminal.

    python3 dashboard.py              # write dashboard.html
    python3 dashboard.py --terminal   # print tables in the terminal

Uses only the standard library (Python 3.8+); the page needs no internet.
"""

import argparse
import csv
import html
import json
import math
import re
import statistics
from pathlib import Path

BASE = Path(__file__).resolve().parent
RESULTS = BASE / 'results'
CONTROLLERS = ('reactive', 'proactive')
LABEL = {'reactive': 'Reactive', 'proactive': 'Proactive'}
SWITCHES = ('s1', 's2', 's3')
STAGES = ('startup', 'blocked', 'restored')
POLICY_COOKIE = 'cookie=0xa108'

# (file stem, description, expected loss %)
POLICY_TESTS = (
    ('h1_h8_blocked', 'h1 → h8 while blocked', 100),
    ('h8_h1_blocked', 'h8 → h1 while blocked', 100),
    ('h2_h8_control', 'h2 → h8 while blocked (control)', 0),
    ('h1_h8_restored', 'h1 → h8 after allow', 0),
    ('h8_h1_restored', 'h8 → h1 after allow', 0),
)


# ---------------------------------------------------------------- parsing

def read_text(path):
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


def parse_ping(text):
    """Return per-reply RTTs and the transmitted/received/loss summary."""
    if not text:
        return None
    rtts = [float(m.group(2)) for m in
            re.finditer(r'icmp_seq=(\d+)\s+ttl=\d+\s+time=([\d.]+)\s*ms', text)]
    summary = re.search(
        r'(\d+) packets transmitted, (\d+) received.*?([\d.]+)% packet loss', text)
    if not summary:
        return None
    return {
        'rtts': rtts,
        'transmitted': int(summary.group(1)),
        'received': int(summary.group(2)),
        'loss': float(summary.group(3)),
    }


def parse_pingall(text):
    if not text:
        return None
    m = re.search(r'Results:\s*([\d.]+)% dropped \((\d+)/(\d+) received\)', text)
    if not m:
        return None
    return {'dropped': float(m.group(1)), 'received': int(m.group(2)),
            'total': int(m.group(3))}


def last_counts(path):
    """Cumulative (packet_in_count, flow_mod_count) from a controller CSV."""
    text = read_text(path)
    if not text:
        return None
    rows = [r for r in csv.reader(text.splitlines()) if r]
    if len(rows) < 2:
        return (0, 0)
    try:
        return (int(rows[-1][-2]), int(rows[-1][-1]))
    except (ValueError, IndexError):
        return None


def flow_lines(text):
    return [l.strip() for l in (text or '').splitlines() if 'cookie=' in l]


def parse_timing(path):
    text = read_text(path)
    if not text:
        return None
    out = {'block': [], 'allow': []}
    for row in csv.DictReader(text.splitlines()):
        try:
            out[row['policy']].append(float(row['request_to_verified_state_ms']))
        except (KeyError, ValueError):
            continue
    return out


def latest_timing(controller):
    pattern = ('proactive_policy_timing_*' if controller == 'proactive'
               else 'policy_timing_*')
    dirs = sorted(d for d in RESULTS.glob(pattern)
                  if (d / 'policy_timing.csv').is_file())
    if not dirs:
        return None, None
    return dirs[-1].name, parse_timing(dirs[-1] / 'policy_timing.csv')


def load_trial(controller, folder):
    trial = {'name': folder.name, 'controller': controller}
    trial['ping'] = parse_ping(read_text(folder / 'ping.txt'))
    trial['pingall'] = parse_pingall(read_text(folder / 'pingall.txt'))
    before = last_counts(folder / 'log_before_ping.csv')
    after = last_counts(folder / 'log_after_ping.csv')
    trial['startup_flow_mods'] = before[1] if before else None
    if before and after:
        trial['ping_packet_in'] = after[0] - before[0]
        trial['ping_flow_mod'] = after[1] - before[1]
    else:
        trial['ping_packet_in'] = trial['ping_flow_mod'] = None

    tables = {}
    for stage in STAGES:
        for switch in SWITCHES:
            text = read_text(folder / '{}_{}.txt'.format(switch, stage))
            if text is not None:
                tables['{}:{}'.format(stage, switch)] = flow_lines(text)
    trial['tables'] = tables
    startup = [len(tables[k]) for k in tables if k.startswith('startup:')]
    trial['startup_rules'] = startup[0] if startup and len(set(startup)) == 1 else (
        startup or None)

    def policy_rules(stage):
        counts = [sum(POLICY_COOKIE in l for l in tables[k])
                  for k in tables if k.startswith(stage + ':')]
        return counts or None

    trial['blocked_policy_rules'] = policy_rules('blocked')
    trial['restored_policy_rules'] = policy_rules('restored')

    tests = {}
    for stem, _, expected in POLICY_TESTS:
        result = parse_ping(read_text(folder / (stem + '.txt')))
        if result is None:
            tests[stem] = None
        else:
            tests[stem] = {'loss': result['loss'],
                           'passed': result['loss'] == expected}
    trial['policy_tests'] = tests
    trial['notes'] = (read_text(folder / 'notes.txt') or '').strip()
    return trial


def load_all():
    data = {}
    for controller in CONTROLLERS:
        trials = [load_trial(controller, d) for d in
                  sorted(RESULTS.glob('linux_{}_trial*'.format(controller)))
                  if d.is_dir()]
        timing_dir, timing = latest_timing(controller)
        if timing_dir and trials:
            fill_restored_from_timing(trials[-1], RESULTS / timing_dir)
        data[controller] = {'trials': trials, 'timing_dir': timing_dir,
                            'timing': timing}
    return data


def fill_restored_from_timing(trial, timing_dir):
    """Use measure_policy.py's last 'allow' snapshots when no restored dump was saved.

    measure_policy.py verifies and saves all three flow tables after every
    allow, so its final snapshot is real evidence of the post-allow state.
    """
    if trial['restored_policy_rules'] is not None:
        return
    allows = sorted(timing_dir.glob('trial*_allow_s1.txt'))
    if not allows:
        return
    prefix = allows[-1].name[:-len('s1.txt')]
    counts = []
    for switch in SWITCHES:
        text = read_text(timing_dir / (prefix + switch + '.txt'))
        if text is None:
            return
        lines = flow_lines(text)
        trial['tables']['restored:' + switch] = lines
        counts.append(sum(POLICY_COOKIE in l for l in lines))
    trial['restored_policy_rules'] = counts
    trial['restored_source'] = '{}/{}s1-s3.txt'.format(timing_dir.name, prefix)


# ------------------------------------------------------------- summaries

def mean(values):
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def summarize(entry):
    trials = entry['trials']
    pings = [t['ping'] for t in trials if t['ping'] and t['ping']['rtts']]
    s = {
        'trials': len(trials),
        'first_rtt': mean([p['rtts'][0] for p in pings]),
        'later_rtt': mean([statistics.mean(p['rtts'][1:])
                           for p in pings if len(p['rtts']) > 1]),
        'loss': mean([p['loss'] for p in pings]),
        'ping_packet_in': mean([t['ping_packet_in'] for t in trials]),
        'ping_flow_mod': mean([t['ping_flow_mod'] for t in trials]),
        'startup_flow_mods': mean([t['startup_flow_mods'] for t in trials]),
        'startup_rules': next((t['startup_rules'] for t in trials
                               if isinstance(t['startup_rules'], int)), None),
    }
    pingalls = [t['pingall'] for t in trials if t['pingall']]
    s['pingall'] = pingalls[-1] if pingalls else None
    timing = entry['timing'] or {}
    s['block_avg'] = mean(timing.get('block', []))
    s['allow_avg'] = mean(timing.get('allow', []))
    return s


def fmt(value, unit='', digits=3):
    if value is None:
        return '—'
    if isinstance(value, float):
        if value.is_integer() and digits <= 1:
            text = str(int(value))
        else:
            text = '{:.{}f}'.format(value, digits).rstrip('0').rstrip('.')
    else:
        text = str(value)
    return text + (' ' + unit if unit else '')


def comparison_rows(summary):
    r, p = summary['reactive'], summary['proactive']

    def pingall(s):
        pa = s['pingall']
        return ('{:g}% dropped ({}/{})'.format(pa['dropped'], pa['received'], pa['total'])
                if pa else '—')

    return [
        ('Flow entries per switch at startup', fmt(r['startup_rules']), fmt(p['startup_rules'])),
        ('Startup Flow-Mod messages', fmt(r['startup_flow_mods'], digits=1), fmt(p['startup_flow_mods'], digits=1)),
        ('First ping RTT (h1 → h8)', fmt(r['first_rtt'], 'ms'), fmt(p['first_rtt'], 'ms')),
        ('Mean RTT, later replies', fmt(r['later_rtt'], 'ms'), fmt(p['later_rtt'], 'ms')),
        ('Ping loss', fmt(r['loss'], '%', 1), fmt(p['loss'], '%', 1)),
        ('Packet-In during the ping', fmt(r['ping_packet_in'], digits=1), fmt(p['ping_packet_in'], digits=1)),
        ('Flow-Mod during the ping', fmt(r['ping_flow_mod'], digits=1), fmt(p['ping_flow_mod'], digits=1)),
        ('pingall', pingall(r), pingall(p)),
        ('Policy block time (avg)', fmt(r['block_avg'], 'ms', 1), fmt(p['block_avg'], 'ms', 1)),
        ('Policy allow time (avg)', fmt(r['allow_avg'], 'ms', 1), fmt(p['allow_avg'], 'ms', 1)),
    ]


def policy_test_rows(data):
    rows = []
    for stem, description, expected in POLICY_TESTS:
        cells = []
        for controller in CONTROLLERS:
            results = [t['policy_tests'].get(stem) for t in data[controller]['trials']]
            results = [x for x in results if x is not None]
            if not results:
                cells.append(('missing', 'not captured'))
            elif all(x['passed'] for x in results):
                cells.append(('pass', '{:g}% loss'.format(results[-1]['loss'])))
            else:
                cells.append(('fail', '{:g}% loss'.format(results[-1]['loss'])))
        rows.append((description, '{}% loss'.format(expected), cells))
    return rows


# -------------------------------------------------------------- terminal

ASCII = str.maketrans({'→': '->', '↔': '<->', '—': '-', '·': '-'})


def say(text=''):
    # Windows and SSH consoles may not be UTF-8; keep terminal output ASCII.
    print(str(text).translate(ASCII).encode('ascii', 'replace').decode('ascii'))


def print_table(headers, rows):
    headers = [str(h).translate(ASCII) for h in headers]
    rows = [[str(x).translate(ASCII) for x in row] for row in rows]
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = '  '.join('{:<%d}' % w for w in widths)
    say(line.format(*headers))
    say('  '.join('-' * w for w in widths))
    for row in rows:
        say(line.format(*row))


def terminal(data, summary):
    say('\nReactive vs Proactive Flow Installation — results\n')
    say('Trials: reactive {}, proactive {}\n'.format(
        summary['reactive']['trials'], summary['proactive']['trials']))
    print_table(('Metric', 'Reactive', 'Proactive'), comparison_rows(summary))
    say('\nPolicy tests (rules-based modification)\n')
    print_table(('Test', 'Expected', 'Reactive', 'Proactive'),
                [(d, e, c[0][1] + ' ' + c[0][0].upper(), c[1][1] + ' ' + c[1][0].upper())
                 for d, e, c in policy_test_rows(data)])
    for controller in CONTROLLERS:
        timing = data[controller]['timing']
        if timing:
            say('\n{} policy timing ({}):'.format(LABEL[controller], data[controller]['timing_dir']))
            say('  block: ' + ', '.join('{:.1f}'.format(v) for v in timing['block']) + ' ms')
            say('  allow: ' + ', '.join('{:.1f}'.format(v) for v in timing['allow']) + ' ms')
        for trial in data[controller]['trials']:
            if trial['notes']:
                say('\nNote ({}): {}'.format(trial['name'], trial['notes']))
    say()


# ------------------------------------------------------------------ svg

def esc(value):
    return html.escape(str(value), quote=True)


def bar_path(x, y, w, h, r=4):
    """Bar anchored at the baseline with a rounded top (data end)."""
    if h <= 0:
        return ''
    r = min(r, w / 2, h)
    return ('M{x},{b} V{yr} Q{x},{y} {xr},{y} H{xw_r} Q{xw},{y} {xw},{yr} V{b} Z'
            .format(x=x, b=y + h, y=y, yr=y + r, xr=x + r, xw=x + w, xw_r=x + w - r))


def rtt_chart(data):
    series = {}
    for controller in CONTROLLERS:
        pings = [t['ping'] for t in data[controller]['trials'] if t['ping'] and t['ping']['rtts']]
        if pings:
            series[controller] = pings[0]['rtts']
    if not series:
        return '<p class="empty">No ping data yet.</p>'
    W, H, L, R, T, B = 680, 300, 56, 96, 16, 40
    n = max(len(v) for v in series.values())
    values = [v for s in series.values() for v in s if v > 0]
    lo = 10 ** math.floor(math.log10(min(values)))
    hi = 10 ** math.ceil(math.log10(max(values)))

    def sx(i):
        return L + (W - L - R) * (i / max(n - 1, 1))

    def sy(v):
        return T + (H - T - B) * (1 - (math.log10(v) - math.log10(lo)) /
                                  (math.log10(hi) - math.log10(lo)))

    out = ['<svg viewBox="0 0 {} {}" role="img" aria-label="RTT per ping, log scale">'.format(W, H)]
    tick = lo
    while tick <= hi * 1.0001:
        y = sy(tick)
        out.append('<line class="grid" x1="{}" x2="{}" y1="{:.1f}" y2="{:.1f}"/>'.format(L, W - R, y, y))
        out.append('<text class="axis" x="{}" y="{:.1f}" text-anchor="end" dy="4">{:g}</text>'.format(L - 8, y, tick))
        tick *= 10
    for i in range(n):
        out.append('<text class="axis" x="{:.1f}" y="{}" text-anchor="middle">{}</text>'.format(sx(i), H - B + 18, i + 1))
    out.append('<text class="axis" x="{}" y="{}" text-anchor="middle">ICMP sequence number</text>'.format((L + W - R) / 2, H - 4))
    out.append('<text class="axis" x="12" y="{}" transform="rotate(-90 12 {})" text-anchor="middle">RTT (ms, log scale)</text>'.format((T + H - B) / 2, (T + H - B) / 2))
    for controller, rtts in series.items():
        pts = ' '.join('{:.1f},{:.1f}'.format(sx(i), sy(v)) for i, v in enumerate(rtts) if v > 0)
        out.append('<polyline class="line s-{}" points="{}"/>'.format(controller, pts))
        for i, v in enumerate(rtts):
            out.append('<circle class="dot s-{}" cx="{:.1f}" cy="{:.1f}" r="4"/>'.format(controller, sx(i), sy(v)))
        out.append('<text class="direct" x="{:.1f}" y="{:.1f}" dy="4">{}</text>'.format(
            sx(len(rtts) - 1) + 10, sy(rtts[-1]) + (-8 if controller == 'reactive' else 8), LABEL[controller]))
        out.append('<text class="value" x="{:.1f}" y="{:.1f}" dx="8" dy="-8">{:g} ms</text>'.format(
            sx(0), sy(rtts[0]), rtts[0]))
    step = (W - L - R) / max(n - 1, 1)
    for i in range(n):
        tip = 'Ping {}: '.format(i + 1) + ' · '.join(
            '{} {:g} ms'.format(LABEL[c], s[i]) for c, s in series.items() if i < len(s))
        out.append('<rect class="hit" x="{:.1f}" y="{}" width="{:.1f}" height="{}" data-tip="{}" data-x="{:.1f}"/>'.format(
            sx(i) - step / 2, T, step, H - T - B, esc(tip), sx(i)))
    out.append('<line class="crosshair" x1="0" x2="0" y1="{}" y2="{}"/>'.format(T, H - B))
    out.append('</svg>')
    return ''.join(out)


def grouped_bars(groups, unit='', aria=''):
    """groups: list of (label, {controller: value})."""
    W, H, L, R, T, B = 680, 280, 48, 16, 24, 44
    values = [v for _, vals in groups for v in vals.values() if v is not None]
    if not values:
        return '<p class="empty">No data yet.</p>'
    top = max(values) * 1.15 or 1
    nice = 10 ** math.floor(math.log10(top))
    top = math.ceil(top / nice) * nice
    gw = (W - L - R) / len(groups)
    bw = min(36, gw / 3)

    def sy(v):
        return T + (H - T - B) * (1 - v / top)

    out = ['<svg viewBox="0 0 {} {}" role="img" aria-label="{}">'.format(W, H, esc(aria))]
    for k in range(5):
        v = top * k / 4
        y = sy(v)
        out.append('<line class="{}" x1="{}" x2="{}" y1="{:.1f}" y2="{:.1f}"/>'.format(
            'baseline' if k == 0 else 'grid', L, W - R, y, y))
        out.append('<text class="axis" x="{}" y="{:.1f}" text-anchor="end" dy="4">{:g}</text>'.format(L - 8, y, round(v, 2)))
    for gi, (label, vals) in enumerate(groups):
        cx = L + gw * gi + gw / 2
        out.append('<text class="axis" x="{:.1f}" y="{}" text-anchor="middle">{}</text>'.format(cx, H - B + 18, esc(label)))
        for ci, controller in enumerate(CONTROLLERS):
            v = vals.get(controller)
            if v is None:
                continue
            x = cx - bw - 1 + ci * (bw + 2)
            y = sy(v)
            path = bar_path(x, y, bw, sy(0) - y)
            tip = '{} · {}: {:g}{}'.format(label, LABEL[controller], round(v, 3), (' ' + unit) if unit else '')
            if path:
                out.append('<path class="bar s-{}" d="{}"/>'.format(controller, path))
            out.append('<text class="value" x="{:.1f}" y="{:.1f}" text-anchor="middle">{:g}</text>'.format(
                x + bw / 2, y - 6, round(v, 1)))
            out.append('<rect class="hit" x="{:.1f}" y="{}" width="{:.1f}" height="{:.1f}" data-tip="{}"/>'.format(
                x - 1, T, bw + 2, sy(0) - T, esc(tip)))
    out.append('</svg>')
    return ''.join(out)


def topology_svg(walk=False):
    """Static topology; with walk=True, nodes get ids and an animation layer is added."""
    W, H = 760, 300
    sx = {1: 150, 2: 380, 3: 610}

    def nid(name):
        return ' id="w-{}"'.format(name) if walk else ''

    out = ['<svg viewBox="0 0 {} {}"{} role="img" aria-label="Topology: controller, 3 switches, 12 hosts">'.format(
        W, H, ' id="w-svg"' if walk else '')]
    out.append('<g class="ctrl-link">')
    for s in sx.values():
        out.append('<line x1="380" y1="52" x2="{}" y2="128"/>'.format(s))
    out.append('</g>')
    out.append('<rect class="node ctrl"{} x="300" y="18" width="160" height="36" rx="8"/>'.format(nid('c0')))
    out.append('<text class="node-label" x="380" y="41" text-anchor="middle">c0 · Ryu (127.0.0.1:6653)</text>')
    for name, x1, x2 in (('l12', sx[1] + 34, sx[2] - 34), ('l23', sx[2] + 34, sx[3] - 34)):
        out.append('<line class="link"{} x1="{}" y1="146" x2="{}" y2="146"/>'.format(nid(name), x1, x2))
        if walk:   # failure marker and a wide, invisible click target for toggling the link
            out.append('<text class="link-x" id="w-{}-x" x="{}" y="152" text-anchor="middle">✕</text>'.format(
                name, (x1 + x2) / 2))
            out.append('<line class="w-hit" data-link="{}" x1="{}" y1="146" x2="{}" y2="146">'
                       '<title>Click to fail or restore this link</title></line>'.format(name, x1, x2))
    for a, b, pa, pb in ((1, 2, 5, 5), (2, 3, 6, 5)):
        out.append('<text class="port" x="{}" y="140">eth{}</text>'.format(sx[a] + 38, pa))
        out.append('<text class="port" x="{}" y="140" text-anchor="end">eth{}</text>'.format(sx[b] - 38, pb))
    for s, x in sx.items():
        out.append('<rect class="node switch"{} x="{}" y="128" width="68" height="36" rx="8"/>'.format(
            nid('s{}'.format(s)), x - 34))
        out.append('<text class="node-label" x="{}" y="151" text-anchor="middle">s{}</text>'.format(x, s))
        for k in range(4):
            h = (s - 1) * 4 + k + 1
            hx = x - 75 + k * 50
            out.append('<line class="link" x1="{}" y1="164" x2="{}" y2="230"/>'.format(x - 18 + k * 12, hx))
            out.append('<text class="port" x="{}" y="188" text-anchor="middle">{}</text>'.format(
                (x - 18 + k * 12 + hx) / 2 + (-6 if k < 2 else 6), k + 1))
            out.append('<rect class="node host"{} x="{}" y="230" width="42" height="28" rx="6"/>'.format(
                nid('h{}'.format(h)), hx - 21))
            out.append('<text class="node-label" x="{}" y="249" text-anchor="middle">h{}</text>'.format(hx, h))
            out.append('<text class="port" x="{}" y="274" text-anchor="middle">.{}</text>'.format(hx, h))
    out.append('<text class="axis" x="{}" y="294" text-anchor="middle">Hosts 10.0.0.1–12/24 · MAC 00:00:00:00:00:01–0c · OpenFlow 1.3 · numbers on links are switch ports</text>'.format(W / 2))
    if walk:
        out.append('<g id="w-layer"></g>')
    out.append('</svg>')
    return ''.join(out)


# ----------------------------------------------------------------- html

CSS = """
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--base:#c3c2b7;--ring:rgba(11,11,11,.10);--s-reactive:#2a78d6;--s-proactive:#eb6834;
--good:#006300;--good-bg:#e3f3e3;--bad:#d03b3b;--bad-bg:#fbe7e7;--miss:#52514e;--miss-bg:#efeee9;--code:#f2f1ec}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;
--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;--base:#383835;--ring:rgba(255,255,255,.10);--s-reactive:#3987e5;
--s-proactive:#d95926;--good:#0ca30c;--good-bg:#132a13;--bad:#e66767;--bad-bg:#331717;--miss:#c3c2b7;--miss-bg:#262624;--code:#121211}}
:root[data-theme="dark"]{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;
--base:#383835;--ring:rgba(255,255,255,.10);--s-reactive:#3987e5;--s-proactive:#d95926;--good:#0ca30c;--good-bg:#132a13;
--bad:#e66767;--bad-bg:#331717;--miss:#c3c2b7;--miss-bg:#262624;--code:#121211}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}
header h1{font-size:28px;margin:0 0 4px}header p{margin:0;color:var(--ink2)}
.toolbar{display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:16px}
button.theme{background:var(--surface);color:var(--ink);border:1px solid var(--ring);border-radius:8px;padding:6px 12px;cursor:pointer;font:inherit}
.badges{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
.badge{display:inline-flex;gap:6px;align-items:center;padding:6px 12px;border-radius:999px;font-weight:600;font-size:14px}
.badge.pass{background:var(--good-bg);color:var(--good)}.badge.fail{background:var(--bad-bg);color:var(--bad)}.badge.missing{background:var(--miss-bg);color:var(--miss)}
section{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:20px;margin:16px 0}
section h2{font-size:18px;margin:0 0 4px}section .sub{margin:0 0 16px;color:var(--ink2);font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.tile{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:16px}
.tile h3{margin:0 0 8px;font-size:13px;font-weight:600;color:var(--ink2)}
.tile .pair{display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
.tile .num{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums}
.tile .who{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--ink2)}
.key{width:10px;height:10px;border-radius:3px;display:inline-block}.key.s-reactive{background:var(--s-reactive)}.key.s-proactive{background:var(--s-proactive)}
.legend{display:flex;gap:16px;font-size:13px;color:var(--ink2);margin-bottom:8px}
svg{width:100%;height:auto;display:block;overflow:visible}
.grid{stroke:var(--grid);stroke-width:1}.baseline{stroke:var(--base);stroke-width:1}
.axis{fill:var(--muted);font-size:12px}.value{fill:var(--ink2);font-size:12px;font-variant-numeric:tabular-nums}
.direct{fill:var(--ink);font-size:12px;font-weight:600}
.line{fill:none;stroke-width:2;stroke-linejoin:round}.line.s-reactive{stroke:var(--s-reactive)}.line.s-proactive{stroke:var(--s-proactive)}
.dot{stroke:var(--surface);stroke-width:2}.dot.s-reactive,.bar.s-reactive{fill:var(--s-reactive)}.dot.s-proactive,.bar.s-proactive{fill:var(--s-proactive)}
.hit{fill:transparent}.crosshair{stroke:var(--base);stroke-width:1;visibility:hidden}
.node{fill:var(--surface);stroke:var(--ink2);stroke-width:1.5}.node.ctrl{stroke-dasharray:4 3}.node.switch{fill:var(--code)}
.node-label{fill:var(--ink);font-size:13px;font-weight:600}.port{fill:var(--muted);font-size:11px}
.link{stroke:var(--ink2);stroke-width:1.5}.ctrl-link line{stroke:var(--muted);stroke-width:1;stroke-dasharray:4 4}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--grid);vertical-align:top}th{color:var(--ink2);font-weight:600}
.status{font-weight:600}.status.pass{color:var(--good)}.status.fail{color:var(--bad)}.status.missing{color:var(--miss)}
.table-wrap{overflow-x:auto}
details{margin-top:12px}summary{cursor:pointer;color:var(--ink2);font-size:14px}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
select{font:inherit;background:var(--surface);color:var(--ink);border:1px solid var(--ring);border-radius:8px;padding:6px 10px}
pre{background:var(--code);border:1px solid var(--ring);border-radius:8px;padding:12px;overflow-x:auto;font-size:12px;line-height:1.6;margin:0}
pre .hl{background:var(--bad-bg);color:var(--bad);display:inline-block;min-width:100%}
.note{border-left:3px solid var(--base);padding:4px 12px;color:var(--ink2);font-size:14px;margin:8px 0}
.empty{color:var(--muted)}ul{margin:0;padding-left:20px}li{margin:4px 0}
#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--ring);border-radius:8px;
padding:6px 10px;font-size:13px;box-shadow:0 4px 16px rgba(0,0,0,.12);display:none;z-index:10;max-width:320px}
code{font-family:ui-monospace,Consolas,monospace;font-size:13px}
"""

JS = """
(function(){
  var tip=document.getElementById('tip');
  document.querySelectorAll('.hit').forEach(function(el){
    el.addEventListener('mousemove',function(e){
      tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
      var x=e.clientX+14,y=e.clientY+14;if(x+tip.offsetWidth>innerWidth-8)x=e.clientX-tip.offsetWidth-14;
      tip.style.left=x+'px';tip.style.top=y+'px';
      var cx=el.getAttribute('data-x'),svg=el.ownerSVGElement,ch=svg&&svg.querySelector('.crosshair');
      if(cx&&ch){ch.setAttribute('x1',cx);ch.setAttribute('x2',cx);ch.style.visibility='visible';}
    });
    el.addEventListener('mouseleave',function(){tip.style.display='none';
      var ch=el.ownerSVGElement&&el.ownerSVGElement.querySelector('.crosshair');if(ch)ch.style.visibility='hidden';});
  });
  var root=document.documentElement,btn=document.getElementById('theme');
  function stored(){try{return localStorage.getItem('nps-theme')}catch(e){return null}}
  var t=stored();if(t)root.setAttribute('data-theme',t);
  btn.addEventListener('click',function(){
    var dark=root.getAttribute('data-theme')?root.getAttribute('data-theme')==='dark':matchMedia('(prefers-color-scheme: dark)').matches;
    var next=dark?'light':'dark';root.setAttribute('data-theme',next);try{localStorage.setItem('nps-theme',next)}catch(e){}
  });
  var tables=JSON.parse(document.getElementById('flow-data').textContent);
  var c=document.getElementById('f-ctrl'),st=document.getElementById('f-stage'),sw=document.getElementById('f-switch'),
      out=document.getElementById('f-out'),cap=document.getElementById('f-cap');
  function esc(s){return s.replace(/[&<>]/g,function(m){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[m]})}
  function show(){
    var lines=(tables[c.value]||{})[st.value+':'+sw.value];
    if(!lines){out.innerHTML='<span>Not captured for this trial.</span>';cap.textContent='';return;}
    out.innerHTML=lines.map(function(l){var h=l.indexOf('cookie=0xa108')>=0;return h?'<span class="hl">'+esc(l)+'</span>':esc(l)}).join('\\n');
    var pol=lines.filter(function(l){return l.indexOf('cookie=0xa108')>=0}).length;
    cap.textContent=lines.length+' flow entries'+(pol?' · '+pol+' policy drop rules (highlighted)':'');
  }
  [c,st,sw].forEach(function(e){e.addEventListener('change',show)});show();
})();
"""


# ------------------------------------------------------ packet walkthrough

WALK_CSS = """
.walk-grid{display:grid;grid-template-columns:minmax(0,2fr) minmax(260px,1fr);gap:16px;align-items:start}
@media (max-width:860px){.walk-grid{grid-template-columns:1fr}}
.walk-controls{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.walk-controls label{font-size:13px;color:var(--ink2);display:flex;flex-direction:column;gap:2px}
button.play{background:var(--ink);color:var(--surface);border:0;border-radius:8px;padding:8px 16px;font:inherit;font-weight:600;cursor:pointer;align-self:flex-end}
button.ghost{background:var(--surface);color:var(--ink);border:1px solid var(--ring);border-radius:8px;padding:7px 12px;font:inherit;cursor:pointer;align-self:flex-end}
.walk-stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:10px}
.walk-stat{border:1px solid var(--ring);border-radius:10px;padding:8px 10px}
.walk-stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums}
.walk-stat span{font-size:12px;color:var(--ink2)}
.walk-step{min-height:44px;margin:0 0 8px;font-size:14px;border-left:3px solid var(--base);padding:4px 10px}
.walk-log{margin:0;padding:0 0 0 30px;max-height:230px;overflow:auto;font:12px/1.5 ui-monospace,Consolas,monospace;color:var(--ink2)}
.walk-log li.pi{color:var(--s-reactive)}.walk-log li.fm{color:var(--good)}.walk-log li.drop{color:var(--bad);font-weight:600}
.walk-tables{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:14px}
@media (max-width:860px){.walk-tables{grid-template-columns:1fr}}
.walk-tables h3{font-size:13px;margin:0 0 4px}
.walk-tables table{font:12px/1.4 ui-monospace,Consolas,monospace}
.walk-tables td,.walk-tables th{padding:2px 6px}
.walk-tables tr.pol td{color:var(--bad);font-weight:600}
.walk-tables tr.new td{color:var(--good);font-weight:600}
.walk-tables tr.hit td{background:var(--code);outline:2px solid var(--ink2)}
.walk-tables .scroll{max-height:220px;overflow:auto;border:1px solid var(--ring);border-radius:8px}
#w-svg .node.flash-good{stroke:var(--good);stroke-width:4}
#w-svg .node.flash-bad{stroke:var(--bad);stroke-width:4}
#w-svg .node.flash-ctrl{stroke:var(--s-reactive);stroke-width:4}
.w-pkt circle{stroke:var(--surface);stroke-width:2}
.w-pkt.data circle{fill:var(--s-proactive)}.w-pkt.arp circle{fill:var(--muted)}
.w-pkt.ctrl circle{fill:var(--s-reactive)}.w-pkt.fm circle{fill:var(--good)}
.w-pkt text{font-size:11px;font-weight:700;fill:var(--ink)}
.w-drop line{stroke:var(--bad);stroke-width:4;stroke-linecap:round}
.w-drop text{fill:var(--bad);font-size:12px;font-weight:700}
.walk-conds{display:grid;grid-template-columns:minmax(200px,1fr) minmax(0,2fr);gap:16px;border:1px solid var(--ring);border-radius:10px;padding:12px;margin-bottom:12px}
@media (max-width:860px){.walk-conds{grid-template-columns:1fr}}
.walk-conds h3{font-size:13px;margin:0 0 6px}
.walk-conds label.check{display:flex;gap:6px;align-items:center;font-size:14px;margin:4px 0}
.walk-conds .small{font-size:12px;margin:4px 0 0}
.walk-rules{list-style:none;margin:0 0 8px;padding:0;max-height:180px;overflow:auto}
.walk-matrix{grid-column:1/-1}.walk-matrix summary{font-size:13px;color:var(--ink2);cursor:pointer;margin-bottom:6px}
.matrix-wrap{overflow-x:auto}
.matrix-wrap table{border-collapse:collapse;width:auto;font-size:12px}
.matrix-wrap th,.matrix-wrap td{padding:1px;border:0;text-align:center}
.matrix-wrap th.corner{font-weight:400;color:var(--muted);font-size:11px;padding-right:4px}
.matrix-wrap button.hdr{font:inherit;font-weight:600;background:none;border:0;color:var(--ink);cursor:pointer;padding:2px 4px;border-radius:4px}
.matrix-wrap button.hdr:hover{background:var(--code)}
.matrix-wrap button.cell{width:26px;height:22px;border:1px solid var(--ring);border-radius:4px;background:var(--good-bg);cursor:pointer;color:var(--bad);font-weight:700;padding:0}
.matrix-wrap button.cell.on{background:var(--bad-bg);border-color:var(--bad)}
.matrix-wrap button.cell:hover{outline:2px solid var(--ink2)}
.matrix-wrap td.self{background:var(--code);border-radius:4px}
.walk-rules li{display:flex;justify-content:space-between;gap:8px;align-items:center;border:1px solid var(--ring);border-radius:8px;padding:6px 8px;margin-bottom:6px;font-size:13px}
.walk-rules li b{color:var(--bad)}.walk-rules li small{color:var(--ink2)}.walk-rules li.none{color:var(--ink2)}
.walk-add{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:6px;font-size:13px}
.walk-add label.check{margin:0}
button.small{padding:4px 10px;font-size:12px}
#w-svg .link.down{stroke:var(--bad);stroke-width:3;stroke-dasharray:6 4}
#w-svg .link-x{fill:var(--bad);font-size:16px;font-weight:700;display:none}#w-svg .link-x.on{display:block}
#w-svg .node.blocked{stroke:var(--bad);stroke-width:2.5;stroke-dasharray:4 3}
#w-svg .link.blocked{stroke:var(--bad);stroke-width:3}
#w-svg .w-mark{fill:var(--bad);font-size:11px;font-weight:700}
#w-svg .w-hit{stroke:transparent;stroke-width:16;cursor:pointer}
.walk-legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--ink2);margin-top:6px}
.walk-legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:-1px}
"""

WALK_JS = r"""
(function(){
  var W=JSON.parse(document.getElementById('walk-data').textContent);
  var layer=document.getElementById('w-layer'), NS='http://www.w3.org/2000/svg';
  var $=function(id){return document.getElementById(id)};
  var SW={s1:[150,146],s2:[380,146],s3:[610,146]}, P={c0:[380,36],m12:[265,146],m23:[495,146]};
  for(var k in SW)P[k]=SW[k];
  for(var h=1;h<=12;h++){var sn=Math.floor((h-1)/4)+1;P['h'+h]=[SW['s'+sn][0]-75+((h-1)%4)*50,244];}
  var LINK_NAME={l12:'s1–s2',l23:'s2–s3'};
  var reduce=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
  var run=0, speed=+$('w-speed').value||1, st=null, rules=[];

  function swOf(host){return 's'+(Math.floor((+host.slice(1)-1)/4)+1);}
  function portNode(sw,port){var n=+sw.slice(1);if(port<=4)return 'h'+((n-1)*4+port);
    if(sw==='s1')return 's2'; if(sw==='s3')return 's2'; return port===5?'s1':'s3';}
  function nodePort(sw,node){if(node[0]==='h')return (+node.slice(1)-1)%4+1;
    if(sw==='s2')return node==='s1'?5:6; return 5;}
  function proPort(sw,host){var hs=swOf(host);if(hs===sw)return (+host.slice(1)-1)%4+1;
    if(sw==='s2'&&hs==='s3')return 6; return 5;}
  function linkOf(a,b){var x=[a,b].sort().join('');return x==='s1s2'?'l12':(x==='s2s3'?'l23':null);}
  function linkDown(l){return !st.ignoreLinks&&$('w-'+l+'-down').checked;}
  function anyDown(){return $('w-l12-down').checked||$('w-l23-down').checked;}
  function el(tag,attrs){var e=document.createElementNS(NS,tag);for(var a in attrs)e.setAttribute(a,attrs[a]);return e;}
  function wait(ms){var my=run;return new Promise(function(r){setTimeout(function(){r(my===run)},reduce?10:ms/speed)});}

  function move(from,to,cls,label){
    var my=run,a=P[from],b=P[to],g=el('g',{'class':'w-pkt '+cls}),dur=reduce?10:750;
    g.appendChild(el('circle',{r:7}));
    if(label){var t=el('text',{y:-11,'text-anchor':'middle'});t.textContent=label;g.appendChild(t);}
    layer.appendChild(g);
    return new Promise(function(res){var t0=null;function f(now){if(t0===null)t0=now;
      if(my!==run){g.remove();return res();}
      var k=Math.min(1,(now-t0)*speed/dur),e=k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2;
      g.setAttribute('transform','translate('+(a[0]+(b[0]-a[0])*e)+','+(a[1]+(b[1]-a[1])*e)+')');
      if(k<1)requestAnimationFrame(f);else{g.remove();res();}}requestAnimationFrame(f);});
  }
  function flash(node,kind){var r=$('w-'+node);if(!r)return;r.classList.add('flash-'+kind);
    setTimeout(function(){r.classList.remove('flash-'+kind)},reduce?300:900/speed);}
  function dropMark(at,label){var p=P[at],g=el('g',{'class':'w-drop',transform:'translate('+p[0]+','+(p[1]-30)+')'});
    g.appendChild(el('line',{x1:-8,y1:-8,x2:8,y2:8}));g.appendChild(el('line',{x1:8,y1:-8,x2:-8,y2:8}));
    var t=el('text',{y:-14,'text-anchor':'middle'});t.textContent=label;g.appendChild(t);layer.appendChild(g);}

  function log(text,cls){if(!st.animate)return;var li=document.createElement('li');li.textContent=text;if(cls)li.className=cls;
    var ol=$('w-log');ol.appendChild(li);ol.scrollTop=ol.scrollHeight;}
  function say(text){if(st.animate)$('w-step').textContent=text;}
  function counters(){$('w-pi').textContent=st.pi;$('w-fm').textContent=st.fm;}

  // ---- policy rules chosen in the panel ----
  function ruleLabel(r){return r.type==='pair'?'Block '+r.a+(r.both?' ↔ ':' → ')+r.b+' (host pair)':
    'Block all traffic between '+LINK_NAME[r.link].replace('–',' and ');}
  function ruleDetail(r){return r.type==='pair'?'priority-100 drop rule'+(r.both?'s':'')+' on s1, s2, s3':
    (r.link==='l12'?'drop in_port=5 on s1 and in_port=5 on s2':'drop in_port=6 on s2 and in_port=5 on s3');}
  function policyRows(){var t={s1:[],s2:[],s3:[]};rules.forEach(function(r){
      if(r.type==='pair'){var q=[[r.a,r.b]];if(r.both)q.push([r.b,r.a]);
        ['s1','s2','s3'].forEach(function(sw){q.forEach(function(x){t[sw].push({p:100,src:x[0],dst:x[1],a:'DROP',cls:'pol'});});});}
      else{(r.link==='l12'?[['s1',5],['s2',5]]:[['s2',6],['s3',5]]).forEach(function(x){
        t[x[0]].push({p:100,inp:x[1],a:'DROP',cls:'pol',link:r.link});});}});return t;}
  function normalize(){   // one entry per host pair: merge duplicates, and both directions into one ↔ rule
    var dir={},order=[],links=[],out=[],used={},seen={};
    rules.forEach(function(r){if(r.type!=='pair'){links.push(r);return;}
      [[r.a,r.b]].concat(r.both?[[r.b,r.a]]:[]).forEach(function(q){var k=q[0]+'>'+q[1];if(!dir[k]){dir[k]=q;order.push(k);}});});
    order.forEach(function(k){if(used[k])return;var q=dir[k],rk=q[1]+'>'+q[0];used[k]=true;
      if(dir[rk])used[rk]=true;out.push({type:'pair',a:q[0],b:q[1],both:!!dir[rk]});});
    links.forEach(function(l){if(!seen[l.link]){seen[l.link]=1;out.push(l);}});
    rules=out;}
  function renderRules(){normalize();var ul=$('w-rules');ul.innerHTML='';renderMatrix();
    $('w-rcount').textContent=rules.length?'('+rules.length+')':'';
    if(!rules.length){ul.innerHTML='<li class="none">No rules: everything is allowed.</li>';return;}
    rules.forEach(function(r,i){var li=document.createElement('li');
      li.innerHTML='<span><b>'+ruleLabel(r)+'</b><br><small>'+ruleDetail(r)+'</small></span>';
      var b=document.createElement('button');b.type='button';b.className='ghost small';b.textContent='Remove (allow)';
      b.addEventListener('click',function(){rules.splice(i,1);renderRules();reset();});li.appendChild(b);ul.appendChild(li);});}
  function covers(r,a,b){return r.type==='pair'&&((r.a===a&&r.b===b)||(r.both&&r.a===b&&r.b===a));}
  function isBlocked(a,b){return rules.some(function(r){return covers(r,a,b)});}
  function setBlocked(a,b,on){
    if(on){if(!isBlocked(a,b))rules.push({type:'pair',a:a,b:b,both:false});return;}
    var keep=[];rules.forEach(function(r){
      if(!covers(r,a,b)){keep.push(r);return;}
      if(r.both)keep.push({type:'pair',a:b,b:a,both:false});});   // keep the other direction
    rules=keep;}
  function hostList(){var l=[];for(var i=1;i<=12;i++)l.push('h'+i);return l;}
  function renderMatrix(){var H=hostList(),html='<table><tr><th class="corner">from ↓ to →</th>';
    H.forEach(function(d){html+='<th><button type="button" class="hdr" data-col="'+d+'" title="Block or allow all traffic TO '+d+'">'+d+'</button></th>';});
    html+='</tr>';
    H.forEach(function(a){html+='<tr><th><button type="button" class="hdr" data-row="'+a+'" title="Block or allow all traffic FROM '+a+'">'+a+'</button></th>';
      H.forEach(function(b){
        if(a===b){html+='<td class="self"></td>';return;}
        var on=isBlocked(a,b);
        html+='<td><button type="button" class="cell'+(on?' on':'')+'" data-a="'+a+'" data-b="'+b+'" aria-pressed="'+on+'" title="'+a+' → '+b+': '+(on?'blocked':'allowed')+'">'+(on?'✕':'')+'</button></td>';});
      html+='</tr>';});
    $('w-matrix').innerHTML=html+'</table>';}
  function matrixClick(e){var t=e.target.closest('button');if(!t)return;var H=hostList(),last=null;
    if(t.dataset.a){var on=!isBlocked(t.dataset.a,t.dataset.b);setBlocked(t.dataset.a,t.dataset.b,on);last=[t.dataset.a,t.dataset.b,on];}
    else if(t.dataset.row||t.dataset.col){var x=t.dataset.row||t.dataset.col,isRow=!!t.dataset.row,
        pairs=H.filter(function(h){return h!==x}).map(function(h){return isRow?[x,h]:[h,x]}),
        all=pairs.every(function(q){return isBlocked(q[0],q[1])});
      pairs.forEach(function(q){setBlocked(q[0],q[1],!all)});
      last=null;say((all?'Allowed':'Blocked')+' all traffic '+(isRow?'from ':'to ')+x+'.');}
    else return;
    renderRules();
    if(last){$('w-src').value=last[0];$('w-dst').value=last[1];}
    reset();
    if(last)say(last[0]+' → '+last[1]+(last[2]?' blocked':' allowed')+'. Traffic set to '+last[0]+' → '+last[1]+' — press Play.');}
  function addRule(r){if(r.type==='pair'&&r.a===r.b){say('Pick two different hosts for the rule.');return;}
    var already=r.type==='link'?rules.some(function(x){return x.type==='link'&&x.link===r.link}):
      [[r.a,r.b]].concat(r.both?[[r.b,r.a]]:[]).every(function(q){return isBlocked(q[0],q[1])});
    if(already){say('That traffic is already blocked by an active rule.');return;}
    rules.push(r);renderRules();
    if(r.type==='pair'){$('w-src').value=r.a;$('w-dst').value=r.b;}
    reset();
    say(r.type==='pair'?'Rule added. Traffic set to '+r.a+' → '+r.b+' — press Play to see it blocked (or change From / To above).':
      'Rule added. Pick hosts on both sides of '+LINK_NAME[r.link]+' in From / To and press Play.');}

  function ruleText(r){var m=[];if(r.inp)m.push('in_port='+r.inp);if(r.src)m.push('src='+r.src);
    if(r.dst)m.push('dst='+(r.dst==='ff'?'ff:ff:ff:ff:ff:ff':r.dst));return m.join(', ')||'any (table-miss)';}
  function renderTables(hit){var html='';['s1','s2','s3'].forEach(function(sw){
      var rows=st.tables[sw].slice().sort(function(a,b){return b.p-a.p});
      html+='<div><h3>'+sw+' · '+rows.length+' rule'+(rows.length===1?'':'s')+'</h3><div class="scroll"><table><tr><th>prio</th><th>match</th><th>action</th></tr>';
      rows.forEach(function(r){var c=(r.cls||'')+(hit&&hit.sw===sw&&hit.r===r?' hit':'');
        html+='<tr class="'+c+'"><td>'+r.p+'</td><td>'+ruleText(r)+'</td><td>'+r.a+'</td></tr>';});
      html+='</table></div></div>';});$('w-tables').innerHTML=html;}
  function pairBlocked(a,b){return rules.some(function(r){return r.type==='pair'&&
    ((r.a===a&&r.b===b)||(r.a===b&&r.b===a));});}
  function renderMarks(){
    for(var h=1;h<=12;h++){var n=$('w-h'+h);if(n)n.classList.remove('blocked');}
    ['l12','l23'].forEach(function(l){$('w-'+l).classList.remove('blocked');});
    rules.forEach(function(r){
      if(r.type==='pair'){$('w-'+r.a).classList.add('blocked');$('w-'+r.b).classList.add('blocked');}
      else{$('w-'+r.link).classList.add('blocked');var m=P['m'+r.link.slice(1)],t=el('text',{'class':'w-mark',x:m[0],y:m[1]-10,'text-anchor':'middle'});
        t.textContent='BLOCKED';layer.appendChild(t);}});
    var pairs=rules.filter(function(r){return r.type==='pair'});
    if(pairs.length){var t2=el('text',{'class':'w-mark',x:10,y:24});
      t2.textContent=pairs.length<=3?'Blocked: '+pairs.map(function(r){return r.a+(r.both?'↔':'→')+r.b}).join(', '):
        'Blocked: '+pairs.length+' host-pair rules (see matrix)';layer.appendChild(t2);}}
  function renderLinks(){['l12','l23'].forEach(function(l){var down=$('w-'+l+'-down').checked;
    $('w-'+l).classList.toggle('down',down);$('w-'+l+'-x').classList.toggle('on',down);});}
  function startup(ctrl){var t={};['s1','s2','s3'].forEach(function(sw){
      if(ctrl==='reactive'){t[sw]=[{p:0,a:'CONTROLLER'}];return;}
      var rows=[];for(var h=1;h<=12;h++)rows.push({p:10,dst:'h'+h,a:'output:'+proPort(sw,'h'+h)});
      rows.push({p:1,dst:'ff',a:'FLOOD'});rows.push({p:0,a:'DROP'});t[sw]=rows;});return t;}
  function withPolicies(t){var pr=policyRows();['s1','s2','s3'].forEach(function(sw){t[sw]=pr[sw].concat(t[sw]);});return t;}
  function match(sw,pkt,inp){var rows=st.tables[sw].slice().sort(function(a,b){return b.p-a.p});
    for(var i=0;i<rows.length;i++){var r=rows[i];if(r.inp&&r.inp!==inp)continue;if(r.src&&r.src!==pkt.src)continue;
      if(r.dst&&r.dst!==pkt.dst)continue;return r;}return null;}
  function noteDrop(d){if(!st.lastDrop)st.lastDrop=d;}

  async function atSwitch(sw,inp,pkt){
    if(pkt.run!==run)return;
    var r=match(sw,pkt,inp),outs=[],flooding=false;
    if(st.animate){renderTables({sw:sw,r:r});}
    if(r.a==='DROP'){
      var reason=r.p===100?(r.inp?'policy-link':'policy-pair'):'table-miss';
      if(st.animate){flash(sw,'bad');dropMark(sw,r.p===100?'DROP (prio 100)':'DROP');}
      log(sw+': '+pkt.kind+' '+pkt.src+'→'+(pkt.dst==='ff'?'broadcast':pkt.dst)+' matched priority-'+r.p+' rule ['+ruleText(r)+'] → DROPPED','drop');
      say(reason==='policy-pair'?'Dropped at '+sw+': a priority-100 host-pair policy rule beats the forwarding rules.':
        reason==='policy-link'?'Dropped at '+sw+': the priority-100 rule drops everything arriving from the blocked switch link.':
        'Dropped at '+sw+' by the table-miss rule.');
      noteDrop({reason:reason,sw:sw,kind:pkt.kind,src:pkt.src,dst:pkt.dst==='ff'?'broadcast':pkt.dst,link:r.link});
      if(st.animate)await wait(900);return;}
    if(r.a==='CONTROLLER'){
      st.pi++;counters();
      say(sw+' has no matching rule → Packet-In to the controller.');
      log('PACKET_IN '+sw+' src='+pkt.src+' dst='+(pkt.dst==='ff'?'ff:ff:ff:ff:ff:ff':pkt.dst)+' in_port='+inp,'pi');
      if(st.animate){flash(sw,'ctrl');await move(sw,'c0','ctrl','PACKET_IN');if(pkt.run!==run)return;}
      st.mac[sw][pkt.src]=inp;
      var out=pkt.dst==='ff'?null:st.mac[sw][pkt.dst];
      if(out){st.fm++;counters();var nr={p:10,inp:inp,src:pkt.src,dst:pkt.dst,a:'output:'+out,cls:'new'};
        st.tables[sw].push(nr);
        say('Controller learned the path → Flow-Mod installs a rule on '+sw+'.');
        log('FLOW_MOD_SENT '+sw+' in_port='+inp+' src='+pkt.src+' dst='+pkt.dst+' → output:'+out,'fm');
        if(st.animate){await move('c0',sw,'fm','FLOW_MOD');if(pkt.run!==run)return;flash(sw,'good');renderTables({sw:sw,r:nr});}
        outs=[out];}
      else{say('Destination unknown → controller tells '+sw+' to FLOOD (no rule installed).');
        if(st.animate)await move('c0',sw,'ctrl','PACKET_OUT');flooding=true;
        outs=[1,2,3,4,5,6].filter(function(p){return p!==inp&&(p<=5||sw==='s2')});}
    }else if(r.a==='FLOOD'){flooding=true;outs=[1,2,3,4,5,6].filter(function(p){return p!==inp&&(p<=5||sw==='s2')});
      say(sw+': broadcast matches the priority-1 FLOOD rule — no controller needed.');}
    else{outs=[+r.a.split(':')[1]];
      if(st.animate&&!r.cls)say(sw+': matched a rule already in the switch → forwarded, no controller.');}
    if(st.animate)await wait(250);
    await Promise.all(outs.map(async function(port){var nxt=portNode(sw,port),l=nxt[0]==='s'?linkOf(sw,nxt):null;
      if(l&&linkDown(l)){
        if(flooding){log(sw+': port '+port+' is down (link '+LINK_NAME[l]+'), flood skips it');return;}
        if(st.animate){await move(sw,'m'+l.slice(1),pkt.cls,'');if(pkt.run!==run)return;dropMark('m'+l.slice(1),'LINK DOWN');}
        log(sw+': '+pkt.kind+' '+pkt.src+'→'+pkt.dst+' sent to port '+port+', but link '+LINK_NAME[l]+' is down → LOST','drop');
        say('Lost: link '+LINK_NAME[l]+' is down and this line topology has no other path.');
        noteDrop({reason:'link-down',sw:sw,kind:pkt.kind,src:pkt.src,dst:pkt.dst==='ff'?'broadcast':pkt.dst,link:l});
        if(st.animate)await wait(900);return;}
      if(st.animate)await move(sw,nxt,pkt.cls,'');
      if(pkt.run!==run)return;
      if(nxt[0]==='h'){pkt.reached[nxt]=true;if(nxt===pkt.dst){pkt.ok=true;if(st.animate)flash(nxt,'good');}return;}
      await atSwitch(nxt,nodePort(nxt,sw),pkt);}));
  }
  async function send(src,dst,kind,cls,target){
    var pkt={src:src,dst:dst,kind:kind,cls:cls,ok:false,run:run,reached:{}};
    if(st.animate){say(kind+': '+src+' → '+(dst==='ff'?'everyone (broadcast)':dst));log('— '+kind+' '+src+' → '+(dst==='ff'?'broadcast':dst));
      await move(src,swOf(src),cls,kind.split(' ')[0]);}
    await atSwitch(swOf(src),nodePort(swOf(src),src),pkt);
    var ok=dst==='ff'?!!pkt.reached[target]:pkt.ok;
    if(ok&&dst==='ff'&&pairBlocked(src,target)){
      log('note: the ARP request is a broadcast (dst ff:ff:ff:ff:ff:ff), so the '+src+'/'+target+' rule (which matches the MAC address of '+target+') does not stop it');
      say('The ARP request reaches '+target+' because it is a broadcast — the block rule matches the MAC address of '+target+', not broadcasts. Watch the reply.');
      if(st.animate)await wait(1600);}
    if(!ok)noteDrop({reason:'unreached',kind:kind,src:src,dst:target||dst});
    return ok;}
  async function exchange(a,b,withArp){
    var my=run;
    if(withArp){if(!await send(a,'ff','ARP request','arp',b)||my!==run)return false;
      if(!await send(b,a,'ARP reply','arp')||my!==run)return false;}
    if(!await send(a,b,'ICMP request','data')||my!==run)return false;
    return await send(b,a,'ICMP reply','data');}

  function policyKey(){if(anyDown())return null;if(!rules.length)return 'allow';
    var r=rules[0];if(rules.length===1&&r.type==='pair'&&r.both&&[r.a,r.b].sort().join()==='h1,h8')return 'block';return null;}

  function reset(){run++;st={tables:withPolicies(startup($('w-ctrl').value)),mac:{s1:{},s2:{},s3:{}},pi:0,fm:0,animate:true,lastDrop:null};
    layer.innerHTML='';$('w-log').innerHTML='';counters();$('w-rtt').textContent='—';$('w-rtt-l').textContent='first-packet RTT';
    renderLinks();renderMarks();say('Choose a scenario and press Play.');renderTables();}

  async function play(){
    reset();var my=run,c=$('w-ctrl').value,pair=[$('w-src').value,$('w-dst').value],first=$('w-phase').value==='first';
    if(pair[0]===pair[1]){say('Pick two different hosts.');return;}
    if(!first){   // the pair talked before the rules / link failures were applied
      st.animate=false;st.ignoreLinks=true;st.tables=startup(c);
      await exchange(pair[0],pair[1],true);
      st.ignoreLinks=false;st.tables=withPolicies(st.tables);st.lastDrop=null;
      ['s1','s2','s3'].forEach(function(sw){st.tables[sw].forEach(function(r){if(r.cls==='new')delete r.cls;});});
      st.pi=0;st.fm=0;st.animate=true;counters();renderTables();
      say((c==='reactive'?'Rules learned before the change are already in the switches':'Rules are pre-installed')+
        ' and ARP is cached'+(rules.length||anyDown()?'; now the current rules and link states apply.':'.'));
      await wait(1400);}
    if(my!==run)return;
    var ok=await exchange(pair[0],pair[1],first);
    if(my!==run)return;
    renderTables();
    var pk=policyKey(),m=pk&&W.measured[c+'|'+pk+'|'+pair.join('-')+'|'+(first?'first':'next')];
    if(m){$('w-rtt').textContent=m.v;$('w-rtt-l').textContent=m.l;}
    else{$('w-rtt').textContent=ok?'delivered':'not delivered';$('w-rtt-l').textContent='not separately measured';}
    var msg;
    if(ok){msg='Delivered. Controller messages in this replay: '+st.pi+' Packet-In, '+st.fm+' Flow-Mod.';
      if(rules.length||anyDown())msg+=' The active rules and link failures do not affect this path.';}
    else{var d=st.lastDrop||{},what=(d.kind||'packet')+' '+d.src+'→'+d.dst;
      msg=d.reason==='policy-pair'?'Not delivered — the '+what+' was dropped at '+d.sw+' by a priority-100 host-pair rule.':
        d.reason==='policy-link'?'Not delivered — the '+what+' was dropped at '+d.sw+' by the rule blocking the '+LINK_NAME[d.link]+' link.':
        d.reason==='link-down'?'Not delivered — the '+what+' was lost on the failed '+LINK_NAME[d.link]+' link; this line topology has no backup path'+
          (!first?(c==='reactive'?', and the learned rule still points to the dead port':', and the pre-installed route still points to the dead port'):'')+'.':
        d.reason==='table-miss'?'Not delivered — the '+what+' hit the table-miss drop rule at '+d.sw+'.':
        'Not delivered — the '+what+' never arrived'+(anyDown()?' (a failed link cut the network in two)':'')+', so the ping fails.';
      if(first&&d.kind&&d.kind.indexOf('ARP')===0)msg+=' Without ARP, no ICMP packet is even sent.';}
    if(m&&m.note)msg+=' '+m.note;
    say(msg);}

  // ---- controls ----
  $('w-play').addEventListener('click',play);$('w-reset').addEventListener('click',reset);
  $('w-speed').addEventListener('change',function(){speed=+this.value;});
  ['w-ctrl','w-src','w-dst','w-phase','w-l12-down','w-l23-down'].forEach(function(id){$(id).addEventListener('change',reset);});
  document.querySelectorAll('#w-svg .w-hit').forEach(function(line){line.addEventListener('click',function(){
    var cb=$('w-'+line.getAttribute('data-link')+'-down');cb.checked=!cb.checked;reset();});});
  $('w-rtype').addEventListener('change',function(){var pair=this.value==='pair';
    $('w-rpair').hidden=!pair;$('w-rlink').hidden=pair;});
  $('w-radd').addEventListener('click',function(){
    addRule($('w-rtype').value==='pair'?{type:'pair',a:$('w-ra').value,b:$('w-rb').value,both:$('w-rboth').checked}:
      {type:'link',link:$('w-rl').value});});
  $('w-rpreset').addEventListener('click',function(){rules=[{type:'pair',a:'h1',b:'h8',both:true}];renderRules();reset();});
  $('w-rclear').addEventListener('click',function(){rules=[];renderRules();reset();});
  $('w-matrix').addEventListener('click',matrixClick);
  renderRules();reset();
})();
"""


def walk_measured(data, summary):
    """Recorded numbers shown at the end of a matching replay (key: controller|policy|pair|phase)."""
    r, p = summary['reactive'], summary['proactive']
    m = {}
    if r['first_rtt'] is not None:
        m['reactive|allow|h1-h8|first'] = {
            'v': fmt(r['first_rtt'], 'ms'), 'l': 'measured first-ping RTT',
            'note': 'Recorded trial: {} Packet-In, {} Flow-Mod.'.format(
                fmt(r['ping_packet_in'], digits=1), fmt(r['ping_flow_mod'], digits=1))}
    if r['later_rtt'] is not None:
        m['reactive|allow|h1-h8|next'] = {'v': fmt(r['later_rtt'], 'ms'), 'l': 'measured mean RTT, later pings'}
    if p['first_rtt'] is not None:
        m['proactive|allow|h1-h8|first'] = {
            'v': fmt(p['first_rtt'], 'ms'), 'l': 'measured first-ping RTT',
            'note': 'Recorded trial: {} Packet-In, {} Flow-Mod.'.format(
                fmt(p['ping_packet_in'], digits=1), fmt(p['ping_flow_mod'], digits=1))}
    if p['later_rtt'] is not None:
        m['proactive|allow|h1-h8|next'] = {'v': fmt(p['later_rtt'], 'ms'), 'l': 'measured mean RTT, later pings'}
    for c in CONTROLLERS:
        tests = [t['policy_tests'] for t in data[c]['trials']]
        if any(t.get('h1_h8_blocked') for t in tests):
            for phase in ('first', 'next'):
                m['{}|block|h1-h8|{}'.format(c, phase)] = {'v': '100% loss', 'l': 'measured while blocked'}
        if any(t.get('h2_h8_control') for t in tests):
            m['{}|block|h2-h8|next'.format(c)] = {'v': '0% loss', 'l': 'measured control pair while blocked'}
    return m


def walk_section(data, summary):
    controls = (
        '<div class="walk-controls">'
        '<label>Controller<select id="w-ctrl"><option value="reactive">Reactive</option>'
        '<option value="proactive">Proactive</option></select></label>'
        '<label>Traffic from<select id="w-src">' + ''.join(
            '<option value="h{0}"{1}>h{0}</option>'.format(h, ' selected' if h == 1 else '') for h in range(1, 13)) +
        '</select></label>'
        '<label>Traffic to<select id="w-dst">' + ''.join(
            '<option value="h{0}"{1}>h{0}</option>'.format(h, ' selected' if h == 8 else '') for h in range(1, 13)) +
        '</select></label>'
        '<label>Packet<select id="w-phase"><option value="first">first packet (with ARP)</option>'
        '<option value="next">next packet (rules learned)</option></select></label>'
        '<label>Speed<select id="w-speed"><option value="0.8">slow</option><option value="1.6" selected>normal</option>'
        '<option value="3">fast</option><option value="8">very fast</option></select></label>'
        '<button class="play" id="w-play" type="button">▶ Play</button>'
        '<button class="ghost" id="w-reset" type="button">Reset</button></div>')
    conds = (
        '<div class="walk-conds"><div><h3>Links</h3>'
        '<label class="check"><input type="checkbox" id="w-l12-down"> s1–s2 link down</label>'
        '<label class="check"><input type="checkbox" id="w-l23-down"> s2–s3 link down</label>'
        '<p class="sub small">Or click a link between two switches in the topology.</p></div>'
        '<div><h3>Policy rules (priority 100) <span id="w-rcount"></span></h3><ul class="walk-rules" id="w-rules"></ul>'
        '<div class="walk-add"><select id="w-rtype" aria-label="Rule type"><option value="pair">Block host pair</option>'
        '<option value="link">Block switch link</option></select>'
        '<span id="w-rpair"><select id="w-ra" aria-label="First host"><option value="h1">h1</option><option value="h2">h2</option><option value="h3">h3</option><option value="h4">h4</option><option value="h5" selected>h5</option><option value="h6">h6</option><option value="h7">h7</option><option value="h8">h8</option><option value="h9">h9</option><option value="h10">h10</option><option value="h11">h11</option><option value="h12">h12</option></select> ↔ '
        '<select id="w-rb" aria-label="Second host"><option value="h1">h1</option><option value="h2">h2</option><option value="h3">h3</option><option value="h4">h4</option><option value="h5">h5</option><option value="h6">h6</option><option value="h7">h7</option><option value="h8" selected>h8</option><option value="h9">h9</option><option value="h10">h10</option><option value="h11">h11</option><option value="h12">h12</option></select>'
        '<label class="check"><input type="checkbox" id="w-rboth" checked> both directions</label></span>'
        '<span id="w-rlink" hidden><select id="w-rl" aria-label="Switch link"><option value="l12">s1 ↔ s2</option>'
        '<option value="l23">s2 ↔ s3</option></select></span>'
        '<button class="ghost" id="w-radd" type="button">Add rule</button></div>'
        '<div class="walk-add"><button class="ghost small" id="w-rpreset" type="button">Recorded experiment: block h1 ↔ h8</button>'
        '<button class="ghost small" id="w-rclear" type="button">Clear all rules (allow)</button></div></div>'
        '<details class="walk-matrix" open><summary>Block matrix — click a box to block or allow <b>from</b> (row) → <b>to</b> (column); '
        'click a host name to block or allow a whole row or column</summary><div class="matrix-wrap" id="w-matrix"></div></details></div>')
    side = (
        '<div class="walk-side"><div class="walk-stats">'
        '<div class="walk-stat"><b id="w-pi">0</b><span>Packet-In</span></div>'
        '<div class="walk-stat"><b id="w-fm">0</b><span>Flow-Mod</span></div>'
        '<div class="walk-stat"><b id="w-rtt">—</b><span id="w-rtt-l">first-packet RTT</span></div></div>'
        '<p class="walk-step" id="w-step" aria-live="polite"></p>'
        '<ol class="walk-log" id="w-log"></ol></div>')
    legend = ('<div class="walk-legend"><span><i style="background:var(--muted)"></i>ARP</span>'
              '<span><i style="background:var(--s-proactive)"></i>ICMP data</span>'
              '<span><i style="background:var(--s-reactive)"></i>Packet-In / Packet-Out</span>'
              '<span><i style="background:var(--good)"></i>Flow-Mod (rule installed)</span>'
              '<span><i style="background:var(--bad)"></i>dropped</span></div>')
    return ('<section id="walk"><h2>Packet walkthrough</h2>'
            '<p class="sub">Simulation of the two controllers\' logic on the project topology. Measured numbers from '
            '<code>results/</code> appear when a scenario matches the recorded experiment. Custom rules and link '
            'failures are what-if scenarios: the deployed <code>policy.txt</code> blocks only h1 ↔ h8.</p>'
            + controls + conds + '<div class="walk-grid"><div>' + topology_svg(walk=True) + legend + '</div>' + side +
            '</div><div class="walk-tables" id="w-tables"></div></section>')


def tile(title, r, p, unit=''):
    def cell(controller, value):
        return ('<div><div class="num">{}</div><div class="who"><span class="key s-{}"></span>{}</div></div>'
                .format(esc(value), controller, LABEL[controller]))
    return ('<div class="tile"><h3>{}</h3><div class="pair">{}{}</div></div>'
            .format(esc(title), cell('reactive', r), cell('proactive', p)))


def build_html(data, summary):
    r, p = summary['reactive'], summary['proactive']
    all_trials = data['reactive']['trials'] + data['proactive']['trials']

    # Approval badges. The node count is fixed by topology.py; policy status
    # comes from the saved ping tests.
    rows = policy_test_rows(data)
    statuses = [cell[0] for _, _, cells in rows for cell in cells]
    if 'fail' in statuses:
        policy_ok = 'fail'
    elif 'pass' in statuses:
        policy_ok = 'pass'
    else:
        policy_ok = 'missing'
    badges = [
        ('pass', '✓ 15 nodes: 12 hosts + 3 switches (≥ 10 required)'),
        (policy_ok, {'pass': '✓', 'fail': '✗', 'missing': '•'}[policy_ok] +
         ' Rules-based modification: live H1↔H8 block / allow'),
    ]

    tiles = ''.join([
        tile('First ping RTT (h1 → h8)', fmt(r['first_rtt'], 'ms'), fmt(p['first_rtt'], 'ms')),
        tile('Packet-In during the ping', fmt(r['ping_packet_in'], digits=1), fmt(p['ping_packet_in'], digits=1)),
        tile('Flow-Mod during the ping', fmt(r['ping_flow_mod'], digits=1), fmt(p['ping_flow_mod'], digits=1)),
        tile('Rules per switch at startup', fmt(r['startup_rules']), fmt(p['startup_rules'])),
    ])

    messages = grouped_bars([
        ('Startup Flow-Mods', {'reactive': r['startup_flow_mods'], 'proactive': p['startup_flow_mods']}),
        ('Packet-In during ping', {'reactive': r['ping_packet_in'], 'proactive': p['ping_packet_in']}),
        ('Flow-Mod during ping', {'reactive': r['ping_flow_mod'], 'proactive': p['ping_flow_mod']}),
    ], aria='Controller messages')

    timing_groups = []
    for policy in ('block', 'allow'):
        n = max(len((data[c]['timing'] or {}).get(policy, [])) for c in CONTROLLERS)
        for i in range(n):
            vals = {}
            for c in CONTROLLERS:
                seq = (data[c]['timing'] or {}).get(policy, [])
                vals[c] = seq[i] if i < len(seq) else None
            timing_groups.append(('{} {}'.format(policy.capitalize(), i + 1), vals))
    timing_chart = grouped_bars(timing_groups, unit='ms', aria='Policy update time')

    legend = ('<div class="legend"><span><span class="key s-reactive"></span> Reactive</span>'
              '<span><span class="key s-proactive"></span> Proactive</span></div>')

    comp = ''.join('<tr><td>{}</td><td>{}</td><td>{}</td></tr>'.format(esc(a), esc(b), esc(c))
                   for a, b, c in comparison_rows(summary))

    tests = ''.join(
        '<tr><td>{}</td><td>{}</td>{}</tr>'.format(
            esc(d), esc(e), ''.join('<td class="status {}">{} {}</td>'.format(
                s, {'pass': '✓', 'fail': '✗', 'missing': '–'}[s], esc(text)) for s, text in cells))
        for d, e, cells in rows)

    def rule_counts(controller, key):
        trials = [t for t in data[controller]['trials'] if t[key]]
        if not trials:
            return 'not captured'
        text = esc(' / '.join(str(v) for v in trials[-1][key]))
        if key == 'restored_policy_rules' and trials[-1].get('restored_source'):
            text += '<br><span class="sub">from <code>measure_policy.py</code> snapshot</span>'
        return text

    rule_rows = (
        '<tr><td>Policy drop rules per switch (s1 / s2 / s3) after <code>block</code></td><td>2 / 2 / 2</td><td>{}</td><td>{}</td></tr>'
        '<tr><td>Policy drop rules per switch after <code>allow</code></td><td>0 / 0 / 0</td><td>{}</td><td>{}</td></tr>'
    ).format(rule_counts('reactive', 'blocked_policy_rules'), rule_counts('proactive', 'blocked_policy_rules'),
             rule_counts('reactive', 'restored_policy_rules'), rule_counts('proactive', 'restored_policy_rules'))

    timing_rows = ''
    for c in CONTROLLERS:
        t = data[c]['timing'] or {}
        timing_rows += '<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>'.format(
            LABEL[c], ', '.join('{:.1f}'.format(v) for v in t.get('block', [])) or '—',
            ', '.join('{:.1f}'.format(v) for v in t.get('allow', [])) or '—',
            esc(data[c]['timing_dir'] or '—'))

    rtt_rows = ''
    for c in CONTROLLERS:
        for t in data[c]['trials']:
            if t['ping']:
                rtt_rows += '<tr><td>{} · {}</td><td>{}</td></tr>'.format(
                    LABEL[c], esc(t['name']), ', '.join('{:g}'.format(v) for v in t['ping']['rtts']))

    trial_rows = ''
    for c in CONTROLLERS:
        for t in data[c]['trials']:
            ping = t['ping'] or {}
            rtts = ping.get('rtts') or []
            trial_rows += '<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>'.format(
                LABEL[c], esc(t['name']), fmt(rtts[0] if rtts else None, 'ms'),
                fmt(statistics.mean(rtts[1:]) if len(rtts) > 1 else None, 'ms'),
                '{}/{}'.format(ping.get('received', '—'), ping.get('transmitted', '—')),
                fmt(t['ping_packet_in']), fmt(t['ping_flow_mod']))

    notes = ''.join('<p class="note"><strong>{} · {}:</strong> {}</p>'.format(
        LABEL[t['controller']], esc(t['name']), esc(t['notes'])) for t in all_trials if t['notes'])

    flow_data = {c: {} for c in CONTROLLERS}
    for c in CONTROLLERS:
        if data[c]['trials']:
            flow_data[c] = data[c]['trials'][-1]['tables']

    evidence = ''.join('<li><code>results/{}/</code></li>'.format(esc(t['name'])) for t in all_trials)
    evidence += ''.join('<li><code>results/{}/</code> (policy timing, {})</li>'.format(
        esc(data[c]['timing_dir']), LABEL[c]) for c in CONTROLLERS if data[c]['timing_dir'])

    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NPS Results Dashboard</title><style>{css}</style></head><body><main>
<div class="toolbar"><header><h1>Reactive vs Proactive Flow Installation</h1>
<p>CY4049 Network Protocols &amp; Standards · Ahmed Raza (22K-4780) &amp; Arslan Mir (23K-2085) · Ryu + OpenFlow 1.3 + Mininet</p></header>
<button class="theme" id="theme" type="button">Toggle theme</button></div>
<div class="badges">{badges}</div>

<div class="tiles">{tiles}</div>
{notes}

<section><h2>Topology</h2><p class="sub">The same network for both controllers: 3 OpenFlow switches in a line, 4 hosts each, one remote Ryu controller.</p>
{topology}</section>

{walk}

<section><h2>Round-trip time of each ping</h2>
<p class="sub">h1 → h8, 11 pings, first traffic of a fresh run. Log scale, because the reactive first ping is about 100× slower than every other reply.</p>
{legend}{rtt}
<details><summary>Show data</summary><div class="table-wrap"><table><tr><th>Run</th><th>RTT per ping (ms)</th></tr>{rtt_rows}</table></div></details></section>

<div class="two">
<section><h2>Controller messages</h2><p class="sub">Reactive works when traffic arrives; proactive does all its work when a switch connects.</p>
{legend}{messages}</section>
<section><h2>Policy update time</h2><p class="sub">Write to <code>policy.txt</code> → drop rules verified on all 3 switches (includes the 0.2 s polling interval).</p>
{legend}{timing}
<details><summary>Show data</summary><div class="table-wrap"><table><tr><th>Controller</th><th>Block (ms)</th><th>Allow (ms)</th><th>Source</th></tr>{timing_rows}</table></div></details></section>
</div>

<section><h2>Rules-based modification (policy tests)</h2>
<p class="sub">Writing <code>block</code> to <code>policy.txt</code> adds priority-100 drop rules (cookie <code>0xa108</code>) for H1↔H8 on every switch; <code>allow</code> removes only those rules. The controller keeps running throughout.</p>
<div class="table-wrap"><table><tr><th>Test</th><th>Expected</th><th>Reactive</th><th>Proactive</th></tr>{tests}{rule_rows}</table></div></section>

<section><h2>Full comparison</h2><p class="sub">Averaged over {rt} reactive and {pt} proactive trial(s).</p>
<div class="table-wrap"><table><tr><th>Metric</th><th>Reactive</th><th>Proactive</th></tr>{comp}</table></div>
<details><summary>Per-trial values</summary><div class="table-wrap"><table><tr><th>Controller</th><th>Trial</th><th>First RTT</th><th>Later RTT</th><th>Replies</th><th>Packet-In</th><th>Flow-Mod</th></tr>{trial_rows}</table></div></details>
</section>

<section><h2>Flow tables</h2><p class="sub">Captured with <code>ovs-ofctl dump-flows</code> from the latest trial of each controller.</p>
<div class="controls">
<select id="f-ctrl" aria-label="Controller"><option value="proactive">Proactive</option><option value="reactive">Reactive</option></select>
<select id="f-stage" aria-label="Stage"><option value="startup">At startup (before traffic)</option><option value="blocked">Policy: block</option><option value="restored">Policy: allow again</option></select>
<select id="f-switch" aria-label="Switch"><option>s1</option><option>s2</option><option>s3</option></select>
</div><p class="sub" id="f-cap"></p><pre id="f-out"></pre></section>

<section><h2>Findings</h2><ul>
<li><strong>Reactive</strong> pays at the first packet: it goes to the controller (Packet-In), which installs a rule (Flow-Mod) before forwarding. That round-trip is the slow first ping.</li>
<li><strong>Proactive</strong> pays once, when each switch connects, so traffic never reaches the controller and the first packet is as fast as the rest.</li>
<li>After the first packet both forward inside the switch, so later RTTs are similar.</li>
<li>Policy update times are similar because both controllers share the same policy code; most of the time is the polling interval and the flow-dump check.</li>
</ul>
<details><summary>Evidence files and limitations</summary><ul>{evidence}
<li>RTTs in a VM vary between runs; more trials give a fairer average.</li>
<li>First-ping RTT includes ARP and VM scheduling, not only controller processing.</li></ul></details>
</section>
</main><div id="tip" role="tooltip"></div>
<script type="application/json" id="flow-data">{flow_data}</script>
<script type="application/json" id="walk-data">{walk_data}</script>
<script>{js}</script></body></html>
""".format(
        css=CSS + WALK_CSS, js=JS + WALK_JS, walk=walk_section(data, summary),
        walk_data=json.dumps({'measured': walk_measured(data, summary)}).replace('</', '<\\/'),
        badges=''.join('<span class="badge {}">{}</span>'.format(s, esc(t)) for s, t in badges),
        tiles=tiles, notes=notes, topology=topology_svg(), legend=legend,
        rtt=rtt_chart(data), rtt_rows=rtt_rows, messages=messages, timing=timing_chart,
        timing_rows=timing_rows, tests=tests, rule_rows=rule_rows, comp=comp,
        rt=r['trials'], pt=p['trials'], trial_rows=trial_rows, evidence=evidence,
        flow_data=json.dumps(flow_data).replace('</', '<\\/'),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--terminal', action='store_true', help='print the summary instead of writing HTML')
    parser.add_argument('--output', default=str(BASE / 'dashboard.html'), help='HTML output path')
    args = parser.parse_args(argv)

    data = load_all()
    summary = {c: summarize(data[c]) for c in CONTROLLERS}
    if not any(data[c]['trials'] for c in CONTROLLERS):
        parser.error('no results/linux_<controller>_trial* folders found')
    if args.terminal:
        terminal(data, summary)
        return
    out = Path(args.output)
    out.write_text(build_html(data, summary), encoding='utf-8')
    print('Dashboard written:', out)


if __name__ == '__main__':
    main()
