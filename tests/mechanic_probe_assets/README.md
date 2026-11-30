# Star Cracker: Minecraft Java 26.3 native consumption oracle

Run from the repository root on hosted Linux with Java 25 and Gradle 9.8.2, as in CI. Use CI's disposable `GRADLE_USER_HOME`; the first run can resolve dependencies online. For replay with a prewarmed disposable cache, add `--offline` to the Gradle command. On Windows, invoke the existing `gradle.bat` distribution and use absolute native paths for the overlay environment variable.

```sh
set -eu
python -B -m unittest tests.test_mechanic_probe
scratch=$(mktemp -d)
python -B -m tests.mechanic_probe build "$scratch/input"
python -B -m bedrock_port generate-mechanic "$scratch/input" "$scratch/candidate" \
  --item mechanic_probe:star_cracker --component mechanic_probe:after_cracker
python -B -m tests.mechanic_probe prepare "$scratch/candidate" "$scratch/server"
export MECHANIC_PROBE_ASSETS="$scratch/server/overlay"
gradle --no-daemon --max-workers=2 --console=plain -p "$scratch/server/project" \
  -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false build runGameTest
python -B -m tests.mechanic_probe check "$scratch/server/results.xml"
```

Only pass trusted generated Fabric projects to Gradle, which executes their build scripts. `prepare` copies the generated source and build descriptors and replaces only the GameTest source-set paths on the copy. It does not consult the emitter's report or implementation for the public expectations. Addon JavaScript is static input and is never executed.

The oracle resolves the generated item from the live registry. A hungry survival player uses it through `ServerPlayerGameMode.useItem`. The GameTest ticks the vanilla listener for the embedded connection once per server test tick, so ordinary player ticks drive completion. The oracle neither calls `finishUsingItem` nor applies an effect. The public case expects a 25-tick use, two items unchanged during use, one item left after completion, +3 hunger and exactly one application of Night Vision to the eater at the completion tick (137 initial ticks, amplifier 1, particles enabled by default). A player nearby holds the same item without using it and must remain unaffected. Releasing early preserves the original stack and hunger; finishing an ordinary apple consumes the apple but must not trigger the effect. These are native server observations, not a claim about rendered particles or results in a Bedrock runtime.

For a private replay, stage the unaltered sealed input with `generate-mechanic INPUT OUTPUT --item ID --component ID [--partial]`. Use `prepare --expectations FILE` with privately sourced JSON fields `item` (the Java item to exercise), `effect` (Java registry ID), `duration` (initial effect ticks), `amplifier`, `particles`, `use_ticks`, `nutrition`, and optionally `tag`. For a synthetic isolated carrier, use its generated registry ID, and document which food properties belong to the carrier versus the original; source-derived action expectations must not come from generated code. Supplying `tag` explicitly seeds the eater and an idle bystander where applicable and adds the same-item untagged completion case. Use `check --tagged` for that report. This proves only the seeded branch, not the tag writer, the full original item, sibling behaviors, decorative assets, or full-addon equivalence. Keep private expectations, projects, XML, and server logs outside tracked paths and do not upload them to hosted CI.
