"""Create two original, tiny Bedrock add-ons without third-party inputs."""
import io
import json
from pathlib import Path
import struct
import sys
import zipfile
import zlib


def _png(color):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" + bytes(color))) + chunk(b"IEND", b""))


def _uuid(number):
    return f"00000000-0000-4000-8000-{number:012d}"


def _pack(namespace, title, number, *, extra):
    def manifest(kind, index):
        return {"format_version": 2,
                "header": {"name": f"{title} {kind}", "description": "Authored fixture",
                           "uuid": _uuid(index), "version": [1, 0, 0],
                           "min_engine_version": [1, 20, 0]},
                "modules": [{"type": kind, "uuid": _uuid(index + 1), "version": [1, 0, 0]}]}

    def definition(kind, name, **fields):
        return {"format_version": "1.26.0", f"minecraft:{kind}": {
            "description": {"identifier": f"{namespace}:{name}"}, **fields}}

    bp, rp = manifest("data", number), manifest("resources", number + 2)
    bp["dependencies"] = [{"uuid": rp["header"]["uuid"], "version": [1, 0, 0]}]
    item = definition("item", "chip", components={
        "minecraft:icon": {"textures": {"default": "chip_icon"}}, "minecraft:max_stack_size": 64})
    item["minecraft:item"]["description"]["menu_category"] = {"category": "items"}
    block = definition("block", "tile", components={
        "minecraft:geometry": "minecraft:geometry.full_block",
        "minecraft:material_instances": {"*": {"texture": "tile_surface", "render_method": "opaque"}}})
    recipe = definition("recipe_shaped", "tile_recipe", tags=["crafting_table"], pattern=["CC", "CC"],
                        key={"C": {"item": f"{namespace}:chip"}},
                        result={"item": f"{namespace}:tile", "count": 1})
    behavior = {"manifest.json": bp, "items/minerals/chip.json": item,
                "blocks/tile.json": block, "recipes/tile.json": recipe}
    if extra:
        behavior["items/bright.json"] = definition("item", "bright", components={
            "minecraft:icon": "chip_icon", "minecraft:glint": True})
        behavior["blocks/marked.json"] = definition("block", "marked", components={
            **block["minecraft:block"]["components"], "tag:marked": {}})
        behavior["recipes/bright.json"] = definition(
            "recipe_shapeless", "bright_recipe", tags=["crafting_table"],
            ingredients=[{"item": f"{namespace}:chip"}], result={"item": f"{namespace}:bright"})
        behavior["recipes/marked.json"] = definition(
            "recipe_shaped", "marked_recipe", tags=["crafting_table"], pattern=["M"],
            key={"M": {"item": f"{namespace}:marked"}}, result={"item": f"{namespace}:tile"})
    resources = {
        "manifest.json": rp,
        "textures/item_texture.json": {"resource_pack_name": namespace, "texture_name": "atlas.items",
                                       "texture_data": {"chip_icon": {"textures": "textures/art/chip"}}},
        "textures/terrain_texture.json": {"resource_pack_name": namespace, "texture_name": "atlas.terrain",
                                          "texture_data": {"tile_surface": {"textures": "textures/art/tile"}}},
        "textures/art/chip.png": _png((215, 101, 29)),
        "textures/art/tile.png": _png((19, 110, 180)),
        "texts/languages.json": ["en_US"],
        "texts/en_US.lang": f"item.{namespace}:chip={title} Chip\ntile.{namespace}:tile.name={title} Tile\n",
    }
    return behavior, resources


def _bytes(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, sort_keys=True).encode("utf-8") + b"\n"


def _zip(files, output):
    with zipfile.ZipFile(output, "w") as archive:
        for path, value in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(path), _bytes(value))


def build(directory):
    """Return the unpacked and archived fixture paths, in that order."""
    directory = Path(directory)
    behavior, resources = _pack("claylab", "Clay Lab", 100, extra=False)
    unpacked = directory / "clay-lab"
    for prefix, files in (("Logic", behavior), ("Art/Nested", resources)):
        for relative, value in files.items():
            path = unpacked / prefix / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(value))
    behavior, resources = _pack("pixelkiln", "Pixel Kiln", 200, extra=True)
    members = {}
    for name, files in (("Gameplay.mcpack", behavior), ("Studio.mcpack", resources)):
        data = io.BytesIO()
        _zip(files, data)
        members["Bundles/" + name] = data.getvalue()
    archive = directory / "pixel-kiln.mcaddon"
    _zip(members, archive)
    return unpacked, archive


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m tests.fixtures DIRECTORY")
    build(sys.argv[1])
