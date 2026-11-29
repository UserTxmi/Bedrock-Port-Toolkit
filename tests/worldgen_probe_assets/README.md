# Normal Overworld ore probe (Minecraft Java 26.3)

Use Java 25, Gradle 9.8.2, and a **disposable, prewarmed Gradle user home** for the generated project's Loom 1.19.6 / Fabric API 0.167.0+26.3 build. With Java 25 set in `JAVA_HOME`, run from the checkout root:

```sh
python -B -m unittest tests.test_worldgen_probe
python -B -m tests.worldgen_probe run CANDIDATE CONTROL NEW_OUTPUT --cache DISPOSABLE_GRADLE_HOME --gradle /path/to/gradle
python -B -m tests.worldgen_probe check NEW_OUTPUT
```

Use `gradle.bat` on Windows. The Gradle user home must contain the prewarmed `caches/` tree; for an already warmed home, take a private copy of `caches/` while Gradle is stopped, excluding `*.lock` files. Do not point at your shared Gradle home or copy credentials, init scripts or daemon state. Use new, separate directories for output, the two input projects, and the Gradle home. Use only trusted generated projects: Gradle executes their build scripts. The probe copies their `build.gradle`, `settings.gradle`, and `src/`; it does not run Gradle against the originals. Dependencies must resolve without network access. The output contains copies of the input projects and must stay private if those projects are private.

The candidate must attach the ore feature through the generated mod's biome rule (use all biomes for this fixed sample). The control must use the same content and marker registration and omit **only** the tested biome attachment. The launcher does not add the feature or change any biome; it trusts that the supplied pair differs as described. The default marker is `minecraft:emerald_block`; for a registered custom marker, pass `--marker namespace:block` to both `run` and `check`. Choose a block absent from normal terrain at the sampled heights. No feature is manually placed.

The Gradle init script adds a test-only source set and server run to each copied project. Gradle runs `jar runWorldgenProbe` offline with two workers and a 1 GiB heap; the dedicated server JVM has a 2 GiB heap and four active processors. Each Gradle invocation has a 180-second limit. The bootstrap runs Fabric's mod entrypoints, loads datapacks and creates a new `world/` in that run's directory using the normal world preset. It starts the dedicated server's world path without a player listener, external session discovery, an account, or the server CLI/EULA file. It does not use the GameTest source set or server. Gradle builds and checks the production JAR separately; the test sources do not go into it.

The fixed sample is seed `62231`, Overworld chunks `x=32..35`, `z=32..35` inclusive, and blocks at `Y=-32..-16` inclusive. The probe requests each chunk at `FULL`, checks the Overworld noise generator and its normal biome source, and counts every matching block in the sample volume. Vanilla may generate prerequisite chunks around the sample; they are not counted. `candidate.json` and `control.json` retain observed settings and per-chunk counts; `candidate.log` and `control.log` retain the build/launch output. `check` requires 16 distinct completed chunks in each world, at least one marker in the candidate, and zero in the control. It checks retained evidence without reconstructing or rerunning the worlds. This proves natural occurrence for the sampled ore fixture, not exact distribution, other feature families, or coverage beyond the sample.
