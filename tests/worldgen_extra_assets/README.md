# Dune Survey: native decoration, biome and ore probe

Use Java 25, Gradle 9.8.2, and a prewarmed disposable Gradle user home as described in the [ore probe README](../worldgen_probe_assets/README.md). Set `JAVA_HOME`; use `gradle.bat` on Windows. Run from the checkout root with a new output directory and stop on any failure:

```sh
python -B -m unittest tests.test_worldgen_extra_probe
mkdir -p out/dune-survey
python -B -m bedrock_port convert tests/worldgen_extra_assets/fixture out/dune-survey/candidate > out/dune-survey/conversion.json
python -B -m tests.worldgen_extra_probe run out/dune-survey/candidate out/dune-survey/evidence --cache DISPOSABLE_GRADLE_HOME --gradle GRADLE_EXECUTABLE
python -B -m tests.worldgen_extra_probe check out/dune-survey/evidence
```

This supplements the existing ore command and CI without changing either. The input is an original Bedrock behavior pack; do not edit its converted candidate. The launcher runs only trusted converted build scripts in separate disposable projects. The control copies the same files and removes exactly the two Fabric biome attachment statements. Both JARs must contain the unchanged converted features and rules, but not the test classes. The existing offline dedicated-server bootstrap loads each mod in a new normal Overworld with seed `62231`; it does not place blocks or invoke placement commands. Each offline Gradle launch is bounded at 180 seconds. Retain `conversion.json` for emission, both logs for build/load and shutdown, and both JSON reports for naturally generated blocks.

The independent Java sampler selects both 2×2 regions using only the native biome source, before inspecting any generated blocks. It searches quart cells at Y=64, 80 and 96 including a one-chunk surround. At seed `62231` it selects desert chunks `x=88..89, z=-200..-199` and plains chunks `x=-16..-15, z=32..33`. After loading them to `FULL`, it counts dry surface columns whose actual surface biome matches the selected biome in both the noise grid and the level's biome lookup. Crying obsidian is a conspicuous single-block marker; the fixture requires air above the surface, with no substrate restriction. Both biomes therefore offer valid surfaces, but only desert is attached. The sampler checks that each marker is at the first block above the dry surface. Any naturally occurring crying obsidian (e.g. a ruined portal) in the sampled control would invalidate the experiment, not be silently ignored.

The reports require equal eligible-column counts and SHA-256 digests of the generator's base noise columns between candidate and control for each chunk. This matches underlying terrain, not every final non-marker block: vanilla decoration can differ when the registered feature list changes its RNG indices. Both runs use the same normal world preset, biome source, coordinates and seed.

Ore uses eight attempts per chunk with absolute origins at Y=-30..-18 and vein size eight. The size-eight Java 26.3 `OreFeature` samples endpoint offsets in [-2, 0] and ellipsoid radius at most one; the oracle conservatively allows ±5 around the origin interval, i.e. Y=-35..-13 inclusive. It samples every block from Y=-64 through 319, requires at least two populated origin-height bins, and rejects any ore marker outside the conservative window or anywhere in the control. This is a finite-sample occurrence/exclusion check, not exact position, frequency, distribution parity, or evidence for other feature families.
