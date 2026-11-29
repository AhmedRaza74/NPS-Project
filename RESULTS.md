# Live Results — Reactive vs Proactive (Trial 01)

Measured on 2026-11-28 in the Mininet VM (Ubuntu, Python 3.8.2, Mininet 2.3.0,
Ryu 4.30, Open vSwitch 2.13.1). Both controllers ran on the same 15-node topology
(12 hosts, 3 switches) with the same commands, in the same order.

Raw evidence:
- [`results/linux_proactive_trial01/`](results/linux_proactive_trial01/)
- [`results/linux_reactive_trial01/`](results/linux_reactive_trial01/)
- [`results/proactive_policy_timing_20261128_090118/`](results/proactive_policy_timing_20261128_090118/)
- [`results/policy_timing_20261128_090523/`](results/policy_timing_20261128_090523/) (reactive)

## Instructor's approval conditions

| Condition (14/10/2026) | Evidence | Status |
|---|---|---|
| Topology must have 10 or more nodes | Mininet `nodes`/`net`: h1–h12, s1–s3 (15 nodes) plus controller c0 | ✅ |
| Proper rules-based modification | Live H1↔H8 block/allow via `policy.txt`: priority-100 drop rules (cookie `0xa108`) added and removed on all 3 switches without restarting the controller, in both controllers | ✅ |

## Comparison

| Metric | Reactive | Proactive |
|---|---:|---:|
| Flow entries per switch at startup | 1 (table-miss → controller) | 14 (12 host routes + broadcast + drop) |
| Startup Flow-Mod messages (all switches) | 3 | 48 |
| **First ping RTT (h1 → h8)** | **58.1 ms** | **0.375 ms**¹ |
| Mean RTT, replies 2–11 | 0.122 ms | 0.090 ms |
| Ping loss (11 packets) | 0% | 0% |
| **Packet-In during the ping** | **7** | **0** |
| **Flow-Mod during the ping** | **4** | **0** |
| `pingall` | 0% dropped (132/132) | 0% dropped (132/132) |
| First ping after policy restore | 10.2 ms | 0.827 ms |

¹ The saved proactive `ping.txt` is the second h1→h8 run of that session. One
earlier h1→h8 run (not saved) had a max RTT of 0.863 ms, so the true first
packet was at most 0.863 ms. That is still far below reactive's 58.1 ms.

The proactive controller logged **zero Packet-In events for the entire trial**,
including `pingall` and the policy tests. All forwarding was done by the
pre-installed switch rules.

## Policy (rules-based modification)

| Test | Reactive | Proactive |
|---|---|---|
| Drop rules on each switch after `block` | 2 | 2 |
| h1 → h8 while blocked | 100% loss | 100% loss |
| h8 → h1 while blocked | 100% loss | 100% loss |
| h2 → h8 while blocked (control) | 0% loss | 0% loss |
| h1 → h8 after `allow` | 0% loss | 0% loss |
| h8 → h1 after `allow` | 0% loss ² | 0% loss |
| Drop rules after `allow` | 0 ² | 0 |

Time from writing `policy.txt` to verified flow state on all 3 switches
(`measure_policy.py`, 3 cycles each):

| | Reactive (ms) | Proactive (ms) |
|---|---:|---:|
| Block: trials 1 / 2 / 3 | 104.8 / 92.0 / 112.5 | 221.9 / 121.6 / 105.9 |
| **Block average** | **103.1** | **149.8** |
| Allow: trials 1 / 2 / 3 | 144.8 / 136.0 / 132.2 | 106.5 / 100.9 / 140.6 |
| **Allow average** | **137.7** | **116.0** |

² Captured later on 2026-11-28 in a fresh reactive session (new Mininet and
controller, policy `allow`): h8 → h1 had 0% loss with a 46.5 ms first reply while
the controller learned the path, and `s1–s3_restored.txt` show no policy rules.
The `measure_policy.py` snapshots from the main run
(`policy_timing_20261128_090523/trial3_allow_s1–s3.txt`) also show 0 policy rules.

## Interpretation

- **Reactive** pays at the first packet: it goes to the controller (Packet-In),
  which installs a rule (Flow-Mod) and forwards it. That round-trip is why the
  first ping took 58.1 ms and why 7 Packet-Ins and 4 Flow-Mods appeared.
- **Proactive** pays once at switch connection (48 Flow-Mods, 14 rules per
  switch), so traffic never reaches the controller and the first packet is as
  fast as the rest.
- After the first packet, both forward in the switch, so later RTTs are similar
  (about 0.1 ms).
- Policy update times are similar because both controllers share the same policy
  code. Most of the time comes from the 0.2 s `policy.txt` polling interval and
  the `ovs-ofctl dump-flows` check. It shows observed flow-table state, not the
  duration of a packet outage.

## Limitations

- One fresh trial per controller. The testing guide recommends three; RTTs in a
  VM vary between runs.
- First-ping RTT includes ARP resolution and VM scheduling, not only controller
  processing.
