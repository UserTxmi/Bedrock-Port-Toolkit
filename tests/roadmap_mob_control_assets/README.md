# Hinge target release and reacquisition (Java server)

The existing pursuit case starts with one permanently shielded cow and one exposed cow. This experiment
keeps one stationary, in-range cow in the same place and changes only line of sight. It uses the
already-supported Hinge `--goals` fixture (no melee or other movement goal). An ordinary stone barrier is
inserted after the mob acquires the cow. A quiet window requires a null target on every observed tick.
After reopening the barrier the same cow must become the target again. A second, always-closed arena
must never acquire. A single observer checks the same live, unwounded cow on every tick, including
the final tick, before reporting success. A separate same-tick callback is unsafe: success discards
entities in the arena immediately, so an observer might otherwise read a cow that the test itself
has already removed. Diagnostics give positions, distance, health and removal reason at the failing tick.
No test sets the target, edits the generated project or changes the converter.

From the repository root in an authorized warmed JDK 25/Gradle Minecraft Java runner:

```sh
set -eu
scratch=$(mktemp -d)
python -B -m tests.behavior_probe build "$scratch/input" --goals
python -B -m bedrock_port generate-mob "$scratch/input" "$scratch/candidate" --entity behavior_probe:hinge
python -B -m tests.roadmap_mob_control_assets.visibility prepare "$scratch/candidate" "$scratch/server"
export MOB_VISIBILITY_ASSETS="$scratch/server/overlay"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/server/project" \
  -I "$MOB_VISIBILITY_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false runGameTest
python -B -m tests.roadmap_mob_control_assets.visibility check "$scratch/server/results.xml"
```

Compiled Java, Python tests and synthetic XML do not prove runtime results. A useful negative mutation
on a disposable clone is to remove the line-of-sight check from the generated Java target goal. The
always-closed case and the release window should then fail. These are Java/Fabric observations, not
an execution of or claim of parity with Bedrock.

## Combine with the existing observation and retaliation step

For one Gradle invocation, append `--combined` to **both** the `prepare` and `check` commands above.
This stages the three original cases (`retaliation`, `player_look`, `idle_look`) from the unchanged
Java observer, with the same arena and timeouts, alongside the two visibility cases. In combined
mode the XML must contain exactly all five names once, with no failure, error, or skip. Do not
also call the old `behavior_probe run --goals` wrapper after this: its three-case gate rejects the
combined report. Do not replace the separate pursuit/locomotion or auto-linked mob checks.

Before making this required, confirm all five tests in a real CI server run. The staging tests
compare the old and combined arenas and case resources byte for byte without launching Gradle.
