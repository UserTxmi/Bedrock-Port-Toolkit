# Red dye shapeless recipe runtime probe (#15)

Run from the repository root with the same Java 25, Gradle 9.8.2 and Fabric/Minecraft 26.3 setup as the repository's generated-fixture checks. In a POSIX shell, use fresh output paths (the probe does not overwrite a source archive or an overlay):

```sh
scratch=$(mktemp -d)
python -B -m tests.red_dye_probe build "$scratch/red-dye.mcpack"
python -B -m bedrock_port convert "$scratch/red-dye.mcpack" "$scratch/plain"
gradle -p "$scratch/plain" build runGameTest
python -B -m tests.red_dye_probe check "$scratch/plain"

python -B -m bedrock_port convert "$scratch/red-dye.mcpack" "$scratch/with-oracle"
python -B -m tests.red_dye_probe prepare "$scratch/with-oracle" "$scratch/overlay"
gradle -p "$scratch/with-oracle" -I ../overlay/overlay.gradle build runGameTest
python -B -m tests.red_dye_probe check "$scratch/with-oracle" --oracle
```

The plain run checks three generated crafting tests. The second run adds five independent named tests: modern yields one red dye; legacy yields two red dye; black yields one black dye; ink sac and empty input do not match; invalid legacy `data: true` is absent from the recipe manager. The oracle looks up each recipe by ID and supplies its own ingredients and output expectations. Only the separate `gametest` source set is overlaid. Each project's `build/test-results/gameTest/results.xml` retains the named results.

## Manual check

Install the **plain** production `build/libs/bedrock-port-generated-1.0.0.jar` and Fabric API `0.167.0+26.3` in a fresh Minecraft Java 26.3 profile with Fabric Loader `0.20.1` (Java 25). Do not install alongside other toolkit outputs that use the same generated mod ID. In a test world, use `/give @s minecraft:black_dye 16`, then use a crafting table and place one black dye per slot in the following combinations:

| Input | Expected output |
| --- | --- |
| 1 black dye | 1 red dye |
| 2 black dye in separate slots | 2 red dye |
| 3 black dye in separate slots | 1 black dye |
| 4 black dye in separate slots | No fixture result |

An ink sac is also a negative control for these fixture IDs, but vanilla can craft black dye from an ink sac; use the recipe-ID GameTest to distinguish that vanilla recipe. The probe makes no recipe-book unlock, UI, or Bedrock gameplay parity claim.
