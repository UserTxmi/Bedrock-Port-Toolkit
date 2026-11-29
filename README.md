# Bedrock Port Toolkit

A work-in-progress toolkit for porting Minecraft Bedrock add-ons to Fabric.

Requires Python 3.11 or newer. From a local checkout, no installation is needed:

```sh
python -m bedrock_port inspect INPUT
python -m bedrock_port convert INPUT OUTPUT
python -m tests.fixtures DIRECTORY
python -B -m unittest discover
```

`inspect` reads an unpacked add-on or ZIP-based `.mcaddon`/`.mcpack` without
extracting it. Its JSON inventory classifies entries as `automatic`, `manual`, or
`unsupported` in the `compatibility` field and counts them in
`compatibility_totals`. Separately, `status: planned` means `convert` emits
all or part of the entry. Partial conversions are `manual` and list their
limitations in both the inventory and `emitted` records. Entries not emitted
have `status: unsupported` and a reason; they can be `manual` or `unsupported`
in `compatibility`. The legacy `counts.unsupported` counts all non-emitted
entries; use `compatibility_totals` for the three-way breakdown. Invalid or
unreadable inputs exit with an error. `convert` writes a Fabric project to a
separate directory and does not run Gradle.

Behavior and resource packs can use manifest format 2 or 3, including mixed
formats in one add-on. Pack dependencies match by UUID and exact version:
a plain `"2.0.0"` matches `[2, 0, 0]`, while prerelease and build metadata
are retained and must also match. The inventory reports a version vector
when possible and otherwise reports the full SemVer string. This is manifest
reading for inventory and planning, not a Bedrock manifest validator or a
conversion of custom pack settings. Script modules and script API dependencies
are reported but not converted.

`inspect` and `convert` share a fixed limit of 65,536 entries per input,
including directories and members of nested `.mcpack` archives. Size limits
are unchanged: 16 MiB per member and 128 MiB total, using uncompressed ZIP
member sizes. The top-level archive file also cannot exceed 128 MiB.

The 0.3.1 regression tests exercise `inspect` with a synthetic add-on in
unpacked, flat `.mcaddon`, and nested `.mcpack` layouts, and check the entry
limit. No proprietary add-on was tested.

Version 0.2.0 adds automatic conversion for recognized full-block pillars with
X/Y/Z placement and side/end textures; equipment properties such as durability capacity,
main-hand attack bonuses, handheld models, and player armor slots; shapeless
crafting and regular furnace smelting; and simple block loot with item drops.

- Stair, slab, and wall traits alone are `manual`: confirm geometry, collision,
  waterlogging, and behavior such as corners, merging, or connections.
- Damageable items retain durability capacity, not Bedrock wear hooks.
  Wearable items retain the equipment slot, not worn visuals. Nonzero
  protection requires manual conversion because the damage reduction formulas
  differ. Custom mining and combat behavior need manual Java rules.
- A shapeless recipe with a validated item unlock can be crafted, but
  preserving its recipe-book unlock requires manual implementation.
- Block loot supports fixed or ranged pool rolls, weighted item entries, and
  a fixed `set_count`. Loot outside this subset, including conditions and nested
  tables, is `unsupported`; recreate it manually.

## Convert structures

```sh
python -m bedrock_port inspect INPUT --rotation 90
python -m bedrock_port convert INPUT OUTPUT --rotation 90
```

Version 0.3.0 batch-converts supported `.mcstructure` files under behavior-pack
`structures/NAMESPACE/` to native Java NBT templates. Rotation is clockwise
when viewed from above: `0` (default), `90`, `180`, or `270` degrees. Both
coordinates and supported axis/facing states are rotated before emission.

The converter supports format-1 structures with a primary block layer and an
empty secondary layer. It preserves explicit air and omitted cells. Palette
rules cover selected vanilla blocks (such as stone, bone blocks, and carved
pumpkins) and pack-visible converted custom cubes and pillars. Missing
dependencies and unrecognized states require manual work. Malformed NBT,
populated secondary layers, entities, and block-entity data are not converted.
Check the report for each entry's reason.

