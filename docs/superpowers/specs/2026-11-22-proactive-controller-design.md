# Proactive controller

Build Arsalan's proactive controller on `Proactive-Arsalan` for the existing
12-host, three-switch topology. Keep the reactive baseline and recorded results.

## Approach

Subclass `ReactiveController` to reuse logging, policy polling, exact policy
deletion, and OpenFlow error reporting. A standalone copy would duplicate those
behaviors; dynamic topology discovery is unnecessary for this fixed experiment.
Ryu's [loader](https://github.com/faucetsdn/ryu/blob/master/ryu/base/app_manager.py)
selects classes defined in the loaded module, and its
[handler registration](https://github.com/faucetsdn/ryu/blob/master/ryu/controller/handler.py)
uses the instance's methods, allowing overrides of the reactive handlers.

## Behavior and scope

- Install 12 destination-MAC forwarding rules on each known switch at connection.
  S1 reaches S2 through port 5; S2 reaches S1 through port 5 and S3 through port 6;
  S3 reaches S2 through port 5. Local hosts use ports 1–4.
- Flood Ethernet broadcasts on this loop-free topology for ARP; drop other
  unmatched traffic. Unexpected Packet-In events are logged and dropped without
  learning or reactive flow installation.
- Reuse the bidirectional H1/H8 priority-100 policy rules. Read startup policy
  before forwarding; missing or invalid startup policy starts blocked. Later
  invalid reads retain the previous valid state. Remove disconnected datapaths.
- Add a log filename class attribute to the reactive controller, preserving its
  default. Proactive logs go to `proactive_logs.csv`.
- Add `--controller reactive|proactive` to the existing timing script. Its default
  and reactive result naming remain unchanged; proactive results have their own
  prefix and copy the proactive log. Make import safe for tests.
- Add standard-library tests for emitted rules, all host-to-host routes, policy
  precedence and restoration, disconnection, startup policy, and measurement
  output selection. No new dependencies or fabricated live results.
- Document separate Linux runs and comparison steps. No topology changes,
  throughput framework, automatic installation, commit, or push in this step.

## Validation limits

Local tests use small Ryu/OpenFlow boundary doubles because Ryu and Mininet are
absent on this Windows host. They verify our generated messages and routing
logic, not the Ryu runtime, Open vSwitch, or real packet latency. Linux live
validation remains necessary; cold-start RTT also includes ARP and scheduling.
