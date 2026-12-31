# Component 2: Human Stress-Aware Input Interaction Engine

**Student:** L.T. Jayawardhana (IT23156760)  
**Research project:** J26-SE-334, Human Behavior-Aware Robustness Testing Framework for Mobile Applications

Testing tools tap the exact centre of a button at fixed intervals. People do not. This engine
operates an Android app the way an imperfect, sometimes frustrated person would: taps land off
centre, delays vary, swipes bend, and when the app hangs the virtual user gets impatient and the
next touches get worse.

## How one action works

```text
read the screen -> pick a target -> distort the touch by the current stress -> send it over ADB
      ^                                                                              |
      +---- update frustration, urgency, distraction <---- measure how the app reacted
```

## What is implemented

| Requirement (proposal, section 5.3) | Where |
|---|---|
| FR1 personas from YAML files | `personas/`, `models/profiles.py` |
| FR2 frustration, urgency and distraction as one stress value | `models/cognitive.py` |
| FR3 screen reading and target selection | `bridge/hierarchy.py`, `engine/explorer.py` |
| FR4 touch scatter (FFitts, rotated to the movement direction) | `models/spatial.py` |
| FR5 delays, hesitation, rage taps, touch duration | `models/timing.py` |
| FR6 curved swipes with tremor, overshoot and early release | `models/gesture.py`, `engine/scrolling.py` |
| FR7 touches by coordinate, never by element | `engine/events.py`, `bridge/adb_bridge.py`, `bridge/gesture_driver.py` |
| FR8 stress driven by how the app responds | `bridge/frame_probe.py`, `bridge/fault_monitor.py`, `engine/controller.py` |
| FR9 action-complete trigger for Component 3 | `bridge/oracle_client.py` |
| FR10 run log, shared database, trace for Component 4 | `engine/controller.py`, `engine/store.py` |
| FR11 same seed, same touches | one seed for hand and mind, `models/profiles.py` |

Two points differ from the proposal's wording. FR7 names Appium; touches go out over ADB instead.
FR8 names Component 1 as the source of the performance signals; this component measures them itself,
as agreed with Component 1's owner.

## Known limits

- The size of the stress response is mostly an assumption. The tap scatter at rest is checked against
  published data (EXP-03); behaviour under stress is not validated with people.
- Whether the stress coupling finds more failures is **not shown yet**. The real sessions of the
  ablation (EXP-02) and of the comparison with other tools (EXP-01) have not taken place.
  `run_simulated_exp02.py` produces simulated data; its output is not a result.
- An app that answers a tap at once and then waits for the network without drawing anything looks
  finished to the probe.
- A replay sends its taps to the centre of each button, so that it stays on the mapped path. The log
  holds where the persona would have touched and says `sent_as: centre`. `--raw-taps` sends the
  persona's own taps instead, which may leave the path.
- Exploring is slow on a real phone, because reading the screen takes seconds. Map once, then replay.
- Touch pressure is out of scope.

## Setup

Python 3.10 or newer, and `adb` on the path for anything that uses a phone.

```bash
pip install -r biometry/requirements.txt      # from the repository root
python -m pytest biometry/tests -q            # no phone needed
```

## Use

Run these from `biometry/`. Buttons that look like they delete data or spend money are left alone
unless `--allow-risky` is given. This goes by their English labels, so use a test account.

```bash
# Without a phone: adaptive and static arms against a scripted app
python demo_adaptive_loop.py

# 1. Learn how the app behaves when it is healthy (once per app and phone)
python calibrate_probe.py --package com.example.app

# 2. Explore the app and save a map of it
python run_live_adaptive.py --package com.example.app --accurate --out results/map

# 3. Walk the saved map as another persona, much faster
python replay_live.py --plan results/map_plan.json --profile rushed

# Show the adaptive loop: pause the app at actions 3 to 7 (debug builds only)
python run_live_adaptive.py --package com.example.app --sequential --actions 10 \
    --baseline results/baselines/com.example.app.json --pause-app 3-7
```

Every run writes `<out>_timeline.json` and a figure. `--store` also saves it to the group's
database, and `--oracle-url` tells Component 3 when each action is complete.

## Experiments

| Script | Experiment | Needs a phone |
|---|---|---|
| `exp03_realism_check.py` | EXP-03: tap scatter and delays against published data | no |
| `exp04_parameter_sensitivity.py` | EXP-04: do the conclusions depend on the chosen values? | no |
| `exp05_gesture_behaviour_check.py` | EXP-05: swipe shape and behaviour under stress | no |
| `measure_overhead.py` | EXP-06: the engine's own time per action | no |
| `run_exp02.py`, `analyze_exp02.py` | EXP-02: does the stress coupling matter? | yes, with Component 1 |

## Layout

```text
models/       the virtual user: mind (cognitive), hand (spatial, timing, gesture), personas
engine/       the loop: controller, explorer, replay, run log
bridge/       the phone: ADB, screen reading, swipes, responsiveness, crashes
simulation/   composes one touch; a simulated phone for the tests
personas/     one YAML file per persona
tests/        no phone needed
```
