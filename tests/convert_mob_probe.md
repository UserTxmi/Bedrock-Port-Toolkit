# Native gate for Hinge through ordinary conversion

Use the trusted Toolkit checkout and the original Hinge BP/RP fixture. This is
an offline Minecraft **Java 26.3** test, not a Bedrock run. Requirements:
Java 25, Gradle 9.8.2, a disposable Gradle home prewarmed with the standard
native CI job's Loom, Fabric and Minecraft dependencies/assets, and a functioning
Xvfb + software OpenGL. Run from this repository; do not pass a real user's
port as a Gradle project. No normal CI configuration is changed by this recipe.

```bash
set -euo pipefail
root=$(mktemp -d)/hinge
python -B -m tests.convert_mob_probe prepare "$root"
# Also exercise the public CLI on exactly those bytes and assert that it is idempotent.
python -B -m bedrock_port convert "$root/input" "$root/converted" > "$root/repeated.json"
cmp "$root/conversion.json" "$root/repeated.json"

base=(--offline --no-daemon --max-workers=2 --console=plain -p "$root/converted"
      -Dorg.gradle.jvmargs=-Xmx1g -Pfabric.loom.disableObfuscation=true
      -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)
gradle "${base[@]}" jar runGameTest > "$root/ordinary.log" 2>&1

# Replace only the gametest sources; compile and load the same ordinary main output.
export BEHAVIOR_PROBE_ASSETS="$root/server-overlay"
export BEHAVIOR_PROBE_REPORT="$root/server.xml"
gradle "${base[@]}" -I "$BEHAVIOR_PROBE_ASSETS/overlay.gradle" runGameTest \
    > "$root/server.log" 2>&1

# The observer identifies the original entity type and sees prepared model draws
# across three age windows, with no wheat/cow present to trigger movement.
export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$PWD/tests/auto_mob_assets/client"
export ENTITY_PROBE_ID=behavior_probe:hinge
export ENTITY_PROBE_REPORT="$root/client.json"
timeout 300s env LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s '-screen 0 1280x720x24' \
    gradle "${base[@]}" -I "$ENTITY_PROBE_ASSETS/overlay.gradle" \
    -I "$PWD/tests/behavior_probe_assets/client/overlay.gradle" runClient \
    > "$root/client.log" 2>&1
python -B -m tests.convert_mob_probe check "$root" "$root/converted"/build/libs/*.jar \
    "$root/server.xml" "$root/client.json"
printf 'Evidence: %s\n' "$root"
```

The server overlay requires all five original assertions to pass without skips:
`physical`, `pursuit`, `player_excluded`, `wheat`, and `empty_hand`. The
three client draws must match the same static authored rest pose. The packaged
PNG is compared byte-for-byte to the input PNG and the asset namespace and
renderer entrypoint must exist; this is not a pixel-perfect appearance test.
Do not count compilation, a skipped run, synthetic check records or a result
from standalone `generate-mob` as this gate passing.
