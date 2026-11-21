# NPS-Project

SDN project for **CY4049 (Network Protocols & Standards)**: a Ryu OpenFlow 1.3 reactive controller running on a Mininet topology of 12 hosts and 3 switches.

## Features
- **Reactive forwarding:** learns MAC addresses from Packet-In messages and installs flows on demand
- **Live policy:** traffic between H1 and H8 can be blocked or allowed by editing `policy.txt` (`allow` / `block`), no controller restart needed
- **Logging:** every Packet-In and Flow-Mod is written to `reactive_logs.csv`
- **Measurement:** `measure_policy.py` times how long a policy change takes to show up in the switch flow tables

## Files
| File | Purpose |
|---|---|
| `reactive_controller.py` | Ryu controller (reactive forwarding + policy) |
| `reactive_controller_baseline.py` | Baseline version without policy, for comparison |
| `topology.py` | Mininet topology (12 hosts, 3 switches) |
| `policy.txt` | Current policy: `allow` or `block` |
| `measure_policy.py` | Policy update timing experiment |
| `results/` | Measurement output |

## How to run
1. Start the controller:
   ```bash
   ryu-manager reactive_controller.py
   ```
2. Start the topology:
   ```bash
   sudo mn --custom topology.py --topo nps --controller remote,ip=127.0.0.1,port=6653
   ```
3. Test connectivity: `pingall`
4. Block H1 <-> H8: `echo block > policy.txt`, then `h1 ping -c 3 h8` (should fail). Restore with `echo allow > policy.txt`.
5. Measure policy timing (while Mininet is running): `sudo python3 measure_policy.py`

## Requirements
Python 3, Ryu, Mininet, Open vSwitch (`ovs-ofctl`)

## Authors
- Ahmed Raza (reactive controller)
- Proactive flow installation: *to be added by teammate*
