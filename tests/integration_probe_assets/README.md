# Existing Fabric host: callback integration oracle (Minecraft Java 26.3)

The `host/` directory is a hand-maintained Fabric project, not output from `generate-mechanic`. It owns its mod metadata, entrypoint, both food registrations, and the normal server-side item lifecycle. `prepare` is a probe for this reviewed host, not a general-purpose patcher. It runs `plan-integration INPUT HOST --item ID --component ID [--source PATH:LINE]` and `stage-integration INPUT HOST NEW_OUTPUT` with the same selection. It checks that the plan and staged manifest agree, verifies both Java ownership hashes, and refuses conflicts or an existing destination. It copies the two owned classes without overwriting into a throwaway clone, where the reviewed hook calls the adapter exactly once after vanilla completion of the selected item on the server. The original host is never built or patched. The GameTest overlay observes live survival consumption, not an invocation of the adapter from a test.

## Public or hosted CI replay

From the repository root, use Python 3.11+, Java 25 (`JAVA_HOME`), Gradle 9.8.2 on `PATH`, and a disposable `GRADLE_USER_HOME` prewarmed by the existing native CI job. Below, everything written by the probe and Gradle lives in a fresh scratch tree or that disposable Gradle home. Clean up scratch after the run.

```sh
set -eu
python -B -m unittest tests.test_integration_probe
scratch=$(mktemp -d)
assets="$PWD/tests/integration_probe_assets"
python -B -m tests.callback_probe build "$scratch/input"
python -B -m tests.integration_probe prepare "$scratch/input" "$assets/host" "$scratch/host-run" \
  --item callback_probe:moon_biscuit --component callback_probe:after_biscuit

# Separately exercise strict native generation, replacing only the public fixture's
# registration with a same-module install -> bind helper chain.
cp -R "$scratch/input" "$scratch/helper"
cp "$assets/helper-consumption.js" "$scratch/helper/scripts/consumption.js"
python -B -m bedrock_port generate-mechanic "$scratch/helper" "$scratch/helper-generated" \
  --item callback_probe:moon_biscuit --component callback_probe:after_biscuit
python -B -m tests.mechanic_probe prepare "$scratch/helper-generated" "$scratch/helper-run" \
  --expectations "$assets/expectations.json"

for run in host-run helper-run; do
  export MECHANIC_PROBE_ASSETS="$scratch/$run/overlay"
  gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/$run/project" \
    -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
    -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
    -Porg.gradle.java.installations.auto-detect=false build runGameTest
  python -B -m tests.mechanic_probe check "$scratch/$run/results.xml"
done
```

Each lane requires three named GameTests. The independently authored expectation is one Speed application to the eater at exactly tick 31 (149 initial effect ticks, amplifier 2, particles enabled); completion consumes one biscuit and adds five hunger. Early release changes neither stack nor hunger and does not apply the effect. Eating an apple and holding a biscuit without consuming it are negative controls. Nothing happens before completion or to the idle bystander. The helper lane is only evidence of strict generation for an authored fixture; it does not replace the test in the existing host or count as a second distinct mechanic.

## Private replay boundary

Use the original archive unchanged. Pass the original selector to `prepare`, adding `--source PATH:LINE` for an explicitly reviewed local definition, and `--expectations FILE` containing independent effect expectations. Use `item: "integration_probe_host:neutral_carrier"`, `use_ticks: 24`, and `nutrition: 2`. The food and its zero saturation are authored controls, not source semantics. When the original body reads an exact tag, use that value in `tag` and pass `--tagged` to `tests.mechanic_probe check`; the oracle supplies the exact tag in positive cases and verifies no effect on untagged completion. Run the two selections in separate clones and keep expectations, plans, compiled sources, logs, worlds, and XML private. This native test does not execute Bedrock JavaScript or prove original registration, trigger, tag production, item metadata, other co-bindings, or rendered particles. Try strict and explicit partial generation separately before claiming any original native mechanic or item unlock.
