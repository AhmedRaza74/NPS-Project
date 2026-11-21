# NPS-Project

SDN project for **(Network Protocols & Standards)**: reactive and proactive Ryu
OpenFlow 1.3 controllers on a shared Mininet topology of 12 hosts and 3 switches.

## Features
- **Reactive forwarding:** learns MAC addresses from Packet-In messages and installs flows on demand
- **Proactive forwarding:** installs destination-MAC rules for all 12 hosts when each switch connects; broadcasts are flooded for ARP and unknown unicast is dropped
- **Live policy:** traffic between H1 and H8 can be blocked or allowed by editing `policy.txt` (`allow` / `block`), no controller restart needed
- **Logging:** every handled Packet-In and sent Flow-Mod is written to `reactive_logs.csv` or `proactive_logs.csv`
- **Measurement:** `measure_policy.py` times how long a policy change takes to show up in the switch flow tables

## Files
| File | Purpose |
|---|---|
| `reactive_controller.py` | Ryu controller (reactive forwarding + policy) |
| `proactive_controller.py` | Proactive forwarding + shared policy; reuses the reactive controller's logging and policy code |
| `reactive_controller_baseline.py` | Baseline version without policy, for comparison |
| `topology.py` | Mininet topology (12 hosts, 3 switches) |
| `policy.txt` | Current policy: `allow` or `block` |
| `measure_policy.py` | Policy update timing experiment for either controller |
| `tests/` | Local standard-library checks with Ryu/OpenFlow boundary doubles |
| `results/` | Measurement output |

## How to run

For a VM walkthrough with exact commands, expected outcomes, and evidence to
save, see [Linux testing guide](docs/linux-testing-guide.md).

Run in a Linux environment with Ryu, Mininet and Open vSwitch installed. Use
separate terminals in this repository directory. Run one controller at a time.

1. Select an allowed starting policy and start **either** controller:
   ```bash
   echo allow > policy.txt
   # Ahmed's reactive controller:
   ryu-manager --ofp-tcp-listen-port 6653 reactive_controller.py
   # OR Arsalan's proactive controller:
   ryu-manager --ofp-tcp-listen-port 6653 proactive_controller.py
   ```
2. Clean any previous Mininet experiment, then start the topology:
   ```bash
   sudo mn -c
   sudo mn --custom topology.py --topo nps --controller remote,ip=127.0.0.1,port=6653
   ```
3. Wait for all three switches to connect. In another terminal, inspect startup
   rules before sending traffic:
   ```bash
   sudo ovs-ofctl -O OpenFlow13 dump-flows s1
   sudo ovs-ofctl -O OpenFlow13 dump-flows s2
   sudo ovs-ofctl -O OpenFlow13 dump-flows s3
   ```
   With the proactive controller and `allow`, each switch should have 12
   priority-10 destination rules, one priority-1 broadcast rule, and one
   priority-0 table-miss drop rule. No MAC learning is needed. Switch IDs and
   ports must match `topology.py`.
4. For a cold/warm ping comparison, make this the **first host traffic** in a
   fresh run. At the Mininet prompt:
   ```text
   h1 ping -c 11 h8
   pingall
   ```
   Record the first reply's RTT separately from the remaining replies. Do not
   run `pingall` first for this experiment: it warms ARP caches and reactive
   flow tables. First-ping RTT includes ARP, controller work, and scheduling;
   it is not a pure controller latency measurement.
5. In another terminal, set `echo block > policy.txt`. Allow the 0.2-second
   polling interval plus switch processing time, then at the Mininet prompt:
   ```text
   h1 ping -c 3 h8
   h8 ping -c 3 h1
   h2 ping -c 3 h8
   ```
   Both H1/H8 directions should fail, while H2/H8 should work. Set
   `echo allow > policy.txt`, wait for the update, and repeat the H1/H8 pings;
   they should work again. The policy targets their unicast Ethernet MAC pair;
   it is a lab forwarding policy, not host isolation or protection from spoofing.
6. Measure policy timing in the other terminal while Mininet and the selected
   controller are running:
   ```bash
   # Reactive (also the default without --controller):
   sudo python3 measure_policy.py --controller reactive
   # OR proactive:
   sudo python3 measure_policy.py --controller proactive
   ```
   The script performs three block/allow cycles, verifies the two policy rules
   on all three switches, and saves CSV timings, flow dumps, and the selected
   controller log. Reactive output uses `results/policy_timing_*`; proactive
   output uses `results/proactive_policy_timing_*`. It restores `policy.txt` to
   `allow` on completion or an experiment failure; switch restoration still
   depends on a running controller. Timing includes polling and flow-dump
   overhead and verifies flow tables, not end-to-end packet delivery. Select
   the controller actually running: a log left by an older run cannot prove
   which controller is currently active.

## Comparing the controllers

Repeat with the other controller using a clean Mininet topology and the same
traffic and policy sequence. Copy each controller's CSV into a separate trial
directory before restarting it: controller startup overwrites its log file.
Repeat fresh trials rather than drawing a conclusion from one ping run.

Compare first-ping RTT, mean RTT of later replies, startup Flow-Mod count,
Packet-In/Flow-Mod count changes during the same traffic, and policy timing.
Keep startup and traffic counts separate: proactive forwarding pays for its
rules at connection time. With fresh proactive tables, ordinary unicast and
ARP should not generate Packet-In events.

## Local checks and validation status

Use Python 3.11 or newer for the local test suite (`unittest.TestCase.enterContext`
is used). These tests can run separately from the Linux controller environment.

```bash
python3 -m unittest discover -s tests -v
```

These checks need only Python's standard library. They verify generated rules,
all 132 directed host-to-host routes, policy changes, logging, and measurement
output selection using small Ryu/OpenFlow doubles. They do **not** run Ryu,
Mininet, or Open vSwitch. Proactive live connectivity and performance have not
yet been verified. Existing committed measurements belong to the reactive
experiments; no proactive performance results are claimed.

## Requirements
Controller/runtime: Python 3, Ryu, Mininet, Open vSwitch (`ovs-ofctl`).
Local tests: Python 3.11 or newer.

## Authors
- Ahmed Raza (Reactive controller)
- Arsalan Mir (Proactive controller)
