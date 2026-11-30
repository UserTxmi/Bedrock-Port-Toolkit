# Hinge: Minecraft Java 26.3 behavior probe

From the repository root, use Temurin 25 and Gradle 9.8.2 (the versions in `.github/workflows/ci.yml`). Point `GRADLE_USER_HOME` at a disposable, prewarmed Gradle home. The existing CI conversion and client steps warm the pinned Minecraft, Fabric and Loom dependencies and client assets; run this after those steps, using the same disposable cache. A Windows run can pass the absolute `gradle.bat` path as `--gradle` to the server runner.

```sh
python -B -m unittest tests.test_behavior_probe
scratch=$(mktemp -d)
python -B -m tests.behavior_probe build "$scratch/input"
python -B -m bedrock_port generate-mob "$scratch/input" "$scratch/candidate" \
  --entity behavior_probe:hinge --geometry geometry.hinge_probe \
  --texture textures/entity/hinge.png --clip animation.hinge_probe.slide
python -B -m tests.behavior_probe run "$scratch/candidate" "$scratch/server" \
  --cache "$GRADLE_USER_HOME"
python -B -m tests.behavior_probe check "$scratch/server/results.xml"
```

The runner copies the trusted generated project and redirects only the existing GameTest source set. The five required cases check the live registered mob: spawn health (13/23), damage (3), speed (0.27), resistance (0.375), box (0.75 × 1.25 × 0.75), and gravity; measured ground travel while following a reachable native path; exact cow selection over a closer pig and a closer survival player; an attributed three-point melee hit, with an unwounded in-range shielded cow and pig; and matched wheat (7 items) versus empty-hand players for 90 ticks, with hands and health unchanged. The pursuit scene proves progress on a traversable route; the separating wall isolates the shielded control, not a claim of detouring around an obstacle. The GameTest never sets a mob target, invokes an attack, or gives a navigation command. The local players have an embedded transport; no external account or server is used.

To replay the negative mutation, build another fixture directory and remove **only** `minecraft:behavior.tempt` from its `bp/entities/hinge.json`. Run the same generation command with that input and a fresh candidate directory, then run the same server probe into a fresh output. Expect nonzero status and `wheat` as the sole failure in `results.xml` (zero travel, initial 5-block separation); the other four cases must pass.

## Same generated mob in the offline client

The existing Hinge asset/launch harness is reused. The functional fixture uses the same authored slide as a loop, so the fixed-age preview oracle is replaced by a draw-time walk-phase oracle. To run under the same software renderer/Xvfb used in CI:

```sh
export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$PWD/tests/behavior_probe_assets/client"
export ENTITY_PROBE_ID=behavior_probe:hinge
export ENTITY_PROBE_REPORT="$scratch/client-observed.json"
LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s '-screen 0 1280x720x24' \
  gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/candidate" \
  -I "$ENTITY_PROBE_ASSETS/overlay.gradle" -I "$BEHAVIOR_CLIENT_ASSETS/overlay.gradle" \
  -Dorg.gradle.jvmargs=-Xmx1g -Pfabric.loom.disableObfuscation=true \
  -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false runClient
# The client writes this only after all three draw assertions pass.
test -s "$ENTITY_PROBE_REPORT"
```

The client observes the native model-feature draw path: a stationary bind pose and two distinct moving poses during pursuit, checked against the authored linear offsets and native walk phase. It is not framebuffer-color, animation-event, Bedrock parity, or full-loop/seam evidence. Neither probe measures private addon coverage or the v0.5.2 baseline.
