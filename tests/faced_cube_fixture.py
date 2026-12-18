"""Original linked full cube authored with six recognizable direction colors."""
import json
import struct
import zlib

from tests.fixtures import _bytes, _pack


COLORS = {"down": (34, 222, 81), "east": (222, 54, 217), "north": (44, 71, 210),
          "south": (225, 194, 58), "up": (236, 57, 59), "west": (22, 218, 220)}
SOURCE_BLOCK = "Logic/blocks/tile.json"
SOURCE_ATLAS = "Art/Nested/textures/terrain_texture.json"
NAMESPACE = "claylab"
BLOCK = f"{NAMESPACE}:tile"


def sprite(rgb, width=16, height=16, alternate=None):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    color_type = {3: 2, 4: 6}[len(rgb)]
    row = b"\x00" + bytes(rgb) * width
    first = row if alternate is None else b"\x00" + bytes(alternate) + bytes(rgb) * (width - 1)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type,
            0, 0, 0)) + chunk(b"IDAT", zlib.compress(first + row * (height - 1))) + chunk(b"IEND", b""))


def build(root, *, paired=False):
    behavior, resources = _pack(NAMESPACE, "Faceted Clay", 100, extra=False)
    block = behavior["blocks/tile.json"]
    materials = block["minecraft:block"]["components"]["minecraft:material_instances"]
    materials.clear()
    atlas = resources["textures/terrain_texture.json"]["texture_data"]
    for face, rgb in COLORS.items():
        key = "wall_tile_" + face
        path = "textures/art/" + key
        materials[face] = {"texture": key, "render_method": "opaque"}
        atlas[key] = {"textures": path}
        resources[path + ".png"] = sprite(rgb)
    if paired:
        behavior["items/tile.json"] = {"format_version": "1.26.0", "minecraft:item": {
            "description": {"identifier": BLOCK}, "components": {
                "minecraft:icon": {"textures": {"default": "chip_icon"}},
                "minecraft:max_stack_size": 8, "minecraft:block_placer": {"block": BLOCK}}}}
        loot = "loot_tables/blocks/face_tile.json"
        block["minecraft:block"]["components"]["minecraft:loot"] = loot
        behavior[loot] = {"pools": [{"rolls": 1, "entries": [{"type": "item", "name": "claylab:chip",
                       "functions": [{"function": "set_count", "count": 3}]}]}]}
    for prefix, files in (("Logic", behavior), ("Art/Nested", resources)):
        for relative, value in files.items():
            path = root / prefix / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(value))
    return root


def edit(path, mutate):
    data = json.loads(path.read_bytes())
    mutate(data)
    path.write_bytes(_bytes(data))
