# Linux VM testing guide — Arsalan's proactive controller

These steps test the current implementation; the expected results below are
acceptance criteria, not results already measured on Linux.

## 1. Get the proactive branch into the VM

Use the `Proactive-Arsalan` branch, which contains the proactive controller and
this guide. For a fresh checkout inside the VM:

```bash
git clone --branch Proactive-Arsalan https://github.com/AhmedRaza74/NPS-Project.git ~/NPS-Project
cd ~/NPS-Project
git branch --show-current
```

Expected branch: `Proactive-Arsalan`. The proactive implementation is also
available on `main` after the merge; use `Proactive-Arsalan` for ongoing changes.
If `~/NPS-Project` already exists, keep it and use a different new directory name
for the clone, adjusting the later `cd` commands accordingly.

Alternatively, use your VM's shared folder, drag-and-drop, or a USB drive to
copy the current Windows project from
`D:\Semester 07\Network and Protocol\Project` to a normal directory in Linux,
such as `~/NPS-Project`. Include at least:

```text
proactive_controller.py
reactive_controller.py
reactive_controller_baseline.py
topology.py
measure_policy.py
policy.txt
README.md
tests/
docs/
```

If you copy `.git` as well, confirm `git branch --show-current` says
`Proactive-Arsalan`; make any Git changes only on that branch. A source-only
copy does not have Git branch information.

All commands below run **inside the VM**. The controller and switches run in
the same VM, so controller address `127.0.0.1` is correct; no Windows IP or VM
port forwarding is needed for this connection.

## 2. Check the VM's tools

Open three Linux terminals: **A = controller**, **B = Mininet**, **C = checks**.
In each terminal, enter the project directory:

```bash
cd ~/NPS-Project
```

In Terminal C:

```bash
cat /etc/os-release
python3 --version
mn --version
ovs-ofctl --version
ryu-manager --version
sudo ovs-vsctl show
```

All tools should run; `ovs-vsctl show` should connect to the OVS database. If
Ryu is in a virtual environment, activate that environment in Terminal A before
using `ryu-manager`. Ryu is not needed in the interpreter that runs the timing
script, which uses only the standard library and `ovs-ofctl`.

