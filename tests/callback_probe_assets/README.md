# Moon Biscuit: independent linked-consumption oracle (Minecraft Java 26.3)

Add these steps after the existing Star Cracker dependency-warm step in the native CI job. Run from the checkout root on Linux with Python 3.11+, Java 25 in `JAVA_HOME`, Gradle 9.8.2 on `PATH`, and the CI job's prewarmed disposable `GRADLE_USER_HOME`. The commands use a fresh project and work offline:

```sh
set -eu
python -B -m unittest tests.test_callback_probe
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
python -B -m tests.callback_probe build "$scratch/input"
python -B -m bedrock_port analyze-scripts "$scratch/input" > "$scratch/analysis.json"
python -B -m bedrock_port generate-mechanic "$scratch/input" "$scratch/candidate" \
  --item callback_probe:moon_biscuit --component callback_probe:after_biscuit \
  > "$scratch/generation.json"
python -B -m tests.callback_probe prepare "$scratch/candidate" "$scratch/server"
export MECHANIC_PROBE_ASSETS="$scratch/server/overlay"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/server/project" \
  -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false build runGameTest
python -B -m tests.mechanic_probe check "$scratch/server/results.xml"
```

The Python assertions require the two transitive side-effect edges, a resolved registration, and the strict original-ID project. The authored registration uses a named startup callback and const aliases for the component ID and registry receiver. The Java oracle is shared with [Star Cracker](../mechanic_probe_assets/README.md), but reads this fixture's checked-in expectations, never the generator's semantic report. It exercises the generated item through the vanilla survival start-use path and normal server listener ticks. `prepare` neither patches the generated code nor adds any synthetic food or event dispatch in this lane. The positive case checks exactly one Speed effect at the 31st use tick (149 initial ticks, amplifier 2, visible particle flag), one item consumed, and +5 hunger. It also checks that early release and completing an ordinary apple produce no effect and that the idle bystander receives nothing. No Bedrock JS runs; this is not a test of rendered particles or general Bedrock parity.

## Separate artifact-only lane (TEST ADAPTER)

`export-callback` emits two Java files, not a Fabric project or a claim that the original registration and trigger are established. When a trusted export is available, stage it with:

```sh
python -B -m tests.callback_probe prepare-export "$exported" "$scratch/adapter-server" \
  --expectations "$expected"
export MECHANIC_PROBE_ASSETS="$scratch/adapter-server/overlay"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/adapter-server/project" \
  -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false build runGameTest
python -B -m tests.mechanic_probe check "$scratch/adapter-server/results.xml" --tagged
```

Supply `--tagged` only if the expectation JSON includes a source-derived `tag` (it requires the additional absent-tag completion case). Use the [same independent expectation schema](../mechanic_probe_assets/README.md), with `item: "callback_probe:only_test_carrier"`, `use_ticks: 24`, and `nutrition: 2`. The carrier is invented for the test, including zero saturation. Select the expected effect, original guard tag (if any), effect duration, amplifier and particle flag from independent source inspection—not from the exported Java or report. Keep any original-specific files and logs out of tracked paths and hosted CI.

The test source set compiles the two exported Java files byte-for-byte. `TestAdapter.java` invokes the exported `ServerPlayer` bridge only after vanilla `finishUsingItem` on the selected carrier and logical server. The oracle seeds the tag where required. Native tests exercise use, release, completion and effect application on real server ticks, but the test dispatch, synthetic carrier and seeded tag are not translations of original registration, item semantics, co-bindings, tag production, or natural state transitions. If an original emits a strict or explicitly partial Fabric project, prefer testing that unchanged project with the existing oracle and label that evidence separately. A passing adapter lane is a controlled observation of local code, not a completed or partially generated mod, a gameplay asset unlock, or proof of Bedrock parity.
