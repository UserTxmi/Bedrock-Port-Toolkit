# Hinge: native Fabric client probe

From the checkout root, with Java 25 and Gradle 9.8.2, an interactive graphics session, and a **disposable, prewarmed** Gradle home containing Minecraft 26.3 client assets and Fabric dependencies:

```sh
python -B -m unittest tests.test_entity_client_probe
python -B -m tests.entity_client_probe build out/v050/client/rp
python -B -m bedrock_port generate-entity out/v050/client/rp out/v050/client/generated --geometry geometry.hinge_probe --texture textures/entity/hinge.png --clip animation.hinge_probe.slide
python -B -m tests.entity_client_probe run out/v050/client/generated out/v050/client/evidence --cache out/v050/client/gradle-home --entity bedrock_port_generated:preview
python -B -m tests.entity_client_probe check out/v050/client/evidence/observed.json
```

Use fresh paths for `build`, `generate-entity`, and `run`. `--gradle` accepts an explicit Gradle executable (including a Windows `.bat`). The runner copies the trusted generated project to the evidence directory and runs Gradle offline with a 180-second timeout. It uses Fabric's default development session, not a player account or a private token. Gradle's offline mode is not a network sandbox for the Java client; optional online Minecraft services may log authorization failures. The test uses only an integrated singleplayer world. It stores `client.log`, `observed.json`, and the two framebuffer screenshots (`project/probe-client/screenshots/`) in the evidence directory. The original generated project is not modified.

The test creates a superflat world with seed `62231`, moves the camera to a known pose, and captures a no-entity control. It summons the generated registry ID on the integrated server. A test-only mixin observes the native model feature after vanilla has prepared vertices for that entity. It reads the composed model-space root and tip positions, excluding the renderer's ground offset, and the tip's transformed X axis. The Python oracle uses the fixture's source values and the stipulated basis directly; it imports neither geometry nor animation code. It checks three animation-age windows (2–4, 10–12, and 18–20 ticks, upper bounds excluded), using the observed fractional time and a 0.002 model-space tolerance. The framebuffer check independently requires no marker pixels in the control, both colored UV regions in the draw, and the expected left/right order. It does not assert exact pixels or Bedrock visual parity.

Native Fabric is sufficient for this supported cuboid hierarchy and numeric clip. It avoids an extra animation runtime, but the generator must implement Bedrock track semantics and coordinate conversion itself; this test does not cover MoLang, controllers, all UV modes, or third-party addons. A specialized animation library may offer a richer runtime but would add a dependency and need its own conversion and client validation. No specialized runtime was benchmarked here.
