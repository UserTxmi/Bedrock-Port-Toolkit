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
entries; use `compatibility_totals` for the three-way breakdown. Resource packs
are linked by manifest UUID and version. Invalid or unreadable inputs exit
with an error. `convert` writes a Fabric project to a separate directory and
does not run Gradle.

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

With Java 25 and Gradle 9.8.2 installed, run these commands from the checkout
root to validate all three original fixtures:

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
