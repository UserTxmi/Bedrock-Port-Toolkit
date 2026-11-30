# Hinge entity-age playback — Minecraft Java 26.3

This original fixture reuses the Hinge model, texture, and behavior pack. Its new `idle_age` alias selects a separately authored one-second loop, not the existing walk clip. Both inputs declare both clips; the static control omits only `scripts.animate`. Both are generated without visual overrides.

## CI commands

Run from the repository root after the existing Hinge server/client gates. Use the same Temurin 25, Gradle 9.8.2, prewarmed disposable `GRADLE_USER_HOME`, Xvfb, and Mesa. Leave the existing [explicit walk-progress probe](../behavior_probe_assets/README.md) in place.

```sh
set -e
python -B -m unittest tests.test_auto_mob_probe
scratch=$(mktemp -d)
python -B -m tests.auto_mob_probe build "$scratch/input"
for mode in animated static; do
  python -B -m bedrock_port generate-mob "$scratch/input/$mode" "$scratch/$mode" \
    --entity behavior_probe:hinge > "$scratch/$mode-generation.json"
done
python -B -m tests.behavior_probe run "$scratch/animated" "$scratch/server" \
  --cache "$GRADLE_USER_HOME"

export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$PWD/tests/auto_mob_assets/client"
export ENTITY_PROBE_ID=behavior_probe:hinge
for mode in animated static; do
  export ENTITY_PROBE_REPORT="$scratch/$mode.json"
  LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s '-screen 0 1280x720x24' \
    gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/$mode" \
    -I "$ENTITY_PROBE_ASSETS/overlay.gradle" -I "$PWD/tests/behavior_probe_assets/client/overlay.gradle" \
    -Dorg.gradle.jvmargs=-Xmx1g -Pfabric.loom.disableObfuscation=true \
    -Porg.gradle.java.installations.auto-download=false \
    -Porg.gradle.java.installations.auto-detect=false runClient > "$scratch/$mode-client.log" 2>&1
done
python -B -m tests.auto_mob_probe check "$scratch/animated.json" "$scratch/static.json"
```

The server runner validates all five named native tests on the same auto-generated animated mob. The client captures the stem position from the prepared native model on the render path, without setting age, animation, or walk state. A separate Python oracle requires zero walk speed and progress and checks three matched age windows (two in the first cycle and one after the wrap) against the authored offsets. Static draws must stay in bind pose. This is sampled model-pose evidence, not a framebuffer, full-cycle, private-addon, or event-lifecycle claim.
