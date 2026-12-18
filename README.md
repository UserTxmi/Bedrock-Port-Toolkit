# Bedrock Port Toolkit

A work-in-progress toolkit for porting Minecraft Bedrock add-ons to Fabric.

Requires Python 3.11 or newer. From a local checkout, no installation is needed:

```sh
python -m bedrock_port inspect INPUT
python -m bedrock_port inspect INPUT --summary
python -m bedrock_port convert INPUT OUTPUT
python -m tests.fixtures DIRECTORY
python -B -m unittest discover
```

`inspect` reads an unpacked add-on or ZIP-based `.mcaddon`/`.mcpack` without
extracting it. The default output is JSON; redirect it as before with
`python -m bedrock_port inspect INPUT > inventory.json`. Use `--summary` for a
human-readable report with the add-on and its version, compatibility counts
and percentages, a breakdown by content type, reasons, and elapsed time.

The JSON inventory classifies entries as `automatic`, `manual`, or
`unsupported` in the `compatibility` field and counts them in
`compatibility_totals`. Separately, `status: planned` means `convert` emits
all or part of the entry. Partial conversions are `manual` and list their
limitations in both the inventory and `emitted` records. Entries not emitted
have `status: unsupported` and a reason; they can be `manual` or `unsupported`
in `compatibility`. The legacy `counts.unsupported` counts all non-emitted
entries; use `compatibility_totals` for the three-way breakdown. Invalid or
unreadable inputs exit with an error. `convert` writes a Fabric project to a
separate directory and does not run Gradle. To build and test the generated
project in Minecraft, see [Validate original fixtures](#validate-original-fixtures).

Behavior and resource packs can use manifest format 2 or 3, including mixed
formats in one add-on. Pack dependencies match by UUID and exact version:
a plain `"2.0.0"` matches `[2, 0, 0]`, while prerelease and build metadata
are retained and must also match. The inventory reports a version vector
when possible and otherwise reports the full SemVer string. This is manifest
reading for inventory and planning, not a Bedrock manifest validator or a
conversion of custom pack settings. `inspect` and `convert` report script
modules and Script API dependencies. The normal converter recognizes the
strict consumption case below; it does not translate JavaScript generally.

`inspect` and `convert` share a fixed limit of 65,536 entries per input,
including directories and members of nested `.mcpack` archives. Size limits
are unchanged: 16 MiB per member and 128 MiB total, using uncompressed ZIP
member sizes. The top-level archive file also cannot exceed 128 MiB.

Version 0.8.1 accepts Bedrock line comments (`//`) in resource-pack
`render_controllers/*.json` definitions (including subdirectories), in addition
to the existing allowlist: BP animations, animation controllers, entities,
items, loot tables and spawn rules; RP animations and animation controllers;
and the exact `textures/item_texture.json`, `textures/terrain_texture.json` and
`textures/flipbook_textures.json` files. Comment-like text inside strings is
preserved, and duplicate keys and malformed JSON still fail. Block comments
(`/* … */`) and comments in manifests are not accepted. Resource-pack client
entity and geometry JSON remain strict even for `//` comments. The new parsing
support removes the need to strip line comments from render-controller JSON;
it does not convert render controllers or recover the leading-block-comment
files reported in [#9](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/9).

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
- In v0.7.4, supported shapeless crafting results can use `minecraft:red_dye`
  or the exact legacy pair `{"item":"minecraft:dye","data":1}`. The result
  count is preserved (1–64, default 1). Legacy metadata is not translated
  for ingredients, unlocks, shaped recipes, or furnace recipes.
- In v0.7.5, supported shaped and shapeless crafting recipes with a nonempty
  `unlock` array of simple `{"item":"namespace:id"}` conditions get a Java
  `inventory_changed` advancement. Possessing any one listed item unlocks the
  recipe in the Java recipe book; the advancement does not change crafting
  requirements. Items must resolve to supported vanilla items or converted
  custom items visible to the recipe's pack. An absent `unlock` emits no
  advancement. Unknown conditions, additional condition fields, and unresolved
  items reject the recipe instead of dropping the requirement.
- In v0.8.1, `convert` pairs an item with an otherwise supported stateless
  full block when they are the only two declarations of that ID in the same
  behavior pack and the item explicitly declares `minecraft:block_placer`
  with just the same-ID `block` target. The item needs one supported static
  icon and may set `minecraft:max_stack_size`. Java uses one registered
  `BlockItem` for the block, with its own inventory model and stack limit;
  supported item-based recipe unlocks can refer to it without manual wiring
  ([#20](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/20)). Matching
  IDs alone do not qualify. Distinct targets, cross-pack pairs, placement
  restrictions, and stateful or custom shapes still require manual work.
- Ordinary `convert` partially ports six explicit face textures on a
  stateless block with literal `minecraft:geometry.full_block` and a
  recognized `1.x.y` block format of at least `1.21.80`. Set `down`, `east`,
  `north`, `south`, `up`, and `west` to opaque material objects that each
  resolve a static, solid-color, fully opaque 16×16 PNG. Wildcard mixtures,
  patterned or transparent textures, rotations, custom shapes, combined
  light emission, beta features, and scripts in the visible pack closure
  are outside this profile. The ordinary wildcard profile is unchanged.

  The [Java 26.3 check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50318484692)
  passed five server cases: survival placement, item consumption, full
  block shape, loot, and a recipe. The client's baked model had the expected
  six directional sprite colors and used the up sprite for particles. This
  did not test framebuffer output, UV parity, or Bedrock. On the separate
  authored fixture, ordinary conversion emitted three of three entries,
  up from one of three. The fixed eight-fixture score remains 28 of 38.
- Ordinary `convert` also accepts a fixed integer `minecraft:light_emission`
  from 0 to 15 on the supported simple, stateless opaque full cubes. The
  field requires a recognized block format version of at least `1.19.40`.
  Dynamic or conditional lighting, unknown formats, and this field in
  behavior packs containing scripts are not supported by this mapping.
  Omission still gives the same unlit block; supported same-ID placement
  items, loot and recipes continue to convert. The
  [Java 26.3 run](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50264522132)
  passed 11 cases. Source/adjacent block light measured 7/6 and 15/14, and
  0/0 for the dark control and after removal. It also checked a survival
  `BlockItem` placement, a drop of three chips, and three recipes. This
  checks Java behavior, not Bedrock parity.
- In development after v0.8.1, `convert` preserves literal
  `minecraft:glint: true` on supported simple items using a `1.x.y` definition
  format of at least `1.20.30`. It uses Java's glint override without adding an
  enchantment. Other glint values and items outside that supported subset do not
  qualify for this mapping. The [Pixel Kiln client check](tests/item_glint_assets/README.md)
  verifies that the effect is visible in Minecraft Java; it does not establish
  Bedrock rendering parity.
- For supported plain items with a recognized `1.x.y` format of at least
  `1.20.0`, `convert` accepts `minecraft:display_name` as an object with a
  single string `value`. Use a plain multiword ASCII label such as
  `Slate Token`, or an exact locale key owned by the item or its namespace.
  A key must resolve to unformatted text exactly once in every declared
  locale, including `en_US`, in one visible resource catalog. Conflicting
  conventional names, ambiguous or missing translations, formatting, and
  unsupported item components stay manual. Existing JavaScript restrictions
  are unchanged.

  [Local conversion checks](tests/test_item_display_name.py) verified the
  original item and recipe IDs, recipe result count, and generated Java
  locale mappings. The literal fixture generated the same files as its
  conventional `.lang` control. The Python suite passed 779 tests each on
  Python 3.11 and 3.12; the new name was not tested in a running game.
- Shapeless crafting copies a nonempty Unicode `group` verbatim to Java.
  Java assigns the same recipe display group ID to recipes with the same
  nonempty label, even across recipe namespaces; choose distinct labels if
  the groups should stay separate in Java. This does not establish how the
  Bedrock recipe-book UI groups those recipes. An absent or empty string leaves
  the recipe ungrouped; non-string values and unpaired surrogates reject it
  with `recipe group must be a valid Unicode string`. Grouping changes neither
  ingredients, result count, nor unlock behavior.
- Block loot supports fixed or ranged pool rolls, weighted item entries, and
  a fixed `set_count`. Loot outside this subset, including conditions and nested
  tables, is `unsupported`; recreate it manually.

## What ordinary conversion can now do

Use `python -m bedrock_port convert INPUT OUTPUT` to write one Fabric project.
The following are **partial** conversions, not claims about the whole add-on:

- **Food:** one unambiguous item and one fully resolved consumption binding
  in an isolated behavior pack. The direct single-script path for [Star Cracker on Java](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50247288823)
  kept `mechanic_probe:star_cracker`: finishing the food applied Night Vision;
  releasing early did not. The script itself is not ported. Item art and
  acquisition are not established by this check. More complex inputs still
  need analysis or the separate `generate-mechanic` workflow.

  Ordinary conversion also supports the ordered Night Vision and Speed pair
  on one directly bound item in a single behavior pack, with no other packs.
  Both effects must be literal calls on the same eater, under the exact
  validity and player-type guard. Imported pairs and multi-pack composition
  of a pair are not supported. If either call is unproven, the item is not
  emitted. The JavaScript remains `unsupported`.
  The [Java 26.3 run](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50268425855)
  used a separate JAR to test each order on `mechanic_probe:star_cracker`.
  Night Vision (137 ticks, amplifier 1) and Speed (149 ticks, amplifier 2)
  both applied, in source order, only on completion. Cancelling, eating an
  apple, and standing nearby granted neither effect.

  The [two-import Moon Biscuit Java run](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50259161725)
  kept `callback_probe:moon_biscuit`. Only the eater got Speed after completing
  the 31-tick use. Cancelling, eating an apple, and standing nearby did not
  grant Speed.

  With just one behavior pack and no other packs, ordinary conversion can
  follow one or two literal same-pack side-effect imports with no symbol
  bindings to a fully resolved registration with one supported effect. Only
  the item emits; the two or three JavaScript files still report
  `unsupported`. The one-import fixture produced the same 12 generated files
  byte for byte as the two-import fixture and compiled against Minecraft
  Java 26.3. The linked in-game run tested only the two-import form.

  Ordinary conversion can combine one direct and one two-import profile
  from separate behavior packs. The item and custom component IDs must be
  distinct, and each binding must apply only one local effect to its own
  eater. If either binding or their independence cannot be proved, neither
  food emits. The one-import case does not extend multi-pack composition,
  callback export, or support for two effects on one item.
  In the [composite Java 26.3 run](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50262827146),
  one Fabric JAR passed six checks: both foods kept their own effects, the
  cancellation and ordinary-food controls passed, and Hinge registered and
  spawned. All four source JavaScript files remained `unsupported`.
- **Entity:** one eligible, summonable behavior entity with a uniquely
  linked model and texture and no competing ID. Without an active animation
  trigger, the pose is static. The [ordinary Hinge check](tests/convert_mob_probe.md)
  exercised `behavior_probe:hinge`: [five Java server checks and three client draws](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50251150950)
  verified the bounded behavior and static pose; the packaged texture matched
  the input. Ordinary conversion does not add natural spawning or loot.

  An explicit, unconditional `scripts.animate` alias can select one
  entity-age loop: one bone, two numeric linear position keyframes from
  zero offset at 0 seconds to a nonzero offset at 1 second. Ordinary conversion
  does not select a clip from a declaration alone or translate controllers,
  conditions, or locomotion animation. In the
  [Java 26.3 age-loop check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50268530986),
  two fresh clients drew the original-ID Hinge from the generated mods. The
  animated case played `animation.hinge_probe.age` over 20 ticks, with three
  first-loop samples and one after rollover; the static control had no active
  clip. The separate `generate-mob` command also accepts an explicit
  `--clip` selection for its supported walk-retimed loops.

  An explicitly bound clip of the same strict numeric shape can instead set
  `"loop": "hold_on_last_frame"`. It plays once by entity age, then holds the
  final position. Ordinary conversion still rejects `"loop": false` and
  does not translate arbitrary MoLang. In the
  [Java 26.3 hold check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50283956712),
  two clients drew Hinge. The 20-tick `animation.hinge_probe.slide` clip
  kept its final offset `(-5, -10, 3)` at observed ages 20.10, 24.06, and
  44.04 ticks, while the loop control restarted. Bedrock was not tested.

  Ordinary `convert` can also emit two static, summonable mobs in one
  project. The two IDs must be distinct, and each mob needs its own fully
  resolved behavior pack and companion resource pack, including exactly
  one matching client entity with its model and texture. The pair is not
  emitted if either binding fails. Scripts, dynamic bindings, active
  animations, and a third entity are outside this profile.

  The [Java 26.3 pair check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50363616153)
  ran the same ordinary-convert JAR on the server and client for Hinge
  (`behavior_probe:hinge`) and Trail Finch (`trail_lab:finch`). Three server
  cases covered individual spawning and joint targeting, navigation, and
  damage. The client recorded three draws per ID with its own model, PNG,
  and pose. No framebuffer comparison or Bedrock run was made. Only this
  fixture moved from zero to two emitted entities; its six auxiliary
  definitions remained unconverted.
- **Block:** an explicitly dry [non-merging half piece](tests/half_piece_assets/README.md)
  with exact lower/upper boxes and qualifying geometry/material. The
  [Java test](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50246393170)
  checked placement, collision and a second piece without merging; it did not
  verify water behavior. Other slabs and near misses are not inferred.

If a generated helper or mob asset would collide with a hand-written file at
its protected path, conversion stops before writing rather than replacing it.
Resolve the conflict or choose a fresh output directory.

**How much changed?** Run `python -B -m tools.score_conversion_corpus` from
this checkout. On the [same eight original fixtures](tools/score_conversion_corpus.md),
ordinary conversion reported output for **28 of 38 detected entries**, up
from 25. The new emissions are the Star Cracker and Moon Biscuit items and
the Hinge entity, all partial. This counts reported output, not the fraction of
an arbitrary add-on that will work. The composite food and cube-light checks
are separate runtime tests and do not add entries to this score. These
runtime checks use Java 26.3 with Fabric, not native Bedrock.

## Inventory, plan, and compare an existing project

`--help` lists commands; `COMMAND --help` shows its options. For an unpacked
add-on or `.mcaddon`/`.mcpack` archive, start with these read-only JSON views:

```sh
python -m bedrock_port capabilities --family planning
python -m bedrock_port inspect INPUT --unified --details --family worldgen
python -m bedrock_port compare-project INPUT HOST --details --family item
python -m bedrock_port plan-port INPUT --project HOST --priority impact --details
```

- `capabilities` lists syntax and limits without reading either input. Its
  exact command families are `discovery`, `inventory`, `planning`,
  `integration`, `conversion`, `structures`, `entities`, `scripts`, and
  `families`. These group commands and are distinct from source families.
- The three analysis views default to compact JSON summaries with omitted
  counts; `--details` adds evidence and stable source keys. Their `--family`
  filter selects output only, not what gets scanned or scheduled. Source
  families are `item`, `block`, `recipe`, `loot_table`, `structure`,
  `biome`, `worldgen`, `model`, `texture`, `animation`, `entity`,
  `behavior`, `script`, `mechanic`, and `unknown`.
- `inspect --unified` distinguishes `automatic` (supported for conversion),
  `partial` (limited conversion or reusable assets/evidence), `manual` (no
  supported whole conversion), and `blocked` (an issue must be resolved).
  These are source assessments, not fidelity claims. `--unified` cannot be
  combined with the legacy `--summary` or `--rotation` options.

### Inspect a family and prepare model artifacts

```sh
python -m bedrock_port capabilities --family families
python -m bedrock_port family-report INPUT --family block --id demo:first --id demo:second
python -m bedrock_port family-report INPUT --family texture
python -m bedrock_port export-family INPUT OUTPUT --family model --id geometry.example
```

`family-report` reads one bounded source snapshot and accepts the source
families listed above. With no `--id`, it selects all rows in that family;
repeat `--id` to select exact IDs without discarding same-ID occurrences.
Rows and fact locators retain inventory keys, pack UUIDs, source paths and
entries; keys distinguish occurrences. Authored facts include JSON pointers
into their original documents. Use the family-only `texture` view for
`textures/flipbook_textures.json` facts; `flipbook` is not a source family
and atlas tiles are not independent inventory IDs.

The dossier includes direct proven neighbors and, for proven replacement
items, incoming recipe and loot links. Edges retain direction, locator and
purpose, and validation links do not impose implementation order. Other
references (including unreadable or ambiguous candidates) are reported
separately. Declarations and derived static evidence are not exported
artifacts, Java runtime observations, or Bedrock fidelity. For example, a
loot link does not guarantee drops, counts, or chances; a custom component
binding does not prove callback execution or side effects. Missing or
unobserved evidence is not proof of absence. Recipe unlock declarations are
source facts; supported conversion of simple item unlock alternatives was
already available in v0.7.5 (#17). When conversion accepts a same-ID
block placer and the recipe can see its pack, `plan-port` and `family-report`
resolve supported recipe item references to the item declaration, not an
ambiguous item/block pair. Item unlock links remain validation evidence, not
implementation prerequisites.

Valid empty selections return JSON with `status: no_match` and exit 0;
`selection.unmatched_ids` lists explicit IDs not found in the snapshot.
Invalid families or IDs and input/snapshot limit errors exit 1 with a
stderr diagnostic; malformed CLI syntax exits 2. The reader limits above
apply, along with 50,000 source nodes, 200,000 relationships, and 128 ID
selectors of up to 512 characters each. The dossier reports its subset and
unreadable or incomplete evidence; a 2 MiB fact budget truncates facts
and sets `coverage.fact_limit_reached`. The command writes no artifacts.

`export-family` currently accepts only `--family model` and stages the
supported subset of normalized resource-pack geometry, not Java block or
item model assets ready for installation. Select all or repeat `--id` for
exact geometry IDs. It uses the reader limits above, at most 4,096 candidate
entries and 4,096 ID selectors, and at most 16 MiB of normalized JSON geometry.
Use a fresh, safe destination outside the input and any recognized Fabric
project. Output is never merged or overwritten. If any artifacts are staged,
`family-export-manifest.json` mirrors the JSON report and groups resource
outputs and omissions by source pack, path, entry and occurrence; hashes
identify source and emitted bytes. For example, supported geometry can be
staged while its GUI transform is listed as manual. Unknown identity and
ambiguous or unsupported geometry are not silently exported as complete.

The JSON status is `prepared` for a complete selection within this artifact
scope, `partial` for staged output with omissions or unmatched IDs, or
`no_artifacts` when nothing can be staged (no directory is created). Each
returns exit 0. Invalid selections or unsafe/existing destinations fail
rather than replacing data. Preparation does not install textures, register
content, validate Minecraft behavior, or establish parity.

### Replay the authored benchmark

See the [authored family benchmark](tests/family_benchmark_assets/README.md)
for the sealed v0.7.5 baseline, candidate command, matching and timing
policy, and required Java 25 / Gradle 9.8.2 toolchain. Both recipe arms run
through the same Minecraft Java/Fabric GameTests and production JAR check;
the #19 model comparison is artifact-only. CI runs the authored family CLI
and oracle checks plus the candidate recipe native/JAR gate, not the full
timed replay of both arms. Neither Java behavior under those controls nor
normalized model bytes establish Bedrock parity.

### Read the port plan

Only proven, required implementation edges order the Kahn ready waves
(`frontiers`). Optional or uncertain implementation links are advisory;
validation links and unresolved requirements are not invented prerequisites.
When no visible declaration resolves a client binding and a visible candidate
JSON file failed to parse, `inspect --unified` and `plan-port` report the
reference as `unknown` rather than treating it as absent or inferring an ID
from the filename. Required default model bindings stay blocked; optional
animation and client-entity links do not become prerequisites.
Tarjan strongly connected components (SCCs) report cycles, including
self-loops. `held` omits cycles, blockers, host conflicts, and dependent
work from the waves; `waiting_on` lists direct held predecessor components.
Intersect `implementation_families` with a wave for candidate parallel
batches, independent only with respect to the proven implementation edges.

`--priority` ranks within a wave. `impact` (default) prefers greater
schedulable downstream reach, then immediate unlocks (sole remaining
prerequisite at wave start), same-wave implementation candidates from the
same family, and compatibility (automatic, partial, manual); family and key
break ties. `family` sorts by family then key; `lexical` sorts by key. The
planner rejects more than 50,000 nodes or host observations or 200,000
edges. Impact uses up to 4,096 edge visits per traversal and 1,000,000 total;
`exact: false` marks a lower-bound count without truncating readiness or
cycle analysis. The plan does not estimate effort or guarantee optimality.

### Interpret Fabric host evidence

`compare-project` looks for conventional Fabric metadata, Java source, and
typed resource paths. `apparent_registration` is a recognized literal
item/block/entity registration; `present_resource` means a matching path;
`uncertain_candidate` is an ID string lead only; `missing_or_unobserved` is
not proof of absence. `conflict` flags duplicate IDs, registrations, or
resource paths, including destination collisions. The scan is limited to
16,384 entries, 1 MiB per read file, and 32 MiB total; it does not resolve
custom source sets, run Gradle or game code, or verify fidelity
(`verification: not_run`). With `plan-port --project HOST`, apparent
registrations and matching resource paths become `review_validate_existing`
work, not completed prerequisites; conflicts are held for manual resolution.
No command in this workflow writes to the host. For the supported one-callback
staging workflow, see [Stage Java for an existing Fabric project](#stage-java-for-an-existing-fabric-project).

### Read shape candidates as evidence, not conversions

In v0.7.4, `inspect --unified` and `plan-port` can include a `shape_candidates`
list, even without `--details`. The bounded stair diagnostic requires both
placement traits and a uniquely resolved source model whose cuboids form a
straight step. It names `StairBlock` as a candidate, records whether the base
collision box conflicts with the model or remains unverified, and lists
remaining blockers and validation steps. A half-height collider can omit
an upper tread; a full box can fill the recess. This does not validate
Bedrock traversal, corners, or waterlogging, and it does not change what
`convert` emits or install anything in a host.

## Analyze scripts, generate a native mechanic, or export a callback

Run these opt-in commands on an unpacked add-on or `.mcaddon` / `.mcpack`
archive. Add-on JavaScript is read statically, never executed. Use fresh
output directories outside the input.

```sh
python -B -m bedrock_port analyze-scripts INPUT > scripts.json
python -B -m bedrock_port generate-mechanic INPUT NEW_OUTPUT_DIR --item namespace:item --component namespace:component
python -B -m bedrock_port generate-mechanic INPUT NEW_PARTIAL_DIR --item namespace:item --component namespace:component --partial
python -B -m bedrock_port export-callback INPUT NEW_DIR --item namespace:item --component namespace:component
python -B -m bedrock_port export-callback INPUT NEW_DIR --item namespace:item --component namespace:component --source scripts/startup.js:12
```

### Read the static report

In v0.7.1 the scanner inspects expressions in nested templates, distinguishes
division after unambiguous calls or grouping from regex literals, and reports
more API member accesses and event candidates. A script's `complete` flag
means tokenization completed, not that all behavior was understood. Check
`packs[].diagnostics` for gaps and source locations.

`packs[].scripts[].imports` separates file resolution, binding evidence, and
linkage. The linker follows supported exact relative paths within the pack,
including named, default and namespace imports, aliases, and re-exports.
Resolving a symbol does not prove module evaluation or behavior; dynamic
imports, import attributes, cross-pack scripts, cycles, ambiguous exports,
and unproven initializers do not establish a closed graph.

`packs[].patterns[].selectors` lists exact item/component pairs. `eligible`
is a candidate, not a guarantee: generation still validates the binding, food
definition, effect operands, and output path. A `module-closed` match covers
only its module. Imports, calls, events, and literal matches do not prove
content independence. A closed graph covering all affecting packs may prove
standalone geometry bytes independent, not rendering or gameplay. Existing
conversion gates are unchanged.

In v0.7.2, `packs[].registrations[].provenance.helpers` lists the call chain
from startup to registration with each helper’s `name`, `definition_span`,
and `call_span`. Only proven unconditional, once-called, same-module helpers
can extend the startup proof; a declaration alone is not execution. Check
helper diagnostics for rejected calls. `resolved` means unique within the
verified registration scope, not proof of item binding or mechanic parity.

`packs[].state_flow.sites` lists source-located candidate calls for tags,
dynamic properties, block states, entity events, and commands. Use the
receiver and context as tracing leads, `key_span` for the argument, and
`key_origin` for its literal or supported `const` declaration when known.
`keys` groups exact keys by kind and operation; `wrapper_keys` groups candidate
wrapper calls by script, receiver spelling, and key. Their indices refer to
`sites` in scan order, not execution order. Matching keys do not establish
receiver identity, producer-to-reader flow, or persistence. Check
`diagnostics` for coverage gaps; `execution_proven` is false. The top-level
`state_flow_metrics` counts sites and groups, not proven behavior.

### Generate a native mechanic

The Minecraft Java 26.3 Fabric subset is a direct custom component on plain
food under stable `@minecraft/server` 2.x. After a server player finishes
eating, a supported `onConsume` branch applies one literal effect. The bounded
[player-guarded Night Vision and Speed pair](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50253578807)
is also available in this separate project workflow. Ordinary `convert` can
emit the [strict direct pair](#what-ordinary-conversion-can-now-do) in the
regular project; `export-callback` does not support the pair. The startup
matcher accepts an inline callback
or a supported local named startup function and traces simple `const` aliases
for the component ID and registry receiver. The registration module can be
reached through transitive static same-pack side-effect imports. Conditional,
duplicate, or ambiguous registrations and unproven loading or bindings do
not qualify for native generation.

An optional tag guard does not port the tag producer. If the branch is proven
but other behavior remains pending, `--partial` opts into a synthetic food
carrier under a different registry ID; it does not bypass loading or binding
blockers. Stdout and `mechanic-report.json` list the generated ID, source paths
and hashes, pending behavior, and limitations. `complete` describes only the
supported mechanic, not original visuals, acquisition, or whole-add-on parity.
There are no new general native equivalences for `getComponent`, `getBlock`,
or `spawnItem`. Arbitrary callbacks, tag production, persistent state, and
broader block, entity, and item mechanics remain unported.

### Export a callback for manual integration

`export-callback` requires one original item definition, one valid direct
binding to the exact custom component, a supported food definition and local
`onConsume` body, and a stable `@minecraft/server` 2.x declaration. If local
uniqueness cannot be proved, specify `--source PACK_RELATIVE_PATH:LINE`:
name the `.js` or `.mjs` file relative to the item's pack and the one-based
line where the registration call starts, not the handler or subscription line.
The location must still uniquely match a locally proven body.

The output is `ConsumptionCallback.java`, `ConsumptionProbeAdapter.java`, and
`callback-report.json` (also reported on stdout). The Java implements the
validated effect branch for a caller-supplied source, not the original item,
registration, trigger, co-bindings, or tag production. A local export is not
a Fabric project and does not show that the original callback ever runs. It
reports `status: artifact-only`, `native_eligible: false`, and
`runtime_validation: not_run`.

### Stage Java for an existing Fabric project

Use the original add-on, not an exported Java directory. Use the same selection
for both commands; add `--source PACK_RELATIVE_PATH:LINE` to both when needed
to select a locally proven registration, as with `export-callback`.

```sh
python -B -m bedrock_port plan-integration INPUT HOST --item namespace:item --component namespace:component
python -B -m bedrock_port stage-integration INPUT HOST NEW_OUTPUT --item namespace:item --component namespace:component
```

`HOST` is the existing Fabric project root. `NEW_OUTPUT` must not exist and
must be separate from both the host and the add-on. Plan prints JSON; stage
refuses reported conflicts and writes two packaged Java classes and
`integration-plan.json`. Neither command builds or changes the host.

- Review `target`, `conflicts`, and `requirements` before copying. The scan
  checks conventional paths for collisions; `target.wiring` lists textual
  leads, not proof that a registration or hook exists or is absent. Confirm
  the host’s Java 25 / Minecraft 26.3 compile setup and source set.
- Recheck the host and copy only the Java files listed by path and SHA-256 in
  `owned_files`, without overwriting; do not copy the manifest. Keep the
  host’s item registration and manually wire the reviewed `hook` to call the
  adapter exactly once on the server after the selected item’s completed use,
  with the consuming player. Do not call it on start, cancellation, or for
  other items. Check for duplicate dispatch and test in the host.

`ready-for-manual-review` and `runtime_validation: not_run` describe a source
artifact, not an applied integration, an item/entity unlock, or a complete
port. Original registration, item data, tag production, and other behavior
not implemented by the exported branch still need review.

### Validate and compare results

To compare v0.7.2 with v0.7.1, use the same unchanged original inputs. Count
resolved registrations, dependencies, state candidates, and blockers
separately from native equivalences, exported functions and callbacks,
partial and complete mechanics, unlocked content, functional entities, host
integration, and in-game observations. A build alone does not establish
runtime behavior.

CI requires native server GameTests on original public fixtures:
[Star Cracker](tests/mechanic_probe_assets/README.md) covers inline registration;
[Moon Biscuit](tests/callback_probe_assets/README.md) covers named startup and
transitive side-effect imports. The Moon Biscuit gate checks the generated
original-ID item on completion, early release, and an ordinary-food control.
The [v0.7.2 integration probe](tests/integration_probe_assets/README.md) runs
three native GameTests each in a clone of a hand-maintained Fabric host with
a reviewed hook and in a strict native build of a separate helper-registration
fixture. It checks the consumption effect, cancellation, and controls; these
are two ways of exercising the same supported effect branch.

The optional export probe uses a test adapter and synthetic carrier (and may
seed a required tag). It tests the exported branch, not original dispatch,
item behavior, or tag production. Do not count it as a native emission,
unlock, or translated mechanic. Public fixture results do not establish
Bedrock parity or private same-input coverage gains. Keep private inputs and
evidence out of the repository and hosted CI.

## Export models and animations or generate an entity preview

These opt-in commands export assets or build a preview. Ordinary conversion
can emit a [strict mob with a static pose or bounded age loop](#what-ordinary-conversion-can-now-do),
not a general model or animation port. Use a fresh directory for each command:

```sh
python -B -m bedrock_port export-models INPUT MODEL_OUTPUT --id geometry.example
python -B -m bedrock_port export-animations INPUT CLIP_OUTPUT --id animation.example.move --sample 0 --sample 0.5
python -B -m bedrock_port generate-entity INPUT PREVIEW_OUTPUT --geometry geometry.example --texture textures/entity/example.png --clip animation.example.move
```

The standalone exporters write normalized JSON, not textures or a Fabric
project. `--id` is repeatable; omit it to export all supported entries. The
stdout report lists provenance, rejections, and unmatched IDs, and no directory
is created if nothing qualifies. Models preserve supported bone hierarchies,
pivots, and rotations in Java model space. In v0.5.1, the supported modern
geometry subset gains versions `1.21.0` and `1.26.0` alongside `1.12.0`
and `1.16.0`. It accepts single-axis planes and explicit per-face UV
rectangles with signed spans; fractional sizes are supported for per-face
geometry, not box UVs. Undeclared faces are omitted for per-face geometry.
In v0.7.4, `export-models` preserves nonblank per-face `material_instance`
labels as `source_material_instances`, keyed by normalized face direction.
These are original source labels, not resolved texture paths or Java material
slots. They do not establish transparency, culling, or visual equivalence.
Native entity generation still rejects labeled geometry. Legacy geometry,
meshes, per-face UV rotation, material binding, and model or texture variants
are not translated.

`export-animations` and `generate-entity` accept `1.10.0` alongside
`1.8.0` and unversioned clips. Translation, rotation, and scale support
constant and linear keyframed tracks. Alongside numeric components, both
commands accept a bounded MoLang subset: sine or cosine of `query.anim_time`
(wrapped for looping clips) or `query.life_time` (unwrapped), with numeric
frequency, phase, amplitude, and offset. Linear interpolation evaluates both
endpoints at the current clocks. Standalone exports store the waves as tagged
JSON data. Optional repeatable `--sample` poses are numeric Bedrock-local
transforms; sample times are in seconds, and the lifetime clock uses the
requested sample time clamped at zero without loop wrapping.

`generate-entity` creates a standalone Minecraft Java 26.3 Fabric project for
one summonable render-only entity, `bedrock_port_generated:preview`. It needs
an explicit pack-relative PNG matching the model atlas; `--clip` is optional
and selects a single supported clip. It uses native Java model parts without an
extra animation library. It does not convert Bedrock behavior or client entity
bindings, and generation reports `client_validation: not_run`. General MoLang,
advanced interpolation, controllers and transitions, clip blending and
simultaneous playback, custom timing, and events are not translated.

### Validate the Hinge client fixture

Use the [original Hinge resource pack and probe commands](tests/entity_client_assets/README.md).
The [Ubuntu CI workflow](.github/workflows/ci.yml) warms the disposable Gradle
home online with the client overlay and runs the measured probe offline in a
fresh project copy under Xvfb with Mesa software rendering. The probe checks
registration, three sampled root/tip poses and the tip axis on the native draw
path, and two ordered texture markers against a no-entity framebuffer control.
Source checks, exports, and successful builds do not prove rendering or playback.
This fixture does not establish exact pixel fidelity, Bedrock parity, or
coverage for third-party add-ons.

### Validate the Prism client fixture

The [original Prism fixture and probe commands](tests/visual_extensions_assets/README.md)
add a separate hosted gate after Hinge, reusing its warmed Gradle home and
Xvfb/Mesa setup. Prism checks draws in three age windows across a 10-tick loop
([2, 4), [10, 12), and [18, 20) ticks). Root and child poses and the child axis
check wrapped animation time, unwrapped entity lifetime, and parent-space
composition. The framebuffer check compares two marker colors on one declared
north face of a fractional plane to a no-entity control, checking signed U and V
directions. Separately, the Java overlay checks that all six polygon normals
of a generated cuboid agree with its outward winding. The framebuffer does
not check the rear view, the other face directions, overlapping opposing faces,
or exact pixel fidelity.

These original fixtures show what the client checks cover, not how many models
or clips are now convertible on private add-ons. Same-input model and clip
coverage deltas against v0.5.0 and client validation on the original add-ons
remain unverified.

## Export behavior profiles or generate a functional mob

Version 0.6.0 adds two opt-in commands. In v0.5.2, `generate-entity` produced
only a render-only preview; a supported entity can now run native Java AI.
`generate-entity` is still a visual preview. Ordinary `convert` can emit the
[strict static or age-loop subset](#what-ordinary-conversion-can-now-do)
in a regular project.
Use fresh output directories outside the input:

```sh
python -B -m bedrock_port export-behaviors INPUT PROFILE_OUTPUT --id example:mob
python -B -m bedrock_port generate-mob INPUT MOB_OUTPUT --entity example:mob
```

- **Partial: `export-behaviors`.** Writes reusable JSON for recognized base
  physics and goal pieces, including accepted and rejected components,
  missing goal dependencies, and blockers. Omit `--id` for all eligible
  declarations. Exports can recover useful pieces even when the mob cannot
  be generated; they do not create a Fabric project or imply runtime parity.
  The report says `partial` when it writes profiles and `no_artifacts` when it
  creates no output directory.
- **Functional: `generate-mob`.** Generates one summonable Minecraft Java 26.3
  Fabric mob under its exact custom ID. It resolves the default geometry and
  pack-relative PNG from the same client entity in the resource pack linked by
  exact UUID and version. Optional `--geometry` and `--texture` values must
  match those defaults. Without `--clip`, a single supported unconditional
  `scripts.animate` alias plays by entity age; with no trigger the model is
  static. Explicit `--clip ID` selects a supported bound, positive-duration
  loop and opts into retiming by native walk progress, leaving the mob in its
  bind pose at rest. Unsupported or unresolved required bindings block
  generation; Bedrock controllers, animation events, and combat animations
  are not translated.

#### Conditional postspawn profiles (v0.6.1)

`export-behaviors` keeps base JSON under `namespace/name.physics.json` and
`namespace/name.goals.json`, listed in each report row's `outputs`. For an
entity with exactly one `minecraft:entity_spawned` event containing a direct,
unconditional `add` of every declared group exactly once, the exporter can
also normalize the effective physics and goals after that one invocation.
Base and group component keys must be disjoint, and every effective component
and goal dependency must pass the profile analyzers. Rejected graphs produce
no postspawn files; graph and component blockers are reported alongside the
base diagnostics.

Conditional files are listed under `postspawn.outputs` and written separately
under `namespace/.postspawn/`. Each records the spawn event, sorted active
groups, and an empty `transitions` list (no runtime dispatch is implemented).
These are declaration-time profiles, not snapshots of live health or goals.
They assume the event ran exactly once and do not cover alternate entry,
external dispatch, reinitialization, or save/load. `generate-mob` therefore
rejects these entities even when the local graph can be projected. Count base
and postspawn artifacts separately; neither is evidence of runtime parity.

#### Native behavior limits

The native subset maps current/max health, melee damage, movement speed,
knockback resistance, collision-box dimensions, gravity and ground collision,
and supported pushability settings. It uses basic terrestrial movement and
native ground pathfinding, with bounded goals for random strolling, exact
vanilla cow or player targeting, tracked melee, and following players holding
a supported item. In addition to wheat, the temptation goal accepts exact
lists drawn from wheat, beetroot, melon, pumpkin and torchflower seeds and
pitcher pods, not arbitrary items or tags. The [Java server check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50245617195)
tested the six seed items and two controls. Following is not feeding, item
consumption, or a right-click interaction. In v0.7.4, behavior formats
`1.21.40` and `1.21.70` pass the same component, event, dependency and
binding gates as earlier formats. Supported new goals are:

- `hurt_by_target` without filters, owner behavior or same-type alerting.
- `look_at_player` with priority, positive range up to 16 blocks and
  probability in `[0, 1]`; it does not acquire a combat target.
- Priority-only `random_look_around`: a stationary horizontal glance within
  ±30° for 2–4 seconds, with Java trigger timing.

Unsupported fields and goals competing for the same selector flag at the
same priority are reported. These mappings do not reproduce Bedrock
scheduling. General family filters, broader retaliation logic, ranged
attacks, aquatic or aerial navigation, natural spawn rules, direct
interactions, nonempty component groups and entity events, and scripts are
not translated. The generated mob is summonable, not naturally spawned.
The v0.7.0 mechanic generator remains separate.

### Validate the Hinge behavior fixture

The [original Hinge behavior probe](tests/behavior_probe_assets/README.md)
reproduces both checks on the same generated mob. Ubuntu CI reuses the warmed
Gradle home and runs the client offline with Xvfb and Mesa software rendering.
The server requires five named GameTests: spawn health (13/23), damage (3),
speed (0.27), knockback resistance (0.375), collision box (0.75 × 1.25 × 0.75),
and gravity; travel along a reachable ground path; exact cow selection over a
closer pig and survival player; an attributed three-point melee hit with a
shielded in-range cow and a pig left unwounded; and matched wheat versus
empty-hand trials over 90 ticks with hands and health unchanged. The route
check does not prove detours around obstacles.

The client checks a stationary bind pose and two distinct moving poses during
pursuit on the native model-feature draw path, against the authored offsets
and native walk phase. This is not a framebuffer, animation-event, or full-loop
seam check. The original fixture establishes a runtime check for the supported
subset, not Bedrock parity or a same-input coverage delta against v0.5.2 on
private add-ons. CI also runs the separate Hinge `--goals` variant from the
same [probe instructions](tests/behavior_probe_assets/README.md#observation-and-retaliation-13--14).
Its three server tests check retaliation priority without alerting an unhurt
neighbor, in-range player gaze without a combat target, and idle gaze against
a matched mob without that goal. They do not test client rendering.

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
pumpkins), top and bottom polished tuff slabs without waterlogging, and
pack-visible converted custom cubes and pillars. Normal conversion accepts
position records only for closed barrels, unnamed enchanting tables, and dry
ender chests with supported Bedrock fields. Their NBT stays attached to the
same block as it rotates. Ender chests require a matching position record
with an empty `Items` list and an exact cardinal facing; player inventories
are not part of the template. Ordinary chests remain unsupported: a Bedrock
single chest can be pushed by a piston, but its vanilla Java counterpart
cannot. Closed barrels preserve supported plain item stacks
with `Damage: 0`, `WasPickedUp: 0`, distinct slots 0–26, and counts within the
mapped Java stack limit. Mappings include the existing verified vanilla item
subset plus cooked chicken, cookies, emeralds, legacy `cooked_fish` →
`cooked_cod`, and `muttoncooked` → `cooked_mutton` (all `minecraft:`).
Unsupported items or extra stack fields reject the template, rather than
silently discarding inventory. Tick queues have no Java structure equivalent;
other block-entity data, entities, populated secondary layers, and malformed
NBT are also rejected. Missing dependencies and unrecognized states require
manual work. Check each entry's reason; this does not establish conversion
of the original #4 add-on.

NBT emission is not proof of placement. Generated server GameTests check that
Minecraft loads and places eligible templates (at most 16 blocks per axis).
The independent Structure Lab oracle also checks specific coordinates, block
states, and air versus omitted cells. The independent
[Position Lab probe](tests/structure_position_probe_assets/README.md) checks
loaded NBT and placed block entities (including five exact barrel stacks and
a dry ender chest’s facing and piston immobility), dry slab halves, and
air/omission controls at 0° and 90°. It also checks the
whole-block predicates in
configured single-block features, not template intersection at runtime.
Neither structure oracle establishes fidelity for arbitrary templates or
natural structure spawning.

### Export standalone structure templates

```sh
python -m bedrock_port export-structures INPUT NEW_OUTPUT_DIR
python -m bedrock_port export-structures INPUT NEW_OUTPUT_DIR --rotation 90
```

Use a dedicated, nonexistent output directory outside the input and any
generated project. This opt-in partial export considers only validated format-1
behavior-pack templates from packs with recognized script blockers. Those
blockers stay in the inventory, and any other manifest issue excludes the
template. The behavior pack may depend on one pure resource pack in the same
input, linked by exact UUID and version. The resource pack may link back to
the behavior pack by exact UUID and version but may have no other dependencies.
Unresolved links and other dependency chains exclude the template. No
resource-pack files are exported. The entire palette must consist
of supported vanilla block states. Entities, block position data, nonempty
secondary layers, empty templates, and colliding output IDs are excluded.

The JSON report lists selected and rejected entries. If nothing qualifies,
it reports `no_artifacts` and creates no directory. Otherwise it reports
`partial` and writes only Java NBT under
`NEW_OUTPUT_DIR/src/generated/main/resources/data/NAMESPACE/structure/`.
Do not reuse this directory for `convert`. This does not create a Fabric
project or export placement rules, scripts, or gameplay. Script side effects
are unknown; Java loading, placement, and Bedrock parity are not verified by
the export.

### Compare conversion coverage and time

From this checkout, supply clean, distinct trusted source trees and their full
commit SHAs. For a v0.7.5 release comparison, use the commit behind `v0.7.4`
(`6ae5a30f0612c2dafb146ebe0caa7b51f8a1dbf2`) as the baseline and the sealed
release candidate commit as the other revision:

```sh
python -B -m tools.compare_versions ADDON --baseline OLD_DIR --baseline-id BASE_SHA --candidate NEW_DIR --candidate-id CANDIDATE_SHA --runs 3
```

Verify the checkout and input hashes before and after each comparison. The JSON
reports automatic, manual, unsupported, and emitted counts on the same input and
denominator, both overall and for structures. Missing entries count as
unsupported. It also reports the change in automatic coverage in percentage
points and median elapsed conversion time, excluding Gradle and Minecraft. A
comparison does not validate runtime behavior or production JAR provenance.

## Convert and validate world generation

The converter emits Java 26.3 configured features for supported ore veins and
simple single-block placement. Single-block and template intersection predicates
match legacy `minecraft:grass` and `minecraft:deadbush` as whole Java blocks
(`minecraft:grass_block` and `minecraft:dead_bush`); these aliases are not
placement defaults. Stateless `minecraft:diamond_block` is accepted in those
predicates and as the placed block for single-block features. Supported feature
rules attach them to reviewed vanilla Overworld or desert biomes, with bounded
attempt counts, uniform chunk scatter, and supported height or heightmap
placement. In v0.7.4, `xyz` evaluation order is accepted for independent
fixed or uniform heights, not for heightmaps that depend on scattered X/Z.
The existing `underground_pass` mapping targets Java `UNDERGROUND_ORES`;
`first_pass`, `before_surface_pass`, and `final_pass` remain manual. In Java,
`RAW_GENERATION` decoration follows terrain generation, surfaces already
exist before `UNDERGROUND_ORES`, and `TOP_LAYER_MODIFICATION` is not a
verified callback after Bedrock's `after_sky_pass`. With `xyz`, a Bedrock
heightmap expression reading `worldz` (including `?? 0`) runs before Z scatter;
Java's placement queries the already scattered Z, which can change the height.
The pre-scatter value has not been verified in Bedrock. These forms receive
specific rejection reasons rather than approximate placement. Even for
supported rules, the same seed can produce different positions, vein shapes,
and densities in Bedrock and Java.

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
decoration origin.

Version 0.4.2 adds three bounded mappings:

- **Custom biomes:** emit registry definitions with approximate climate and
  attach supported feature rules to visible custom IDs using exact ID/tag
  selectors. The default Overworld does not select these biomes; Bedrock
  terrain, surfaces, and mob spawns are not recreated.
- **Conditional template placement:** supported `structure_template_feature`
  rules can place a resolved Java NBT template during decoration. The subset
  supports grounded, unburied, whole-block intersection, and bounded
  nearby-site checks. It supports fixed cardinal facing and, in v0.7.4,
  chooses a random cardinal orientation per attempt for explicit `random`
  or omitted facing. It assumes a south-facing authored template and uses
  Java site and anchor rules; Bedrock search order, anchor behavior, and
  seed parity are not established.
- **Branchless trees:** bounded, unit-width and unit-scale `fancy_trunk` with
  zero branch controls maps to a straight Java trunk as a partial conversion.
  Branching and foliage altitude are not reproduced.

Reserved `minecraft:` worldgen override IDs still require manual work; they
are not aliases for Java built-ins.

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

CI also runs the original [Frontier Survey fixture](tests/frontier_probe_assets/README.md)
using the warmed Gradle home and fresh candidate/control worlds. It checks
that two rules decorate only the selected custom biome in test-only fixed-biome
dimensions, and that the rotated template generates naturally in the normal
Overworld with the expected geometry and support. Separate `random` and
`omitted` runs each require at least two natural cardinal orientations and
verify an `xyz` underground marker at Y = −40…−36 in matched worlds. The
`issue12` run uses the same seed, dimensions, and sample area: it requires the
independent `xyz` tuff marker in the candidate at the authored height, no
marker in the attachment-disabled control, and no diamond placements from the
four rejected rules in either world. These checks do not test natural
custom-biome selection in the Overworld, placement that succeeds only after
a nearby-site search, branchless tree generation, or private add-on coverage.

## Validate original fixtures

From a source checkout, start with `python -B -m unittest discover`. The
[Ubuntu CI workflow](.github/workflows/ci.yml) runs this suite with Python
3.11 before installing Java. To reproduce its Fabric checks, use a Temurin 25
JDK and Gradle 9.8.2. Run the following from the checkout root:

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

The verifier requires exactly three passing server GameTests for Clay Lab,
five for Pixel Kiln, and eight for Enamel Works. It also checks each Minecraft 26.3
production JAR for GameTest leakage. Projects write JARs to `build/libs/` and
reports to `build/test-results/gameTest/results.xml`. For manual client testing,
run `gradle -p output/enamelworks runClient` (substitute either other project
as needed). Passing server tests does not validate visuals. The converter
reports but does not preserve Bedrock creative menu category, group, or
visibility metadata.

Additional development checks (after v0.8.1):

- **Why a fixture was not converted.** After creating the Pixel Kiln fixture
  above, run the static report from the checkout root:
  `python -B -m tools.report_fixture_portability output/fixtures/pixel-kiln.mcaddon`.
  Add `--evidence-notes` for other referenced recipe inputs or outputs and
  declarative-only assessments. These notes are not extra reasons for rejection.
  The report uses one inventory per invocation; it does not convert or run Minecraft.
- **Installed package.** For a trusted local wheel, run
  `python -B -m tools.verify_installed_wheel /path/to/local.whl` to install it
  offline and check its capabilities command in a fresh virtual environment.
  For a conversion check, follow the [wheel parity guide](tools/roadmap_packaging_parity.md).
  It compares the Clay Lab report and generated file bytes from source and wheel;
  neither check starts Minecraft.
- **Offhand behavior.** The [Moon Biscuit server check](tests/roadmap_behavior_assets/README.md)
  verifies that finishing an offhand use applies its effects and cancelling
  does not. The item in the main hand must stay unchanged in both cases.
- **Bedrock evidence still needed.** The [barrel](tests/nbt_barrel_protocol.md)
  and [structure-height](tests/worldgen12_bedrock_protocol.md) protocols prepare
  inputs and explain how to compare observations. Offline checks are not Bedrock
  engine runs and do not enable new barrel encodings or height mappings.

On a restricted cloud runner, check where validation stopped:

- If Loom reports `Operation not permitted` while checking Unix-domain sockets,
  project configuration failed before the GameTests ran. Rerun on a runner
  that permits those sockets; successful Python conversion alone is not a pass.
- If a standalone Minecraft server stops at the [EULA](https://www.minecraft.net/en-us/eula)
  prompt, no test world has loaded. Starting that server is not a substitute
  for the fixture GameTests above.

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

The [red dye probe](tests/red_dye_probe_assets/README.md) supplements the
generated crafting tests with independent recipe-ID GameTests for modern red
dye, legacy result count, black dye, nonmatching input, and absence of the
invalid-metadata recipe. CI also checks that the recipe JAR excludes the
oracle. This probe does not validate a crafting UI or recipe-book unlocks.

The separate recipe metadata gate runs the following in a fresh scratch tree
with the same Java/Gradle versions and a prewarmed disposable Gradle user home:

```sh
set -e
scratch=$(mktemp -d)
python -B -m tests.recipe_metadata_probe build "$scratch/input"
python -B -m bedrock_port convert "$scratch/input" "$scratch/candidate"
python -B -m tests.recipe_metadata_probe prepare "$scratch/candidate" "$scratch/overlay"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/candidate" \
  -I "$scratch/overlay/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false build runGameTest
python -B -m tests.recipe_metadata_probe check "$scratch/candidate"
```

The checker requires 13 named server GameTests and a production JAR with the
exact two unlock advancements and no test content. The independent tests use
fresh players to check one shaped unlock item, either of two alternatives,
and unrelated-item and no-unlock controls. They check native shapeless recipe
matches, result counts and Java recipe display group IDs, including a shared
label across different namespaces and an ungrouped control. They do not
exercise the client recipe-book UI or establish Bedrock parity.

The separate [same-ID placer gate](tests/recipe_metadata_probe_assets/README.md)
uses the same commands with `tests.test_same_id_placer` in place of
`tests.recipe_metadata_probe` for `build`, `prepare`, and `check`. It checks
20 named server GameTests and a production JAR with exactly three unlock
advancements and no test content. The added cases verify registry identity,
survival placement and consumption of one item, recipe unlock on obtaining
the placer, and no unlock from an unrelated item. They do not verify client
icon rendering, recipe-book UI, or Bedrock gameplay parity.

Keep custom Java and resources in `src/main/java` and `src/main/resources`.
The toolkit owns `build.gradle`, `settings.gradle`, and the files it records
under `src/generated/main/` and `src/generated/gametest/` in
`.bedrock-port-generated.json`. Regenerating updates unchanged generated files
and removes stale ones; it refuses to proceed if generated files were edited
or an unowned file conflicts. Before writing, `convert` rejects any resource
it would emit under `src/generated/main/resources` when the same relative
path exists in `src/main/resources`, even if the spelling differs only by
case. This check does not compare manual resources with GameTest outputs or
production resources no longer emitted. Do not edit the ownership manifest
or run concurrent conversions into the same
project. Keep conversion outputs and add-ons outside the checkout (or in an
ignored `output/` directory); generated projects include converted assets.

The toolkit’s own code is MIT-licensed. Do not commit original add-ons,
third-party binaries or assets, credentials, or unauthorized derivatives.
