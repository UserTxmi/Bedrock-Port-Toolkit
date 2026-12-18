This is an optional isolated Minecraft Java 26.3 server GameTest for seed-list temptation. It is not a Bedrock test. Use a new scratch directory, a trusted patched checkout (or installed checkout on PYTHONPATH), JDK 25, Gradle 9.8.2, and a disposable prewarmed Gradle cache. No workflow changes.
From repository root, with GATE pointing at this directory:
~~~sh
set -eu
export PYTHONPATH="$PWD"
scratch=$(mktemp -d)
python -B "$GATE/seed_gate.py" build "$scratch/input"
python -B -m bedrock_port generate-mob "$scratch/input" "$scratch/mod" --entity behavior_probe:hinge --geometry geometry.hinge_probe --texture textures/entity/hinge.png
export BEHAVIOR_PROBE_ASSETS="$scratch/overlay" BEHAVIOR_PROBE_REPORT="$scratch/results.xml"
python -B "$GATE/seed_gate.py" prepare "$BEHAVIOR_PROBE_ASSETS"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/mod" -I "$BEHAVIOR_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false -Porg.gradle.java.installations.auto-detect=false runGameTest
python -B "$GATE/seed_gate.py" check "$BEHAVIOR_PROBE_REPORT"
~~~
The selection oracle is independent of the generated Java predicate. Six positive cases must move toward a stationary player without consuming held seeds, attacking, or healing. Plain wheat and the empty hand must not attract this mob. Runtime evidence exists only after eight passing XML results on the candidate; compiling or offline unit checks are insufficient.
