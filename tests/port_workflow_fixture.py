"""Compose original README fixtures for a mixed add-on and a separate Fabric host."""
import json
from pathlib import Path
import shutil

from tests import advanced_fixture, structure_fixture
from tests.fixtures import _bytes, _png
from tests.test_custom_biomes import lagoon
from tests.test_feature_graph import feature, scatter


ASSETS = Path(__file__).parent
ITEM = 'callback_probe:moon_biscuit'
COMPONENT = 'callback_probe:after_biscuit'
MANUAL = 'src/main/java/integrationprobe/ProbeHost.java'
CONTENT = 'src/main/java/integrationprobe/EnamelContent.java'
ITEM_RESOURCE = 'src/main/resources/assets/enamelworks/items/stylus.json'
RECIPE = 'data/enamelworks/recipe/tile_recipe.json'


def write(root, relative, value):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_bytes(value))


def build(directory):
    addon = advanced_fixture.build(directory)
    shutil.copytree(ASSETS / 'callback_probe_assets/fixture', addon / 'MoonBiscuit')
    shutil.copytree(ASSETS / 'graph_probe_assets/fixture', addon / 'GroveCircuit')
    structure_fixture.build(addon)

    # A genuine diamond and a separate cycle with both a self-loop and a dependent.
    world = addon / 'GroveCircuit'
    for name, target in (
        ('left', 'anchor'), ('right', 'anchor'), ('cycle_a', 'cycle_b'),
        ('cycle_b', 'cycle_a'), ('cycle_follow', 'cycle_b'), ('loop', 'loop'),
        ('missing', 'not_declared'),
    ):
        write(world, f'features/{name}.json', scatter(f'grove_circuit:{name}', f'grove_circuit:{target}', 1))
    write(world, 'features/diamond.json', feature('aggregate', 'grove_circuit:diamond',
          features=['grove_circuit:left', 'grove_circuit:right'], early_out='none'))
    write(world, 'biomes/lagoon.json', lagoon('grove_circuit:lagoon'))
    rule = json.loads((world / 'feature_rules/circuit_rule.json').read_bytes())
    body = rule['minecraft:feature_rules']
    body['description']['identifier'] = 'grove_circuit:review_rule'
    body['conditions'].update(placement_pass='unsupported_pass', **{
        'minecraft:biome_filter': {'test': 'is_biome', 'value': 'grove_circuit:lagoon'},
    })
    write(world, 'feature_rules/review_rule.json', rule)
    write(world, 'notes/design.txt', 'Mentioning grove_circuit:diamond does not establish a dependency.\n')

    # Compose the published Hinge geometry, clip, and behavior with a tiny PNG.
    hinge = addon / 'HingeArt'
    shutil.copytree(ASSETS / 'entity_client_assets/rp', hinge)
    shutil.copytree(ASSETS / 'behavior_probe_assets/rp/entity', hinge / 'entity')
    write(hinge, 'textures/entity/hinge.png', _png((94, 41, 162)))
    logic = addon / 'Logic'
    manifest = json.loads((logic / 'manifest.json').read_bytes())
    manifest['dependencies'].append({'uuid': json.loads((hinge / 'manifest.json').read_bytes())['header']['uuid'],
                                     'version': [1, 0, 0]})
    write(logic, 'manifest.json', manifest)
    shutil.copyfile(ASSETS / 'behavior_probe_assets/bp/entities/hinge.json', logic / 'entities/hinge.json')

    host = directory / 'host'
    shutil.copytree(ASSETS / 'integration_probe_assets/host', host, copy_function=shutil.copyfile)
    # Supplemental host evidence: one typed ID, one duplicate ID and one leaf path
    # without a registration. These source files are not run by this acceptance test.
    write(host, CONTENT, '''package integrationprobe;

import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.item.Item;

class EnamelContent {
    static void register(Item chip, Item visor, Item anotherVisor) {
        Registry.register(BuiltInRegistries.ITEM, Identifier.parse("enamelworks:chip"), chip);
        Registry.register(BuiltInRegistries.ITEM, Identifier.parse("enamelworks:visor"), visor);
        Registry.register(BuiltInRegistries.ITEM, Identifier.parse("enamelworks:visor"), anotherVisor);
    }
}
''')
    write(host, ITEM_RESOURCE, {'model': {'type': 'minecraft:model', 'model': 'minecraft:item/stick'}})
    for root in ('src/main/resources', 'src/generated/main/resources'):
        write(host, f'{root}/{RECIPE}', {'type': 'minecraft:crafting_special_mapcloning'})
    return addon, host
