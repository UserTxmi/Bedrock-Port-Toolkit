"""Per-face UV normalization and native renderer contract.

Java face names are normals in cube-local space, before part rotation. Each
entry [u0, v0, u1, v1] is a directed atlas rectangle in pixels. Do not sort or
clamp its endpoints. An absent face has no polygon; a zero-span UV does not
remove a declared face. Divide U and V by the atlas width and height once.

For explicit quads, number local corners by bits: bit 0 selects high X, bit 1
high Y, and bit 2 high Z. Low is origin - inflate and high is origin + size +
inflate. In the following outward-wound order assign (u0,v0), (u0,v1),
(u1,v1), (u1,v0), respectively:

    north (0, 2, 3, 1)   south (5, 7, 6, 4)
    east  (1, 3, 7, 5)   west  (4, 6, 2, 0)
    up    (1, 5, 4, 0)   down  (7, 3, 2, 6)

This changes basis from Bedrock (-X, -Y, +Z) while keeping each UV attached
to the same source corner. Use the nominal axis normal rather than computing
one from the quad, which may be degenerate for declared edge faces of planes.
Java up is -Y (low Y); Bedrock up is +Y (high Y). Opposing declared faces of a
plane remain separate, with opposite normals.
"""

_JAVA_FACE = {"north": "north", "south": "south", "west": "east", "east": "west",
              "up": "up", "down": "down"}
