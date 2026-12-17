# Pixel Kiln: observe the generated item's glint on a native client

This native CI check targets Minecraft Java 26.3 and the matching generated Fabric
project. Passing the Python tests alone does not demonstrate visible glint. Use a disposable Linux runner with Java 25, Gradle 9.8.2, Xvfb/xauth
and Mesa (the same environment as the existing client probes). No player account,
personal computer or external game server is required. The generated project must
include both Pixel Kiln items; the pre-feature converter intentionally omitted bright.

## Reproduce from the checkout root

The commands below use Bash. Use an empty evidence directory for each run. The cache
can be the Minecraft job's existing **disposable** Gradle home, or prewarmed from
scratch as shown. The warm step downloads dependencies without launching the client.
The observer, its test-only source set and run directory stay outside the input project.

```bash
set -eu
work=$(mktemp -d)
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$work/gradle-home}"
export GLINT_PROBE_ASSETS="$PWD/tests/item_glint_assets"
export GLINT_PROBE_FRAMES="$work/evidence/frames"
python -B -m tests.fixtures "$work/fixtures"
python -B -m bedrock_port convert "$work/fixtures/pixel-kiln.mcaddon" "$work/candidate"
python -B -m tests.item_glint_probe prepare "$work/candidate" "$work/evidence"

args=(--no-daemon --max-workers=2 --console=plain -p "$work/evidence/project"
      -I "$GLINT_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)
gradle "${args[@]}" -PwarmItemGlintOnly runClient > "$work/warm.log" 2>&1
LIBGL_ALWAYS_SOFTWARE=1 timeout 5m xvfb-run -a -s '-screen 0 1280x720x24' \
    gradle --offline "${args[@]}" runClient > "$work/client.log" 2>&1
python -B -m tests.item_glint_probe check "$GLINT_PROBE_FRAMES"
```

Keep both logs, the 22 full PNGs in `evidence/screenshots/`, the 22 P6 crops and
`camera.tsv` in `evidence/frames/`, plus the converter commit and Java/Fabric versions.
CI retains the render evidence as `item-glint-evidence`, including on a failed check.
Do not mix different runs. The check can be rerun on saved crops; it cannot authenticate
their origin. Game-test or Gradle failure invalidates the run regardless of any files
left behind. Neither warm-only success nor the server-side `hasFoil()` proves rendering.

## What is compared

Preparation follows both generated model references, requires ordinary generated item
models and requires byte-identical static PNGs. A Fabric ClientGameTest opens a new
fixed-seed superflat integrated world, looks horizontally at one full-bright item
display against black concrete and takes an empty reference shot. No custom item
renderer or substitution for a generated item is used. In that very same display, in
this order, it captures:

1. Plain generated `pixelkiln:chip`.
2. Another chip stack with a **test-only** glint override set: the positive control
   uses vanilla's real glint rendering independently of the generated bright item.
3. A separate generated bright stack with its override **removed** by a component
   patch: it must look like plain chip. This is a control, not the candidate.
4. **Untouched** `pixelkiln:bright`: no component override or enchantment is added.

The client checks that both registered items exist and their default stacks are not
enchanted. Each state uses the same item count, position, fully lit model and camera.
HUD, view bobbing and dynamic FOV are disabled in this disposable client. The camera
uses a fixed FOV, the scene holds daylight and weather steady, and mob spawning is off.
It captures five 854×480 frames per state with uneven delays (3, 7, 11, 5, 13 ticks),
then removes the display for a final empty reference. Camera position, angles and FOV
are recorded for diagnosis. Fixed 64×64 RGB samples cover the central square (one third of the shorter framebuffer
dimension). Python finds the orange icon only where the empty reference differed,
discards its border, compares every outer guard sample to the first empty reference
and checks the whole crop in the two empty references for scene drift. The negative
controls must stay stable. Guard errors identify the failing frame, changed-pixel count
and bounds without presuming camera motion was the cause. It measures spatially nonuniform changes of
blue-minus-green over time on the known orange pixels. A static paint job and
uniform pulsing are not enough. The candidate must clear absolute lower bounds
and reach at least a quarter of the positive control's measured response.

A missing or unstable control is **inconclusive**, not a product pass. The numerical
thresholds are provisional until tested in this renderer; retain raw evidence and review
the positive, removed and untouched captures together. If a setting disables glint,
fix the environment rather than weakening the assertion. This distinguishes visible
Java glint on a specific item/context, not exact Bedrock pixels, all GPUs or lighting.

For a stronger mutation check, repeat the complete native run in a fresh evidence
directory with **only the generated bright registration's default glint removed**
in a copy of the generated project. Keep both items registered, the positive control
and the two textures unchanged. The untouched-bright check should now fail while
the positive and negative controls remain valid.

Run `python -B -m unittest tests.test_item_glint_probe` for quick, synthetic sensitivity
tests. They do not need a display or the game.
