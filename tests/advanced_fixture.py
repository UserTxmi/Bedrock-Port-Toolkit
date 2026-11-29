"""Generate the original Enamel Works add-on at DIRECTORY/enamel-works.

Expected Fabric checks (all IDs are in the enamelworks namespace):
- chip stacks to 64; stylus stacks to 1, has 83 durability and adds 5 main-hand
  attack damage; visor stacks to 1 and equips in the player head slot.
- spindle is a native pillar with X/Y/Z placement axes and distinct side/end
  textures; tile is a cube that drops exactly three chips.
- tile_recipe is the baseline 2x2 shaped craft; press_tile crafts two tiles
  from two chips in any order; fire_tile smelts one chip into one tile.
- step_sample is a stair-trait near-miss requiring manual intervention;
  display_marker is an unsupported entity. Neither should be emitted.
"""
from pathlib import Path
import sys

from tests.fixtures import _bytes, _pack, _png


def build(directory):
    """Write the authored behavior and resource packs and return their shared root."""
    namespace = "enamelworks"
    title = "Enamel Works"
    version = "1.21.80"
    behavior, resources = _pack(namespace, title, 300, extra=False)
    for pack in (behavior, resources):
        pack["manifest.json"]["header"]["min_engine_version"] = [1, 21, 80]
    for path, document in behavior.items():
        if path != "manifest.json":
            document["format_version"] = version

    def definition(kind, name, *, traits=None, **body):
        description = {"identifier": f"{namespace}:{name}"}
        if traits is not None:
            description["traits"] = traits
        return {"format_version": version, f"minecraft:{kind}": {"description": description, **body}}

    item_atlas = resources["textures/item_texture.json"]["texture_data"]
    terrain_atlas = resources["textures/terrain_texture.json"]["texture_data"]

    def texture(atlas, key, name, color):
        path = f"textures/art/{name}"
        atlas[key] = {"textures": path}
        resources[path + ".png"] = _png(color)

    for name, label, color, components in (
        ("stylus", "Stylus", (116, 64, 93), {
            "minecraft:max_stack_size": 1,
            "minecraft:durability": {"max_durability": 83},
            "minecraft:damage": 5,
            "minecraft:hand_equipped": True,
        }),
        ("visor", "Visor", (241, 199, 121), {
            "minecraft:wearable": {"slot": "slot.armor.head"},
            "minecraft:max_stack_size": 1,
        }),
    ):
        icon = name + "_icon"
        texture(item_atlas, icon, name, color)
        behavior[f"items/{name}.json"] = definition("item", name, components={
            "minecraft:icon": {"textures": {"default": icon}}, **components,
        })
        resources["texts/en_US.lang"] += f"item.{namespace}:{name}={title} {label}\n"

    def placement(position):
        return {"minecraft:placement_position": {"enabled_states": [f"minecraft:{position}"]}}

    def material(key):
        return {"texture": key, "render_method": "opaque"}

    texture(terrain_atlas, "spindle_end", "spindle_end", (226, 171, 136))
    cube = behavior["blocks/tile.json"]["minecraft:block"]["components"]
    behavior["blocks/spindle.json"] = definition("block", "spindle", traits=placement("block_face"),
        components={**cube, "minecraft:material_instances": {
            "*": material("tile_surface"), "up": material("spindle_end"), "down": material("spindle_end"),
        }}, permutations=[
            {"condition": " || ".join(f"q.block_state('minecraft:block_face') == '{face}'" for face in faces),
             "components": {"minecraft:transformation": {"rotation": rotation}}}
            for faces, rotation in ((('east', 'west'), [0, 0, 90]), (('north', 'south'), [90, 0, 0]))
        ])
    # A full cube with stair-like placement traits is deliberately not a native stair.
    behavior["blocks/step_sample.json"] = definition("block", "step_sample", traits={
        **placement("vertical_half"),
        "minecraft:placement_direction": {"enabled_states": ["minecraft:cardinal_direction"]},
    }, components=dict(cube))
    resources["texts/en_US.lang"] += (f"tile.{namespace}:spindle.name={title} Spindle\n"
                                     f"tile.{namespace}:step_sample.name={title} Step Sample\n")

    chip, tile = f"{namespace}:chip", f"{namespace}:tile"
    loot = "loot_tables/blocks/tile.json"
    cube["minecraft:loot"] = loot
    behavior[loot] = {"pools": [{"rolls": 1, "entries": [{
        "type": "item", "name": chip, "functions": [{"function": "set_count", "count": 3}],
    }]}]}
    behavior["recipes/press_tile.json"] = definition("recipe_shapeless", "press_tile", tags=["crafting_table"],
        ingredients=[{"item": chip}, {"item": chip}], result={"item": tile, "count": 2})
    behavior["recipes/fire_tile.json"] = definition("recipe_furnace", "fire_tile", tags=["furnace"],
        input=chip, output=tile)
    behavior["entities/display_marker.json"] = definition("entity", "display_marker",
        components={"minecraft:physics": {"has_gravity": False}})

    root = Path(directory) / "enamel-works"
    for prefix, files in (("Logic", behavior), ("Art", resources)):
        for relative, value in files.items():
            path = root / prefix / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(value))
    return root


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m tests.advanced_fixture DIRECTORY")
    build(sys.argv[1])