If any tool is missing or Ryu produces a traceback, resolve setup first. Record
the OS version, Python version, and complete error rather than assuming the
controller is faulty. This repository does not yet pin a tested Ryu dependency
stack for your VM. See [Ryu's installation documentation](https://ryu.readthedocs.io/en/latest/getting_started.html).

Optional local checks, using **Python 3.11 or newer**:

```bash
python3 -m unittest discover -s tests -v
```

Expected: **23 tests pass**. These use boundary doubles and do not replace the
live tests below. An older controller Python does not need to be upgraded just
to run these tests; use a separate interpreter if needed.

## 3. Start a fresh proactive trial

Do this with no previous Mininet/controller experiment running. In Terminal C:

```bash
mkdir -p results/linux_proactive_trial01
sudo mn -c
printf 'allow\n' > policy.txt
```

`mn -c` cleans up the previous Mininet experiment, so do not use it while another
experiment needs to stay running.

In Terminal A:

```bash
ryu-manager --ofp-tcp-listen-port 6653 proactive_controller.py 2>&1 | tee results/linux_proactive_trial01/controller.txt
```

Keep this terminal running. In Terminal B:

```bash
sudo mn --custom topology.py --topo nps --controller remote,ip=127.0.0.1,port=6653
```

Wait for the `mininet>` prompt and for the controller to log flows for switch
IDs **1, 2, and 3**. At the **Mininet prompt** in Terminal B:

```text
nodes
net
```

Expected: hosts **h1–h12**, switches **s1–s3**, and links **s1–s2–s3** with four
hosts per switch. Save a screenshot. Do not send pings yet.

## 4. Verify rules exist before host traffic

In Terminal C:

```bash
sudo ovs-ofctl -O OpenFlow13 dump-flows s1 | tee results/linux_proactive_trial01/s1_startup.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s2 | tee results/linux_proactive_trial01/s2_startup.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s3 | tee results/linux_proactive_trial01/s3_startup.txt
cp proactive_logs.csv results/linux_proactive_trial01/log_before_ping.csv
```

Expected on **each** fresh switch while policy is `allow`:

| Priority | Rules | Purpose |
|---|---:|---|
| 10 | 12 | Forward to each host's destination MAC |
| 1 | 1 | Flood `ff:ff:ff:ff:ff:ff` broadcasts for ARP |
| 0 | 1 | Drop unmatched traffic |

There should be **14 flow-table entries per switch** and no priority-100 policy
drops. The log also counts two policy-delete Flow-Mod messages per switch at
startup; those delete messages do not create extra entries.

If rules are absent, check Terminal A and the troubleshooting section before
continuing.

## 5. Measure the first ping and later pings

Make this the **first host traffic of the fresh trial**. In Terminal B, at
`mininet>`:

```text
h1 ping -n -c 11 h8 | tee results/linux_proactive_trial01/ping.txt
```

Expected: replies from H8, ideally **11 received, 0% packet loss**. Record the
first reply's `time=...` separately from the mean of replies 2–11. The summary
at the bottom includes all replies, so it is not the later-reply mean. Record
any loss or missing first reply rather than silently excluding it.

Immediately afterward, in Terminal C:

```bash
cp proactive_logs.csv results/linux_proactive_trial01/log_after_ping.csv
tail -n 1 results/linux_proactive_trial01/log_before_ping.csv
tail -n 1 results/linux_proactive_trial01/log_after_ping.csv
```

The last two CSV columns are cumulative `packet_in_count` and `flow_mod_count`.
Subtract the before values from the after values. Proactive forwarding should
need **zero additional Packet-In events and zero additional Flow-Mod messages**
for these pings when the initial rules are ready and the policy is unchanged.
No new log row is expected when traffic is handled entirely by the switches.

Do not run `pingall` before this test; it warms caches and the reactive flows.
First-ping RTT includes ARP and VM scheduling, so it is not pure controller
processing time and proactive is not guaranteed to win every individual trial.

## 6. Test all-host connectivity

In Terminal B, at `mininet>`:

```text
pingall
```

Expected while policy is `allow`: **0% dropped**, with all **132 directed host
pairs** reachable. Save a screenshot of the final summary.

## 7. Test blocking in both directions

In Terminal C:

```bash
printf 'block\n' > policy.txt
sleep 1
sudo ovs-ofctl -O OpenFlow13 dump-flows s1 | tee results/linux_proactive_trial01/s1_blocked.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s2 | tee results/linux_proactive_trial01/s2_blocked.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s3 | tee results/linux_proactive_trial01/s3_blocked.txt
```

Expected: each switch has **two extra priority-100 rules** with
`cookie=0xa108` and `actions=drop`, matching H1/H8 in opposite directions.

In Terminal B, at `mininet>`:

```text
h1 ping -n -c 3 -W 1 h8 | tee results/linux_proactive_trial01/h1_h8_blocked.txt
h8 ping -n -c 3 -W 1 h1 | tee results/linux_proactive_trial01/h8_h1_blocked.txt
h2 ping -n -c 3 -W 1 h8 | tee results/linux_proactive_trial01/h2_h8_control.txt
```

Expected: **100% loss** for the two H1/H8 tests; **0% loss** for H2/H8. The
unrelated host pair is the control check showing other forwarding still works.

## 8. Restore access

In Terminal C:

```bash
printf 'allow\n' > policy.txt
sleep 1
sudo ovs-ofctl -O OpenFlow13 dump-flows s1 | tee results/linux_proactive_trial01/s1_restored.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s2 | tee results/linux_proactive_trial01/s2_restored.txt
sudo ovs-ofctl -O OpenFlow13 dump-flows s3 | tee results/linux_proactive_trial01/s3_restored.txt
```

Expected: the priority-100 policy rules disappear while forwarding rules stay.
In Terminal B, at `mininet>`:

```text
h1 ping -n -c 3 -W 1 h8 | tee results/linux_proactive_trial01/h1_h8_restored.txt
h8 ping -n -c 3 -W 1 h1 | tee results/linux_proactive_trial01/h8_h1_restored.txt
```

Expected: both directions work again, without restarting the controller.

## 9. Measure policy update timing

Leave Mininet and the controller running. In Terminal C:

```bash
sudo python3 measure_policy.py --controller proactive
```

Expected: six timings (**three block and three allow**) and the two averages.
The output directory is printed as `results/proactive_policy_timing_<timestamp>`.
It contains `policy_timing.csv`, flow-table snapshots, and `proactive_logs.csv`.
Record that directory name with this trial's results.

The script verifies policy rules on all three switches; it does not measure
packet outage duration. Times include the controller's 0.2-second polling
interval and the flow-dump overhead. It restores the file to `allow`; verify
H1/H8 connectivity again afterward with the controller still running.

## 10. Save evidence and stop cleanly

First, in Terminal B, at `mininet>`:

```text
exit
```

Then stop the controller in Terminal A with **Ctrl+C**. In Terminal C:

```bash
cp proactive_logs.csv results/linux_proactive_trial01/proactive_logs.csv
printf 'allow\n' > policy.txt
sudo mn -c
```

The controller overwrites its root CSV every time it starts. Keep the copied
trial logs, ping outputs, flow dumps, screenshots, controller output, and the
timestamped timing directory before starting another trial.

## 11. Compare with Ahmed's reactive controller

Repeat steps 3–10 using these substitutions **everywhere**:

| Proactive trial | Reactive trial |
|---|---|
| `results/linux_proactive_trial01` | `results/linux_reactive_trial01` |
| `proactive_controller.py` | `reactive_controller.py` |
| `proactive_logs.csv` | `reactive_logs.csv` |
| `--controller proactive` | `--controller reactive` |

For this policy comparison use `reactive_controller.py`, which has the same
policy feature; `reactive_controller_baseline.py` has no policy support.

The reactive startup table is different: expect its priority-0 rule to send
unmatched packets to the controller, with forwarding rules learned after
traffic. The proactive startup count and zero-Packet-In expectation do not
apply to the reactive run. Connectivity and policy pass criteria stay the same.

Use at least **three fresh trials per controller**, changing folder suffixes
to `trial02` and `trial03`. Stop both processes and clean Mininet between trials.
Keep the same VM resources, commands, and test order. Compare:

| Metric | What to record |
|---|---|
| First-ping RTT | First observed ICMP reply per fresh run; record missing replies |
| Later RTT | Mean RTT of successful replies 2–11 |
| Loss | Transmitted and received counts |
| Startup controller work | Flow-Mod count before the first ping |
| Traffic controller work | Packet-In and Flow-Mod before/after differences |
| Policy update time | Block and allow timings and averages from the CSV |

Report measured results even when they differ from expectations. Passing local
tests does not establish live connectivity, and a faster single ping does not
establish a general performance advantage.

## Troubleshooting

| Symptom | Check |
|---|---|
| `ryu-manager: command not found` | Activate the Ryu virtual environment or complete the VM's Ryu setup |
| Ryu startup traceback | Save the full traceback and OS/Python versions; resolve dependency compatibility before testing |
| Cannot connect to OVS database | Check the Open vSwitch service; on Ubuntu, `sudo service openvswitch-switch start`, then retry `sudo ovs-vsctl show` |
| All pings fail | Check controller errors, all three switch connections, flow tables, and `cat policy.txt` |
| Port 6653 already in use | Check `sudo ss -ltnp 'sport = :6653'`; stop your previous controller in its own terminal |
| Switches do not connect | Check `sudo ovs-vsctl show`: controller should be `tcp:127.0.0.1:6653`; confirm Ryu listens on that port |
| Policy timing times out | Check the selected controller is running, all switches exist, and policy updates appear in Terminal A |
| Test suite fails on `enterContext` | Run the local tests with Python 3.11+; this is separate from live forwarding |

Mininet's [official walkthrough](https://mininet.org/walkthrough/) covers host
commands, custom topologies, remote controllers, and cleanup.
