# Frontier Survey: registry attachment and natural template probe

Run from the checkout root in a POSIX shell with Java 25 in `JAVA_HOME` and Gradle 9.8.2 on `PATH`. Use only the original generated fixture below, not a third-party pack. Stop on error; use new paths for each experiment:

```sh
set -e
scratch=$(mktemp -d)
python -B -m unittest tests.test_frontier_probe tests.test_graph_probe tests.test_worldgen_extra_probe tests.test_worldgen_probe
python -B -m tests.frontier_probe build "$scratch/bedrock"
python -B -m bedrock_port convert "$scratch/bedrock" "$scratch/candidate" > "$scratch/conversion.json"
python -B -m tests.frontier_probe source "$scratch/candidate"
python -B -m tools.warm_worldgen_probe "$scratch/candidate" "$scratch/warm.log" --cache "$scratch/gradle"
python -B -m tests.frontier_probe run "$scratch/candidate" "$scratch/evidence" --cache "$scratch/gradle"
python -B -m tests.frontier_probe check "$scratch/evidence"
```

On Windows use Git Bash and pass `--gradle /path/to/gradle.bat` to warm and run if needed. Skip the online warm-up when supplying a prewarmed, disposable Gradle user home; see the [shared bootstrap/cache contract](../worldgen_probe_assets/README.md). The two native Gradle calls run offline with a 180-second limit **each**, two workers and a 1 GiB Gradle heap. The dedicated server JVM uses a 2 GiB heap and four active processors.

## What the evidence means

- **Conversion** (`conversion.json`, `source`): the authored Bedrock pack declares two custom biomes, two exact-tag marker rules, and an asymmetric `.mcstructure` with its own vanilla Overworld feature rule. The expected result is nine planned and emitted entries, zero unsupported. The source check requires the emitted registry resources, both exact Fabric biome modifiers, the constrained rotated template configuration, its NBT, and the runtime registration and one Java attachment. Use the unchanged converter output; the check is not provenance authentication.
- **Build and registry load** (`evidence/{candidate,control}.log` and `attached` in the JSON): the matched control omits only the two biome modifier resources and the one generated Java attachment statement. It retains both biome definitions, all configured/placed features, the template and the runtime registration. Both production JARs are checked against their respective resource snapshots and must not include the probe or its dimensions. The separate test source set reuses the offline dedicated Fabric bootstrap and fresh `world/` guard. After registry load the sampler resolves both emitted biomes by ID and inspects their actual decoration lists, including the vegetation decoration step; the candidate saltflat must have exactly both placed rules and the drybank none. The control must register both with no attached rules.
- **Natural generation** (`evidence/{candidate,control}.json`): seed `62231`, chunks `x=-16..-15, z=32..33`, `FULL`, blocks `Y=-64..319` in each of three dimensions. All three use standard Overworld noise settings. The production biome is registry-only: `frontier_test:included` and `frontier_test:excluded` are **test-only level stems** using fixed biome sources for `frontier_survey:saltflat` and `frontier_survey:drybank`. Both markers must naturally occur in the included chunks, and neither may occur in excluded or normal Overworld chunks, or in any control chunks. This does not show spontaneous custom biome selection in the normal Overworld. The sampler compares candidate/control chunk biome sets and SHA-256 digests of unpopulated noise columns; it does not require identical final vanilla decoration.
- **Template placement**: `minecraft:overworld` keeps its normal multi-noise biome source. Its sundial rule comes only from the converter. No commands, manual placements, or test-only features are used. The authored south-facing 2×2×3 template rotates clockwise to a west-facing 3×2×2 footprint. Each crying-obsidian anchor in the sample identifies the bounding corner (`x-2,y,z`). The report records the full footprint (including across a chunk edge), checking the asymmetric stone base, offset west-facing carved pumpkin, horizontal bone axis rotated from X to Z, open cells, and sturdy upper surfaces under all six columns. At least two distinct complete sundials must be present, only in the normal Overworld; the control must contain no anchor. This witnesses this fixture's post-generation geometry and support, not rejection behavior for every possible site, Bedrock parity, or a general structure-generation guarantee.

## Random/default orientation and `xyz` height probe

Repeat the same build, convert, source, run and check sequence in separate fresh directories for each of `random` and `omitted`. Pass `--variant random` or `--variant omitted` to **each** Frontier command (not to `bedrock_port convert`). The fixed fixture above remains the default. Each variant has its own attachment-disabled control and uses the same seed, dimensions, and sample area as the fixed fixture.

- `random` sets `facing_direction` explicitly and `omitted` leaves it out. Each candidate must show at least two distinct natural cardinal orientations. The sampler locates the authored corner marker and verifies the complete 2×2×3 or 3×2×2 footprint, pillar axis, air cells, and all six support columns. The control must contain no markers. This checks the final rotated geometry and supports, not the original Bedrock anchor or the rejected/search-site history.
- The tuff rule instead uses `underground_pass` with `xyz` and an independent uniform Y in `[-40, -36]`, replacing deepslate. The sampler checks `UNDERGROUND_ORES` for tuff and `VEGETAL_DECORATION` for the emerald rule in the actual biome registration, presence in the included test dimension, exact exclusions, and every tuff marker's Y. This does not establish stage equivalence beyond the existing bounded mappings. `first_pass`, `before_surface_pass`, and `final_pass` remain manual; `xyz` with a heightmap of scattered X/Z is not translated because Z has not yet been evaluated.

The bounded branchless `fancy_trunk` mapping needs a separate runtime sample; these markers are not trees. This probe does not replace the full original-addon comparisons or establish coverage for private inputs.
