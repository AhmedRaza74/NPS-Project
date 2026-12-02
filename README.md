<div align="center">

# NPS · Software-Defined Networking

**Reactive and proactive forwarding on one shared network.**

A Network Protocols & Standards project built with Ryu, OpenFlow 1.3, and Mininet.

<p>
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&amp;logo=python&amp;logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&amp;logo=linux&amp;logoColor=black" alt="Linux" />
  <img src="https://img.shields.io/badge/Ryu-0F172A?style=for-the-badge" alt="Ryu controller" />
  <img src="https://img.shields.io/badge/Mininet-0F766E?style=for-the-badge" alt="Mininet" />
  <img src="https://img.shields.io/badge/Open_vSwitch-334155?style=for-the-badge" alt="Open vSwitch" />
  <img src="https://img.shields.io/badge/OpenFlow-1.3-0369A1?style=for-the-badge" alt="OpenFlow 1.3" />
</p>

**12 hosts** &nbsp;·&nbsp; **3 switches** &nbsp;·&nbsp; **2 forwarding strategies**

[Overview](#overview) · [Topology](#topology) · [Controllers](#controllers) · [Run](#run) · [Testing](#testing) · [Results](#results)

</div>

> **Validation status:** All 23 local tests pass (Ryu/OpenFlow boundary doubles).
> Both controllers were also validated live in the Mininet VM on 2026-11-28:
> `pingall` 132/132 and the H1↔H8 policy passed for each. See [RESULTS.md](RESULTS.md).

## Overview

This project explores when an SDN controller should install forwarding rules:
after traffic arrives, or before hosts start communicating. Both implementations
use the same fixed topology and support a live, bidirectional H1 ↔ H8 policy.

| Capability | Implementation |
|---|---|
| Reactive forwarding | Learn source MAC locations from Packet-In events; install rules once the destination port is known |
| Proactive forwarding | Preinstall routes to all 12 destination MACs when a known switch connects |
| Live policy changes | Read `allow` or `block` from `policy.txt` every 0.2 seconds, without restarting the controller |
| Controller visibility | CSV records of handled Packet-In events and sent Flow-Mod messages, with cumulative counts |
| Policy measurement | Time a policy-file change until matching flow-table state is observed on all three switches |

## Topology

```mermaid
flowchart TB
    C["Ryu controller<br/>Reactive or proactive"]
    subgraph Network["Mininet data plane"]
        direction LR
        S1["s1 · DPID 1"] ---|"port 5 ↔ port 5"| S2["s2 · DPID 2"]
        S2 ---|"port 6 ↔ port 5"| S3["s3 · DPID 3"]
    end
    C -. "OpenFlow 1.3" .-> S1
    C -.-> S2
    C -.-> S3
    S1 --- H1["h1–h4"]
    S2 --- H2["h5–h8"]
    S3 --- H3["h9–h12"]
    classDef controller fill:#0f172a,color:#ffffff,stroke:#334155
    classDef switch fill:#e0f2fe,color:#0c4a6e,stroke:#0284c7
    classDef hosts fill:#f1f5f9,color:#0f172a,stroke:#94a3b8
    class C controller
    class S1,S2,S3 switch
    class H1,H2,H3 hosts
```

| Switch | Attached hosts | Host addresses | Host-facing ports |
|---|---|---|---|
| `s1` | `h1`–`h4` | `10.0.0.1`–`10.0.0.4` | 1–4 |
| `s2` | `h5`–`h8` | `10.0.0.5`–`10.0.0.8` | 1–4 |
| `s3` | `h9`–`h12` | `10.0.0.9`–`10.0.0.12` | 1–4 |

All hosts use `/24`. MACs are deterministic: host N uses
`00:00:00:00:00:NN`, with the final byte in hexadecimal. The topology is
loop-free, and switches use OpenFlow 1.3 with secure fail mode. Proactive routes
are tied to these switch IDs and ports.

## Controllers

| Behavior | Reactive | Proactive |
|---|---|---|
| Entry point | [`reactive_controller.py`](reactive_controller.py) | [`proactive_controller.py`](proactive_controller.py) |
| Forwarding setup | On demand, after destination learning | At switch connection, using the known topology |
| Forwarding match | Input port, source MAC, and destination MAC | Destination MAC |
| Unknown destinations | Flooded after a Packet-In | Dropped by the table-miss rule |
| Ethernet broadcasts | Flooded through controller handling | Flooded by a preinstalled rule for ARP |
| Packet-In handling | Learn, decide, and forward the triggering packet | Log and drop unexpected events; no learning or reactive fallback |
| H1 ↔ H8 policy | Supported | Supported through shared policy code |
| CSV output | `reactive_logs.csv` | `proactive_logs.csv` |

The proactive class extends the reactive controller to reuse policy polling,
logging, flow installation, and OpenFlow error reporting. A separate
[`reactive_controller_baseline.py`](reactive_controller_baseline.py) provides
reactive forwarding **without policy support**.

### Flow priorities

| Priority | Purpose | Where used |
|---|---|---|
| `100` | Drop H1 → H8 and H8 → H1 while blocked | Both policy controllers |
| `10` | Forward known unicast traffic | Both controllers |
| `1` | Flood Ethernet broadcasts | Proactive |
| `0` | Table miss: send to controller or drop | Reactive / proactive respectively |

On a fresh switch in proactive `allow` mode, expect **14 installed entries**:
12 destination rules, one broadcast rule, and one table-miss drop rule. Blocking
adds two policy entries per switch. Startup also sends two policy-delete
messages per switch in `allow` mode; messages sent and entries installed are
different counts.

## Run

Use a **Linux VM or Linux machine** with Python 3, Ryu, Mininet, and Open vSwitch
installed. Run only one controller at a time. The full
[Linux VM testing guide](docs/linux-testing-guide.md) includes tool checks,
expected outcomes, troubleshooting, and commands for saving evidence.

### 1. Get the project

```bash
git clone https://github.com/AhmedRaza74/NPS-Project.git
cd NPS-Project
```

Both controllers are available on `main`. Development continues on
`Proactive-Arsalan`. For an existing checkout, preserve any local edits before
pulling updates.

### 2. Start one controller · Terminal A

From the project directory, activate your Ryu environment if needed, then run:

```bash
printf 'allow\n' > policy.txt
ryu-manager --ofp-tcp-listen-port 6653 proactive_controller.py
```

To run the reactive experiment instead, use this command in place of the last
line:

```bash
ryu-manager --ofp-tcp-listen-port 6653 reactive_controller.py
```

The repository does not pin a tested Ryu dependency stack. Use a compatible
environment; the local test interpreter can be separate from the controller's.

### 3. Start Mininet · Terminal B

From the same project directory, clean up the previous Mininet experiment and
start this topology. Cleanup must happen before the new experiment starts.

```bash
sudo mn -c
sudo mn --custom topology.py --topo nps --controller remote,ip=127.0.0.1,port=6653
```

Wait for all three switches to connect. Both the controller and switches run
inside the same VM, so they communicate through `127.0.0.1:6653`.

### 4. Inspect and test

In another normal Linux terminal, inspect the rules before generating traffic:

```bash
sudo ovs-ofctl -O OpenFlow13 dump-flows s1
sudo ovs-ofctl -O OpenFlow13 dump-flows s2
sudo ovs-ofctl -O OpenFlow13 dump-flows s3
```

At the **`mininet>` prompt** in Terminal B:

```text
h1 ping -n -c 11 h8
pingall
```

Use the first command as the first host traffic of a fresh trial. Record the
first reply's RTT separately from later replies; running `pingall` first warms
ARP caches and reactive flow tables. In `allow` mode, the live acceptance target
for `pingall` is **0% dropped across 132 directed host pairs**.

### 5. Change the policy

In a normal Linux terminal, from the project directory:

```bash
printf 'block\n' > policy.txt
sleep 1
```

Then at **`mininet>`**:

```text
h1 ping -n -c 3 -W 1 h8
h8 ping -n -c 3 -W 1 h1
h2 ping -n -c 3 -W 1 h8
```

Both H1/H8 directions should fail; H2/H8 should still work. Restore access in
the normal terminal, wait for the update, and repeat the H1/H8 tests:

```bash
printf 'allow\n' > policy.txt
sleep 1
```

Policy rules use priority `100` and cookie `0xa108`. Unblocking deletes only the
matching policy entries. Proactive startup defaults to blocked if its policy
file is missing or invalid; later invalid reads retain the previous state.
The policy matches a unicast Ethernet MAC pair and is intended for this lab.

### 6. Measure policy updates

With Mininet and the selected controller still running, use **one** command:

```bash
# Proactive controller running:
sudo python3 measure_policy.py --controller proactive

# Reactive controller running (also the default when the flag is omitted):
sudo python3 measure_policy.py --controller reactive
```

The script performs three block/allow cycles, checking all three switch tables
after each change. It writes six timings, 21 flow-table snapshots, and a copy of
the selected controller's CSV into a new result directory:

| Controller | Output directory |
|---|---|
| Reactive | `results/policy_timing_<timestamp>/` |
| Proactive | `results/proactive_policy_timing_<timestamp>/` |

Select the controller actually running: an old log file does not establish its
identity. After the experiment starts, the script attempts to restore the policy
file to `allow` even on failure; switch recovery still needs a running controller.

To stop, enter `exit` at `mininet>`, stop Ryu with **Ctrl+C**, save the logs, and
run `sudo mn -c` in a normal terminal.

## Testing

The standard-library suite needs **Python 3.11+** and runs without Ryu, Mininet,
or Open vSwitch installed:

```bash
python3 -m unittest discover -s tests -v
```

The latest local run passed **23 tests** (including the dashboard parsers), covering all 132 directed host routes,
broadcast and table-miss behavior, policy precedence and polling, startup
policy handling, disconnect cleanup, log isolation, and measurement outputs.

These checks use small boundary doubles. They do not validate real Ryu event
dispatch, Open vSwitch behavior, packet delivery, or VM performance. Follow the
[live testing guide](docs/linux-testing-guide.md) for that validation.

## Results

**Live comparison (2026-11-28):** one fresh trial per controller in the Mininet
VM. See [RESULTS.md](RESULTS.md) for the full write-up.

| | Reactive | Proactive |
|---|---:|---:|
| First ping RTT | 58.1 ms | 0.375 ms |
| Packet-In / Flow-Mod during the ping | 7 / 4 | 0 / 0 |
| Startup Flow-Mods | 3 | 48 |
| `pingall` | 132/132 | 132/132 |

Evidence: `results/linux_reactive_trial01/`, `results/linux_proactive_trial01/`,
and the two `*policy_timing_20261128_*` folders.

### Dashboard

`dashboard.py` reads `results/` and shows everything in one place: approval
checks, topology, RTT per ping, controller messages, policy tests and timing, a
comparison table, and a flow-table viewer. It needs only the standard library
(Python 3.8+), and the page works offline.

Its **Packet walkthrough** section animates packets on the topology: choose the
controller, any source and destination host (h1–h12) and first or next packet,
then press Play. It shows Packet-In and Flow-Mod messages travelling to and from
the controller, rules appearing in each switch's flow table, and packets being
dropped by priority-100 policy rules.

In the same section you can build what-if scenarios for both controllers:

- **Policy rules:** block any host pair (one way or both ways, e.g. h5 ↔ h8) or
  all traffic between two switches (s1 ↔ s2, s2 ↔ s3); remove a rule to allow
  the traffic again. "Recorded experiment" restores the h1 ↔ h8 block.
- **Block matrix:** a 12 × 12 grid of from → to host pairs. Click a box to block
  or allow that direction, or a host name to block or allow its whole row (all
  traffic from it) or column (all traffic to it).
- **Link failures:** take the s1–s2 or s2–s3 link down with the checkboxes or by
  clicking the link in the topology.

This is a simulation of the controllers' logic. Measured RTTs and message counts
appear when a scenario matches the recorded experiment; the deployed
`policy.txt` still blocks only h1 ↔ h8.

```bash
python3 dashboard.py              # writes dashboard.html; open it in a browser
python3 dashboard.py --terminal   # prints the same summary in the terminal
```

New trial folders named `results/linux_<reactive|proactive>_trialNN/` are
picked up and averaged automatically. Mininet's `pingall` output is not saved by
the CLI, so copy its final lines into `pingall.txt` in the trial folder. An
optional `notes.txt` is shown on the dashboard.

### Earlier reactive evidence

| Directory | Saved evidence |
|---|---|
| [`results/baseline/`](results/baseline/) | Controller log, post-traffic switch tables, and a topology snapshot |
| [`results/performance/trial01/`](results/performance/trial01/) | Ping output, before/after logs, switch tables, and a JSON summary |
| [`results/policy/`](results/policy/) | Controller log and selected blocked/unblocked flow tables |
| [`results/policy_timing_20261105_061744/`](results/policy_timing_20261105_061744/) | Three block/allow timing cycles, table snapshots, and controller log |

The saved performance trial reports **45.9 ms** for the first ping and
**0.1997 ms** mean RTT for subsequent replies, with 11 replies received. These
are historical reactive measurements from one trial, not a proactive benchmark
or a reproduced performance claim. See the
[summary](results/performance/trial01/summary.json) and
[raw ping output](results/performance/trial01/ping.txt).

For the comparison, repeat fresh trials with both controllers using the same
VM resources and traffic sequence. Keep startup Flow-Mod counts separate from
counts generated during traffic. First-ping RTT includes ARP and VM scheduling;
policy timings include polling and flow-dump overhead and establish observed
flow-table state rather than packet outage duration.

**Preserve each trial's logs before restarting Ryu:** startup overwrites the
controller's CSV.

## Repository map

```text
NPS-Project/
├── proactive_controller.py          # Static routes + shared live policy
├── reactive_controller.py           # MAC learning + live policy + shared helpers
├── reactive_controller_baseline.py  # Reactive forwarding without policy
├── topology.py                     # Fixed host addresses and switch ports
├── policy.txt                      # allow / block
├── measure_policy.py               # Policy-file → observed switch-state timing
├── dashboard.py                    # results/ → dashboard.html or terminal summary
├── RESULTS.md                      # Live reactive vs proactive comparison
├── reactive_logs.csv               # Saved log; overwritten by reactive runs
├── tests/                          # Standard-library behavioral checks
├── docs/
│   ├── linux-testing-guide.md       # VM walkthrough and evidence checklist
│   └── superpowers/                # Implementation design and plan
├── report/                         # Final report (NPS_Final_Report.docx / .pdf)
└── results/                        # Saved experiment evidence
```

## Contributors

| Contributor | Responsibility |
|---|---|
| **Ahmed Raza** | Reactive controller |
| **Arsalan Mir** | Proactive controller |

Built for **Network Protocols & Standards**.