NBT emission is not proof of placement. Generated server GameTests check that
Minecraft loads and places eligible templates (at most 16 blocks per axis).
The independent Structure Lab oracle also checks specific coordinates, block
states, and air versus omitted cells. These checks do not establish fidelity
for arbitrary templates or natural structure spawning.

### Compare conversion coverage and time

From this checkout, supply trusted local source trees for v0.2.0 and the candidate:

```sh
python -B -m tools.compare_versions ADDON --baseline OLD_DIR --baseline-id v0.2.0 --candidate NEW_DIR --candidate-id COMMIT --runs 3
```

The JSON reports automatic, manual, unsupported, and emitted counts on the same
input and denominator, both overall and for structures. Missing entries count
as unsupported. It also reports the change in automatic coverage in percentage
points and median elapsed conversion time, excluding Gradle and Minecraft.

## Convert and validate world generation

The converter emits Java 26.3 configured features for supported ore veins and
simple single-block placement. Supported feature rules attach them to reviewed
vanilla Overworld or desert biomes, with bounded attempt counts, uniform chunk
scatter, and supported height or heightmap placement. Bedrock and Java can
produce different positions, vein shapes, and densities from the same seed.

Version 0.4.1 also emits bounded trees and feature compositions as partial
conversions (`compatibility: manual`, `status: planned` when emitted):

- `tree_feature`: straight trunks with fixed or ranged heights up to 15
  blocks, pine or fancy canopies, one explicit soil block, and whole-block
  ground and replacement lists. Replacement must allow air; non-air
  pass-through, roots, and other canopy types are not translated. Java
  foliage, replacement checks, and survival can differ.
- `weighted_random_feature`: up to 256 children with positive integer weights
  totaling at most 2,147,483,647.
- `scatter_feature`: 0–4,096 attempts, fixed or inclusive uniform integer
  offsets within −16…16 per axis, and one whole-percent or exact rational
  chance per invocation (reduced denominator at most 2,147,483,647). Molang,
  floor projection, and other distributions are not translated.
- `aggregate_feature`: up to 256 children with `none`, `first_success`, or
  `first_failure`; the early-out modes use generated Java runtime code. Java
  attempts children in list order, which Bedrock does not guarantee.

Required blocks and child features must resolve in the owning pack or through
its manifest dependencies. Missing, unsupported, or cyclic dependencies block
the affected graph; depth is capped at 32 and invocation work at 65,536 per
decoration origin. Custom biomes and natural structure placement still require
manual work; a converted NBT template does not establish its anchor or facing.

### Individual eligibility and pack blockers

For affected entries, `inspect` and `convert` report `individual_eligibility`
with `basis: declarative_only`, `status` (`eligible`, `partial`, `manual`,
or `unsupported`), and a `reason` or `limitations` when applicable.
`individual_eligibility_totals` counts these diagnoses separately from
`compatibility_totals`. A pack with recognized script blockers has a
`whole_pack` report: `status: blocked`, `script_blockers` (source `pack_uuid`
and `reason`), `script_side_effects: unknown`, and `parity: not_verified`.

The diagnosis rechecks the original content with only recognized script
manifest blockers set aside; it still enforces required dependencies and does
not change what `convert` emits from the unchanged original. Running the
converter on a copy with script declarations removed is a separate diagnostic
on modified input, not evidence that the original converts or works without
its scripts.

### Fresh Overworld checks

CI runs the original Ore Lab fixture in two fresh, normal Java Overworlds. The
candidate is the unchanged Bedrock conversion, and the matched control omits
only the generated biome attachment. This checks natural occurrence of the
ore marker, not exact distribution or other feature families. With Java 25 and
Gradle 9.8.2 on PATH, run from the checkout root in a POSIX shell and stop on any
failure:

```sh
scratch=$(mktemp -d)
python -B -m tests.world_fixture build "$scratch/input"
python -B -m bedrock_port convert "$scratch/input/ore-lab" "$scratch/candidate"
python -B -m tests.world_fixture prepare "$scratch/candidate" "$scratch/control"
python -B -m tools.warm_worldgen_probe "$scratch/candidate" "$scratch/warm.log" --cache "$scratch/gradle"
python -B -m tests.worldgen_probe run "$scratch/candidate" "$scratch/control" "$scratch/evidence" --cache "$scratch/gradle"
python -B -m tests.worldgen_probe check "$scratch/evidence"
```

