# A dry non-merging half block (candidate)

This deliberately narrow, authored pattern resembles the documented
[vertical_half placement example](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/blockreference/examples/traits/placement_position#using-vertical_half).
The top half is selected on a bottom face or on a side strictly above its midpoint.
Clicking an exposed half does **not** merge it into a double slab. The sample
sets one [water rule](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/blockreference/examples/blockcomponents/minecraftblock_liquid_detection)
explicitly: blocking, cannot contain water. An absent/changed rule stays manual.
This is not a general Bedrock slab, shader, culling, liquid, or material converter.

The fixture requires a single linked resource pack with one matching, unrotated,
16×8×16 cuboid model; exact selection and collision boxes, one upper translation,
and an opaque uniform texture with canonical UVs. Other geometry, uncertain
textures, extra components, scripts or additional state logic do not qualify.

From the checkout root, pass a fresh absolute input directory and output directory:

    python -B -c "from pathlib import Path; import sys; from tests.test_nonmerging_half import fixture; fixture(Path(sys.argv[1]))" /tmp/half-input
    python -B -m bedrock_port convert /tmp/half-input/enamel-works /tmp/half-java
    cd /tmp/half-java && gradle --no-daemon runGameTest

In a configured Fabric 26.3 environment the generated test places the actual
BlockItem against upper/lower and side faces, checks collision and outline, and
requires the second item to occupy a neighboring cell without merging or
consuming extra items. The Python tests and javac alone do not verify gameplay.
