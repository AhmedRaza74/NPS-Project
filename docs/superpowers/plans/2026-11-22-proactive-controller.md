# Proactive Controller Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement inline.

**Goal:** Add proactive forwarding and comparable policy measurements.
**Architecture:** Subclass existing reactive controller; override forwarding,
reuse policy and logging, and parameterize measurement log selection.
**Tech Stack:** Python standard library, Ryu, OpenFlow 1.3, Mininet, Open vSwitch.
**Spec:** `docs/superpowers/specs/2026-11-22-proactive-controller-design.md`

## Global constraints

- Work only on `Proactive-Arsalan`; keep reactive defaults and existing results.
- No new dependencies; live Linux results must be measured, not simulated.

## Review focus

Wrong interswitch ports, accidental reactive fallback, blocked startup traffic,
stale disconnected datapaths, and copying the wrong controller log are covered
by the checks below. Hardware/runtime behavior needs a live Linux run.

## Task 1: Controller and behavioral checks

Files: create `proactive_controller.py`, `tests/test_proactive_controller.py`,
`tests/ryu_doubles.py`, `tests/__init__.py`; modify `reactive_controller.py`.

- [x] Write unittest checks for all 132 directed host routes using literal link
      mappings, broadcast and table-miss actions, no Packet-In learning, initial
      block/allow/invalid policy, live block/unblock, and disconnect/reconnect.
- [x] Run `python -m unittest discover -s tests -v`; confirm missing controller.
- [x] Add `LOG_FILENAME` to the existing controller. Implement proactive switch
      and packet handlers, startup policy read, and disconnect cleanup.
- [x] Run the controller checks and confirm expected rules and log isolation.

## Task 2: Measurements and run guide

Files: modify `measure_policy.py`, `README.md`; create `tests/test_measure_policy.py`.

- [x] Test default reactive and explicit proactive output selection in temporary
      directories, and policy restoration after a measurement failure.
- [x] Confirm the new interface fails before implementing `main(argv=None)` and
      `change_policy(value, label, output_dir)` with controller selection.
- [x] Run all unittests and syntax checks; inspect the final branch and diff.
- [x] Document controller startup on port 6653, clean topology, cold/warm pings,
      policy checks, timing commands, and limitations. Report live tests pending.

## Execution record

- Task 1: complete. Ten initial tests failed with the missing controller, then
  passed after implementation. Two additional checks cover actual policy-file
  polling and retention of the last valid policy.
- Task 2: complete. Four initial tests failed with the old import-time experiment
  and missing `main`, then passed after the measurement update.
- Verification: 16 tests passed; syntax compilation, CLI help, and `git diff
  --check` passed. Branch remains `Proactive-Arsalan`; no commit or push.
- Live validation pending: Ryu/Mininet are absent from the Windows interpreter;
  WSL lists only `docker-desktop`, which was left unchanged.
- Final independent review: no important correctness findings; reviewer also
  ran all 16 tests successfully. Minor test-version ambiguity addressed by
  documenting Python 3.11+ for local tests in the README.