The warm-up resolves Gradle dependencies online in a disposable project copy;
it does not launch Minecraft. The measured runs are offline and use seed
`62231`, chunks `x=32..35` and `z=32..35`, and heights `Y=-32..-16`. The check
requires all 16 chunks per world, at least one emerald block in the candidate,
and none in the control. The evidence directory retains the two Gradle logs
and JSON reports. See the [probe README](tests/worldgen_probe_assets/README.md)
for sampling and cache details.

CI also converts the original [Grove Circuit fixture](tests/graph_probe_assets/README.md),
checks the generated sources, then runs the native probe offline using the same
warmed Gradle home. The probe checks JAR contents and loading separately from
natural generation in four fresh, matched normal Overworld chunks. Its control
omits only the biome attachment. The marker check covers the tree layout,
fixed scatter offsets, both weighted choices, and absence of the third-child
fallthrough marker. The second child makes zero placement attempts, so the
sample cannot distinguish stopping on that failure from stopping immediately
after the successful first child. It does not measure branch frequencies,
leaf survival, or Bedrock parity.

## Validate original fixtures

With Java 25 and Gradle 9.8.2 installed, run these commands from the checkout
root to validate the original content fixtures:

```sh
python -B -m tests.fixtures output/fixtures
python -B -m bedrock_port convert output/fixtures/clay-lab output/claylab
gradle -p output/claylab build runGameTest
python -B -m tools.verify_build output/claylab claylab
python -B -m bedrock_port convert output/fixtures/pixel-kiln.mcaddon output/pixelkiln
gradle -p output/pixelkiln build runGameTest
python -B -m tools.verify_build output/pixelkiln pixelkiln
python -B -m tests.advanced_fixture output/fixtures
python -B -m bedrock_port convert output/fixtures/enamel-works output/enamelworks
gradle -p output/enamelworks build runGameTest
python -B -m tools.verify_build output/enamelworks enamelworks
```

The verifier requires exactly three passing server GameTests each for Clay Lab
and Pixel Kiln and eight for Enamel Works. It also checks each Minecraft 26.3
production JAR for GameTest leakage. Projects write JARs to `build/libs/` and
reports to `build/test-results/gameTest/results.xml`. For manual client testing,
run `gradle -p output/enamelworks runClient` (substitute either other project
as needed). Passing server tests does not validate visuals. The converter
reports but does not preserve Bedrock creative menu category, group, or
visibility metadata.

To validate Structure Lab in fresh output directories at both CI rotations:

```sh
python -B -m tests.structure_fixture output/structure-input
for rotation in 0 90; do
  project="output/structure-$rotation"
  overlay="output/oracle-$rotation"
  python -B -m bedrock_port convert output/structure-input/structure-lab "$project" --rotation "$rotation"
  python -B -m tests.structure_oracle "$project" "$overlay" "$rotation"
  gradle -p "$project" -I "$overlay/overlay.gradle" build runGameTest
  python -B -m tools.verify_structure_build "$project"
done
```

For each rotation the verifier requires exactly two passing placement tests and
two passing oracle tests. The production JAR must contain only the two expected
structure templates, with no test mod, oracle, or test arena.

Keep custom Java and resources in `src/main/java` and `src/main/resources`.
The toolkit owns `build.gradle`, `settings.gradle`, and the files it records
under `src/generated/main/` and `src/generated/gametest/` in
`.bedrock-port-generated.json`. Regenerating updates unchanged generated files
and removes stale ones; it refuses to
proceed if generated files were edited or an unowned file conflicts. Do not
edit the ownership manifest or run concurrent conversions into the same
project. Keep conversion outputs and add-ons outside the checkout (or in an
ignored `output/` directory); generated projects include converted assets.

The toolkit’s own code is MIT-licensed. Do not commit original add-ons,
third-party binaries or assets, credentials, or unauthorized derivatives.
