# Position Lab native oracle

Run from the repository root with Java 25, Gradle 9.8.2 and an existing warmed Gradle user home. Use a fresh output directory; the fixture is synthetic and needs no add-on or host project.

```sh
scratch=$(mktemp -d)
python -B -m tests.structure_position_probe build "$scratch/position.mcaddon"
for rotation in 0 90; do
  project="$scratch/project-$rotation"
  oracle="$scratch/oracle-$rotation"
  python -B -m bedrock_port convert "$scratch/position.mcaddon" "$project" --rotation "$rotation"
  python -B -m tests.structure_position_probe prepare "$project" "$oracle" "$rotation"
  gradle --offline -p "$project" -I "$oracle/overlay.gradle" build runGameTest
  python -B -m tests.structure_position_probe check "$project"
done
```

The overlay is test-only. At each angle the independent layout test uses authored coordinates and facing, inspects the block-entity NBT loaded by Minecraft, places the template, and checks the actual block entities, the closed barrel's five exact item stacks (IDs, counts, and slots, including a legacy cod and mutton ID mapping), its other slots empty, the ender chest's facing, dry state, and piston immobility, both dry slab halves, and the two prefilled air/omission witnesses. The predicate test invokes the generated configured features directly. It checks both Java grass-block states against short grass, dead bush against fern, and diamond block against diamond ore, asserting the placement result and the resulting block in every case. This is a native single-block predicate test, not a template-intersection or natural-generation claim.

The checker requires the generic template-placement test plus both oracle tests to pass. It also checks that the production JAR contains exactly the generated fixture resources under `data/position_lab/`, excludes the oracle and GameTest content, and reports its SHA-256.
