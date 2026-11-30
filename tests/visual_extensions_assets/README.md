# Prism: native signed-face UV and two-clock client probe

Prism is an original resource pack. It uses one fractional, zero-thickness plate
with one declared north face, and a looping `1.10.0` clip. It does not replace the
[numeric Hinge fixture](../entity_client_assets/README.md).

From the checkout root, use Java 25, Gradle 9.8.2 and a disposable Gradle home
already warmed for the Hinge client task (including Minecraft 26.3 client assets
and the Fabric client GameTest dependency). In CI, run these commands **after**
the Hinge client job step in the same job; it warms the same client task graph
and installs Xvfb and Mesa. Stop on any failure:

```sh
set -e
scratch=$(mktemp -d)
python -B -m unittest tests.test_visual_extensions_probe tests.test_entity_client_probe
python -B -m tests.visual_extensions_probe build "$scratch/prism-rp"
python -B -m bedrock_port generate-entity "$scratch/prism-rp" "$scratch/prism-candidate" \
  --geometry geometry.prism_probe --texture textures/entity/prism.png \
  --clip animation.prism_probe.waves
LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s '-screen 0 1280x720x24' \
  python -B -m tests.visual_extensions_probe run "$scratch/prism-candidate" "$scratch/prism-evidence" \
  --cache "$GRADLE_USER_HOME" --entity bedrock_port_generated:preview
python -B -m tests.visual_extensions_probe check "$scratch/prism-evidence/observed.json"
```

For a local graphics session, omit the `LIBGL_ALWAYS_SOFTWARE` and `xvfb-run`
prefix. On Windows, `--gradle` accepts the full `gradle.bat` path. Use fresh
output directories. The runner copies the trusted project, runs Gradle offline,
and keeps `client.log`, `observed.json` and the two screenshots under
`prism-evidence/` (screenshots in `project/probe-client/screenshots/`). Gradle's
offline flag is not a network sandbox for the game. No account is required.

The same draw-path mixin as Hinge reads posed `ModelPart`s after vanilla prepared
the model for rendering. The Python check computes the expected positions and
child axis from the authored numbers, not from the converters. It checks the
fractional ages the renderer actually saw: 2–4 ticks before the 10-tick loop
boundary, then 10–12 and 18–20 ticks after it (upper bounds excluded). Along X,
the two sine endpoints share the current **wrapped** clip time and have
amplitudes 4 and 8, so their blend changes across the loop. Along Y, the cosine
uses **unwrapped** entity lifetime. The child pivot and X axis independently pin
the parent-space composition.

The plane's north UV rectangle runs from `(36,26)` to `(4,4)`. Under the fixed
camera, the low-U/low-V red patch must be right of and below the higher-U/higher-V
cyan patch. Both need enough pixels in the actual draw, with neither color
present in the no-entity control. This exercises signed U and V on one face; it
does not test the rear view, every face direction, depth/culling for coincident
opposing quads, exact pixel parity, controllers, or private add-ons.
