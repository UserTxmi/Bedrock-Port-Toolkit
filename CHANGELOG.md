# Changelog

## Unreleased

- Partially convert two independently linked static mobs in one ordinary
  Fabric project. The [Java 26.3 pair check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50363616153)
  verified server behavior and separate client renders for Hinge and Trail
  Finch from the same JAR. The fixture emitted two entities instead of
  zero; the six auxiliary definitions were not emitted.
- Preserve supported explicit display names on plain items: multiword ASCII
  labels or keys owned by the item or namespace and resolved in every
  declared locale. Local checks confirmed the original item and recipe
  IDs and generated locale entries; the new name was not tested in-game.
  Script restrictions and the fixed eight-fixture score are unchanged.
- Partially convert six explicit opaque face textures on a supported
  stateless full cube, limited to static solid-color 16×16 PNGs.
  The [Java 26.3 check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50318484692)
  verified five server cases and the baked client sprites, with the up
  sprite used for particles. The single fixture improved from one of
  three to three of three emitted entries; the fixed corpus is unchanged.
- Honor explicit `hold_on_last_frame` for the strict one-second numeric
  entity-age position track in ordinary `convert`. A
  [two-client Java check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50283956712)
  confirmed that Hinge holds the final pose while the loop control restarts.
  This does not add `loop: false` or arbitrary MoLang support.
- Allow one pure same-pack side-effect import to a supported single-effect
  food binding in an isolated behavior pack. The shortened Moon Biscuit
  fixture produces the same 12 files as the two-import form and compiles
  against Minecraft Java 26.3. The [in-game check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50259161725)
  used the two-import form only. Neither script is ported, and multi-pack
  composition still requires two imports on the linked side.
- Allow an explicitly bound entity-age loop on the supported ordinary mob
  profile: one bone and two numeric linear position keyframes over one
  second. The [Java client check](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50268530986)
  verified first-loop poses and rollover alongside a static control.
  No controllers, conditional animation, or locomotion animation are ported.
- Allow the strictly bound Night Vision and Speed pair in ordinary
  `convert` for one item in a single-pack input. [Java 26.3](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50268425855)
  verified both authored orders in separate JARs. Callback export and
  multi-pack composition of pairs remain unsupported, the source script is
  not ported, and the eight-fixture score is unchanged.
- Preserve fixed integer light emission on supported stateless opaque cubes.
  [Eleven Java checks](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50264522132)
  verified block light and its removal, survival placement, loot, and recipes.
  The default is still unlit, and the eight-fixture score is unchanged.
- Allow one direct and one literal import-chain food profile to share a
  generated Fabric project when their bindings are independent. An ineligible
  pair emits neither food. [Six Java checks in one JAR](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50262827146)
  verified each food's own effect alongside Hinge. The four JavaScript
  sources remain unsupported, and the eight-fixture score is unchanged.
- Partially convert Moon Biscuit under its original ID using two literal
  same-pack side-effect imports and one supported consumption binding.
  [Java](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50259161725)
  verified Speed on completion after 31 ticks; the three source scripts remain
  unsupported. The same eight fixtures now report 28 of 38 entries emitted,
  up from 25 at baseline.
- Add two partial paths to ordinary `convert`: one strictly bound food
  consumption effect and one uniquely linked static, summonable entity.
  [Star Cracker](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50247288823)
  and [Hinge](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50251150950)
  keep their original IDs in Java. This is not general script or entity conversion.
- Add exact vanilla seed temptation lists and a narrowly matched dry
  non-merging half block. See the [scope and Java evidence](README.md#what-ordinary-conversion-can-now-do)
  and [native goal limits](README.md#native-behavior-limits); no Bedrock parity
  or water behavior is claimed.
- Convert literal `minecraft:glint: true` on the supported simple-item subset
  using Java's glint override without adding an enchantment. Check the visible
  effect and its controls in the [Pixel Kiln Java client](tests/item_glint_assets/README.md).
  This does not verify Bedrock rendering parity.
- Avoid a separate full CI run on ordinary feature-branch pushes. Keep the
  complete checks on pull requests targeting `main` or `development/roadmap`,
  and on pushes to those branches and on tags. Update the pinned setup actions
  without enabling the Gradle cache or removing Minecraft checks.
- Add optional offline checks for installed wheels and static fixture
  diagnostics, along with a comment-evidence scanner and a CI timing summary.
  The static report now shares one inventory per run; optional `--evidence-notes`
  keeps supporting observations separate from the reported cause. The
  [wheel conversion check](tools/roadmap_packaging_parity.md) compares Clay Lab
  output from source and an installed wheel. These are not new mappings.
- Extend the [Moon Biscuit Java server test](tests/roadmap_behavior_assets/README.md)
  to check offhand completion and cancellation alongside the three original
  main-hand cases. This tests the generated behavior, not Bedrock parity.
- Add offline [barrel capture](tests/nbt_barrel_protocol.md) and
  [structure-height capture](tests/worldgen12_bedrock_protocol.md) kits.
  They do not replace Bedrock engine tests or enable any new mappings.

## 0.8.1

- Convert a supported stateless full block and its explicit same-ID
  `minecraft:block_placer` item from one behavior pack into a block and one
  Java `BlockItem`. Preserve the item icon model and stack limit separately
  from the block visuals, and resolve the item in supported recipe unlocks.
  Other duplicates, cross-pack pairs, and restricted placers are not converted.
- Accept `//` comments in resource-pack render-controller JSON. This is
  parsing support only. Block comments, manifest comments, and comments in
  resource-pack client entity and geometry definitions still reject.
- Preserve bounded dry ender chest position records in normal structure
  conversion. Standalone exports still reject block position data. Ordinary
  chests, unsupported position payloads, tick queues, and populated secondary
  layers still reject. Ender chest player inventories are not transferred.
- Add a separate same-ID placer GameTest and production-JAR gate. Retain the
  existing recipe metadata gates, expanded Position Lab oracle, and Frontier
  Survey issue #12 gate.

### Issue dispositions and remaining manual work

| Issue | Disposition and evidence |
| --- | --- |
| [#20](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/20) | Fix demonstrated for the reported same-ID reproduction; candidate for closure after release verification. On the same authored input, v0.8.0 emitted neither declaration nor the recipe; the candidate emitted both source declarations, the recipe and its advancement. The independent [Java server probe](tests/recipe_metadata_probe_assets/README.md) passed 20 GameTests and the production JAR check. No hand-written block/item pairing, recipe, or advancement is needed for this supported reproduction. Unsupported variants still need manual porting; client rendering, Bedrock parity, and the original port were not verified. |
| [#9](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/9) | Leave open. Authored tests show `//`-commented render controllers now pass parsing, removing that preprocessing step only. The reported RealSit leading `/* … */` comments still fail; the fix does not recover those exports or remove manual controller/model integration or runtime validation. |
| [#4](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/4) | Leave open. [Position Lab](tests/structure_position_probe_assets/README.md) verified ender chest loading, placement, facing and piston immobility in Minecraft Java 26.3 at 0° and 90°. The original templates with these records still hit the secondary-layer gate, so no manual work was shown eliminated on the reporting add-on. Piston behavior differs for ordinary chests; paired chests, tick queues, and unsupported payloads still need manual handling. |
| [#12](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/12) | Leave open; no new mappings. The [Frontier Java probe](tests/frontier_probe_assets/README.md#issue-12-stage-and-dependent-height-rejection-witness) preserved independent `xyz` placement (47 tuff blocks in the candidate and none in the attachment-disabled control, with no diamond markers in either). `first_pass`, `before_surface_pass`, `final_pass`, and the dependent `xyz` heightmap still need manual porting; neither original add-on placement nor Bedrock equivalence was demonstrated. |

These are issue-level observations, not a sealed release comparison. Publication
and issue closure remain gated on matched v0.8.0 comparisons, applicable native
checks, and hosted CI on the exact release candidate.

## 0.8.0

- Add `family-report` for bounded, read-only family dossiers with exact
  repeated-ID selection, source provenance, and proven relationships kept
  separate from unknown or unresolved references.
- Add `export-family --family model` for grouped normalized model geometry
  staged to a fresh destination. The manifest records provenance and manual
  or omitted resources. This is artifact preparation, not Java integration,
  Minecraft validation, or Bedrock parity.
- Extend capabilities, CLI help, and authored workflow coverage. CI checks
  benchmark source and recipe artifacts alongside the existing candidate
  Minecraft/JAR gate. The matched benchmark uses the v0.7.5 recipe unlock
  support (#17); its model assignment is artifact-only. No sealed release
  measurement or speedup is claimed here.

## 0.7.5

- Supported shaped and shapeless crafting recipes translate simple item
  `unlock` lists into Java inventory advancements. Any one listed item is
  sufficient; unsupported or unresolved conditions reject the recipe. Recipes
  without an unlock do not gain an advancement. Nonempty shapeless `group`
  strings are preserved verbatim; Java can group identical labels across
  namespaces. Empty strings remain ungrouped and invalid groups reject the
  recipe. Grouping alone changes no crafting or unlock behavior.
- Normal structure conversion preserves verified plain stacks in closed
  barrels, including slots, counts, and supported legacy item-ID mappings.
  Unsupported inventory payloads reject the template rather than losing
  contents. Tick queues have no Java structure equivalent. Standalone export
  from script-blocked packs still excludes position data.
- Feature rules explain why `first_pass`, `before_surface_pass`, and
  `final_pass` have no verified Java equivalent, and why an `xyz` heightmap
  reading `worldz` before Z scatter cannot use the Java post-scatter query.
  Independent fixed or uniform `xyz` heights remain supported; no new stages
  or general MoLang support are added.
- No JSON comment syntax or paths are newly accepted. Unified inventory and
  planning report unresolved visual references as `unknown` when visible
  candidate JSON failed to parse, without inventing IDs or clearing required
  dependency blockers.
- CI retains the existing gates, including the expanded [Position Lab
  oracle](tests/structure_position_probe_assets/README.md), and adds native
  recipe metadata GameTests and a matched-world [Frontier issue #12
  variant](tests/frontier_probe_assets/README.md#issue-12-stage-and-dependent-height-rejection-witness).
  These gates use authored fixtures, not copies of the reporting add-ons.

### Issue evidence and release gates

| Issue | Disposition |
| --- | --- |
| [#17](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/17) | Supported subset implemented. The recipe oracle checks one-item and alternative-item shaped unlocks and unrelated-item/no-unlock controls on the Java server. Closure awaits candidate validation. |
| [#18](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/18) | Supported subset implemented. The recipe oracle checks the exact loaded group string, shared Java display group IDs across namespaces, an ungrouped control, ingredient matching, and result counts. Bedrock recipe-book UI parity is unverified. Closure awaits candidate validation. |
| [#4](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/4) | Partial. Position Lab checks loaded and placed inventories at 0° and 90°. Tick queues, unsupported block-entity records and palette dependencies can still block templates; no same-input emission gain is established for 100+ Structures 2.0. |
| [#12](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/12) | Partial. The Frontier gate checks preserved independent `xyz` natural placement and absence of markers for four rejected rules. The three reported stages lack verified Java equivalents, and the reported heightmap depends on unverified pre-scatter Z behavior. Original BIOMES + STRUCTURES placement is not established. |
| [#9](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/9) | Open. Leading block comments as reported for RealSit v3.4.13 still fail to parse. The affected Bedrock formats need verified block-comment evidence before the allowlist can expand; improved diagnostics alone do not recover exports. |

Release still requires a sealed candidate SHA, same-input v0.7.4 comparisons
(including original reporting add-ons where available), affected native and CI
checks at that SHA, and production JAR contents, checksums, and tag provenance.
Synthetic eligibility, emission, and runtime checks do not establish coverage
or timing gains for original add-ons, nor Bedrock gameplay parity.

## 0.7.4

- Normal structure conversion supports dry top and bottom polished tuff slabs,
  closed empty barrels, and unnamed enchanting tables with supported position
  records. Standalone export from script-blocked packs still excludes position
  data and custom palettes. Selected worldgen predicates gain whole-block
  aliases for legacy grass and dead bush, plus stateless diamond block.
- Template features support random cardinal facing when explicit or omitted.
  Feature rules accept `xyz` for independent fixed or uniform heights, not
  heightmaps that depend on scattered X/Z. Custom biome registration does not
  enable normal Overworld selection.
- Behavior profiles accept `1.21.40` and `1.21.70` under the existing gates and
  map bounded retaliation, player gaze and idle gaze. Native mobs still
  require supported bindings and components; summonability does not establish
  natural spawning, Bedrock timing, or rendering equivalence.
- Shapeless recipes preserve counts for modern `minecraft:red_dye` and the
  exact legacy result `minecraft:dye` with integer `data: 1`. No general dye
  metadata or recipe-book unlock translation was added.
- Standalone model exports preserve per-face `source_material_instances`
  labels without resolving texture or material bindings. Native generation
  for labeled models is unchanged. `inspect --unified` and `plan-port` report
  bounded stair candidates and collision conflicts without native emission.
- CI retains the existing checks and adds independently authored
  [Position Lab](tests/structure_position_probe_assets/README.md),
  [red dye](tests/red_dye_probe_assets/README.md),
  [Hinge goals](tests/behavior_probe_assets/README.md), and
  [Frontier variants](tests/frontier_probe_assets/README.md) probes for
  Minecraft Java 26.3 / Fabric. These fixtures exercise supported subsets,
  not whole-add-on parity.

### Issue evidence and release gates

| Issues | Disposition |
| --- | --- |
| [#4](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/4), [#10](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/10) | Partial. The authored position, slab and single-block predicate tests passed; unsupported position data, palette/dependency blockers and original-pack conversion remain unresolved. |
| [#9](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/9) | Open. Existing path-scoped `//` support is unchanged; `/* … */` is still rejected and needs Bedrock evidence. |
| [#11](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/11), [#12](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/12) | Partial. Authored matched Java worlds check template orientation and bounded underground placement; they do not establish original-pack placement or branchless-tree runtime behavior. |
| [#13](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/13), [#14](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/14) | Partial. The authored mob passed the server goal tests and the newer formats are accepted within the subset; unsupported goal variants and reporting-pack native blockers remain. |
| [#15](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/15) | The reported shapeless result case has a passing independent Java recipe oracle; ready for closure review after candidate validation. |
| [#16](https://github.com/UserTxmi/Bedrock-Port-Toolkit/issues/16) | The authored stair candidate and half-height collision conflict are reported without emission. Ready for closure review of the reporting-only request after candidate validation; native shape conversion remains deferred. |

No sealed release candidate has been validated. Same-input coverage and timing
against v0.7.3, replay of affected checks at the final SHA, and production JAR
contents, checksum, and tag provenance at that SHA remain release gates.

## 0.7.3

- Add `capabilities` and `inspect --unified` for command discovery and
  source inventory. Keep the existing inspection and conversion modes.
- Add `plan-port` for deterministic, evidence-backed implementation waves,
  cycle and blocker diagnostics, and family batches. Bounded impact scores
  are lower bounds when inexact; ordering is not an effort estimate.
- Add read-only `compare-project` and `plan-port --project HOST` for
  static Fabric registration, resource, and conflict hints. Matches need
  manual review and runtime validation; callback staging still requires
  manual wiring and does not translate arbitrary scripts.
- Four source-only workflow tests cover discovery and inventory, dependency
  ordering and cycles, host-aware recommendations, and legacy inspection,
  export, and staging protections on independently authored fixtures. They
  do not establish gameplay fidelity or same-input gains on private add-ons.

## 0.7.2

- Extend startup registration analysis to a bounded chain of unconditional,
  once-called same-module helpers. Report helper call and definition spans
  and leave unsupported registration paths unresolved. Add a static state
  inventory for tracing candidate reads, writes, removals, and derivations;
  it does not prove execution or port state behavior.
- Add `plan-integration` and `stage-integration` for existing Fabric projects.
  Review collision and wiring leads, stage only owned Java into a fresh
  directory outside the host and add the server completion hook by hand.
  These commands do not change the host or unlock items or entities.
- Add offline Minecraft Java 26.3 GameTest replay for the independently
  authored [Fabric host and helper fixture](tests/integration_probe_assets/README.md).
  Both lanes exercise the existing consumption-effect subset, not a new
  native API equivalence, a complete original mechanic, or evidence of
  private same-input coverage gains.

## 0.7.1

- Extend the static scanner to inspect nested template expressions and report
  more API member and event evidence. The ES module linker reports exact
  in-pack bindings, aliases, re-exports, and transitive evaluation evidence
  separately; a resolved file or symbol is not proof of a closed graph.
- Extend `generate-mechanic` to a supported local named startup function,
  simple registry and component-ID aliases, and transitive same-pack
  side-effect imports. Conditional, duplicate, ambiguous, and unresolved
  registration paths do not establish eligibility. The native behavior is
  still one supported food-completion status effect; no general native
  `getComponent`, `getBlock`, or `spawnItem` mapping is added.
- Add `export-callback` for a locally proven `onConsume` branch, with
  `--source PACK_RELATIVE_PATH:LINE` when uniqueness cannot be proven. It
  writes Java source and provenance, not a Fabric mod, original dispatch, a
  translated mechanic, or a gameplay unlock. Full, partial, and incompatible
  content remain distinct; artifact and runtime counts are separate.
- Add a hosted Minecraft Java 26.3 GameTest gate for the original
  [Moon Biscuit fixture](tests/callback_probe_assets/README.md) alongside
  Star Cracker. It exercises the linked original-ID generated item; the
  optional source adapter probe is a separate test-only control. Neither
  fixture establishes private same-input coverage or general Bedrock parity.

## 0.7.0

- Add `analyze-scripts` for static JSON inventory, dependency diagnostics, and
  exact item/component selectors. A strict match in one module does not prove
  that the whole dependency graph is closed or that other content is independent.
- Add `generate-mechanic` for a validated food-completion status effect on
  Minecraft Java 26.3 with Fabric. Opt-in `--partial` isolates a supported branch
  on a synthetic item and reports unresolved behavior; it does not port that
  behavior or remove existing conversion gates.
- Add an offline CI gate using the warmed Gradle home and the original
  [Star Cracker fixture](tests/mechanic_probe_assets/README.md). It requires three
  passing native GameTests: completion, cancellation, and ordinary food. This
  is not a same-input comparison with v0.6.1 on private add-ons or proof of
  runtime behavior for those add-ons.
- Tag production, persistent state, and broader block, entity, and item
  mechanics remain future 0.7.x work. Issues #4 and #9 remain pending.

## 0.6.1

- `generate-mob` now resolves default geometry and PNG bindings from the linked
  resource pack. Missing or unsupported required dependencies block generation.
  One supported unconditional `scripts.animate` alias plays by entity age;
  declaring clips without a trigger leaves the mob static. Explicit `--clip`
  still selects a bound loop driven by native walk progress.
- Add CI checks on the [original Hinge auto-link fixture](tests/auto_mob_assets/README.md):
  five existing native server GameTests on the auto-generated mob, and matched
  animated and static client pose samples at rest before and after loop wrap.
  These checks do not establish Bedrock parity, same-input private add-on
  coverage against v0.6.0, or a verified functional mob from a private add-on.
- **Standalone analysis only:** analyze the post-spawn state of a bounded,
  unconditional `minecraft:entity_spawned` component-group addition. This does
  not add event or component-group execution to generated mobs. Issues #4 and
  #9 remain pending; scripts and complex mechanics are deferred to v0.7.0.

## 0.6.0

- Add opt-in `export-behaviors` for partial, reusable base physics and goal
  JSON. It reports blockers and does not create a runnable mod.
- Add opt-in `generate-mob` for a functional, summonable Minecraft Java 26.3
  Fabric mob. Beyond v0.5.2's render-only preview, it maps bounded attributes,
  collision dimensions, ground navigation, strolling, exact cow or player
  targeting, tracked melee, and following held wheat (not right-click
  interaction). A compatible locomotion loop requires explicit `--clip`.
- Add server and client CI gates for the [original Hinge behavior fixture](tests/behavior_probe_assets/README.md).
  The server checks live attributes, ground travel, targeting, melee, and
  held wheat against an empty-hand control. The client checks idle and moving
  poses on the native draw path. These checks do not prove Bedrock parity or
  quantify coverage on private add-ons against v0.5.2.
- Natural spawning, aquatic or aerial movement, ranged attacks, direct player
  interactions, component groups, and events are not translated. Issues #4
  and #9 remain pending; scripts and complex mechanics are deferred to v0.7.0.

## 0.5.2

- Add `inspect --summary` for a human-readable compatibility report. JSON
  remains the default. (#3)
- Report supported creative-menu metadata without rejecting otherwise
  supported definitions that declare a group or command visibility. Those
  menu semantics still require manual work. (#5)
- Accept the exact `1.12` format version for otherwise supported shaped and
  shapeless crafting recipes. Other recipe formats are unchanged. (#6)
- Accept empty `.mcstructure` entity lists with `TAG_Byte` as the element type.
  Structures containing entities are still not converted. (#7)

## 0.5.1

- Extend the supported geometry subset to `1.21.0` and `1.26.0` and add
  single-axis planes and explicit per-face UV rectangles with signed spans.
- Accept `1.10.0` clips and bounded sine and cosine transform expressions
  driven by animation time or entity lifetime in the animation exporter and
  native preview. Standalone exports store the waves as tagged JSON and can
  sample numeric poses. Advanced interpolation, animation controllers and
  transitions, blending and simultaneous clips, and model or texture variants
  remain unsupported.
- Add the [original Prism client probe](README.md#validate-the-prism-client-fixture)
  after Hinge in CI. It checks a signed-UV face and two-clock playback on the
  native draw path. Private add-on coverage deltas against v0.5.0 and private
  client parity are not verified. Issue #3 remains pending.

## 0.5.0

- Add `export-models` and `export-animations` for supported box-UV cuboids and
  numeric clips, including sampled local poses. These are standalone JSON
  exports, not automatic entity conversion. Controllers and MoLang are reported
  as unsupported.
- Add `generate-entity` for one render-only native Fabric preview with an
  explicit PNG and optional numeric clip. It does not port Bedrock behavior.
- Add the [original Hinge client probe](README.md#validate-the-hinge-client-fixture)
  to CI. It checks registration, sampled animation poses, and directional texture
  markers in Minecraft Java; it does not establish Bedrock parity or private
  add-on coverage.

## 0.4.2

- Emit bounded registry-only custom biomes and exact feature-rule attachments.
  This does not populate the default Overworld with custom biomes.
- Add bounded `structure_template_feature` decoration and a partial mapping for
  branchless `fancy_trunk` trees. Reserved `minecraft:` worldgen override IDs
  still need manual work.
- Add `export-structures` for [standalone Java NBT export](README.md#export-standalone-structure-templates)
  from eligible script-blocked packs, not whole-add-on conversion. The behavior
  pack may link to one pure resource-pack companion in the same input by exact
  UUID and version, with an optional exact backlink. Resource files are not exported.
- Add the original [Frontier Survey fixture](tests/frontier_probe_assets/README.md)
  to CI for fresh Java candidate/control checks: exact attachments in test-only
  biome sources, and conditional template placement in the normal Overworld.
  These checks do not establish Bedrock parity or private add-on coverage.

## 0.4.1

- Emit bounded straight-trunk pine/fancy trees and weighted, scatter, and
  aggregate feature graphs as partial conversions. Required blocks and child
  features must resolve; missing, unsupported, and cyclic dependencies block
  emission. Java foliage, placement, and aggregate order can differ.
- Report declarative `individual_eligibility` separately from whole-pack script
  blockers without changing conversion of the original input.
- Add the original Grove Circuit fresh-Overworld candidate/control check to CI.
  The check covers tree layout, fixed offsets, both weighted branch markers,
  and absence of the third-child fallthrough marker. The second child makes
  zero placement attempts, so the markers cannot distinguish `first_failure`
  from stopping immediately after the successful first child. The check does
  not measure branch frequencies or Bedrock parity.
  See the [worldgen README](README.md#convert-and-validate-world-generation).

## 0.4.0

- Emit Java 26.3 worldgen for a bounded subset of Bedrock ore and single-block
  features and their placement rules. Custom biomes, trees, complex feature
  graphs, and natural structure placement still require manual work.
- Add a CI check for natural ore generation with an original Bedrock fixture
  and matched control in fresh normal Java Overworld chunks. Keep the existing
  fixture and structure checks. See the [README](README.md#convert-and-validate-world-generation)
  to reproduce the sample; it does not establish seed parity, exact distribution,
  or natural generation for other families.

## 0.3.2

- Read Bedrock manifest format 3 alongside format 2, including mixed-format
  behavior/resource packs in `.mcaddon` files. Match pack dependencies by UUID
  and version, preserving SemVer prerelease and build metadata.
- Report malformed version fields and keep unsupported script modules and API
  dependencies visible in the inventory. No scripts or pack settings are converted.

## 0.3.1

- Raised the shared input limit for `inspect` and `convert` to 65,536 entries,
  including directories and nested `.mcpack` members. The 16 MiB per-member
  and 128 MiB total size limits are unchanged.
- Regression tests cover `inspect` on a synthetic large add-on in unpacked,
  flat, and nested layouts, plus acceptance at and rejection above the entry
  limit. No proprietary add-on was tested.

## 0.3.0

- Batch-convert supported Bedrock `.mcstructure` files to native Java templates,
  with quarter-turn rotation and compatibility reasons for files not emitted.
- CI checks Structure Lab at 0° and 90° with an independent Java oracle and
  verifies that test resources stay out of production JARs. The checks cover
  fixture placement and selected states, not general fidelity or worldgen.
- Compare automatic coverage and conversion time against v0.2.0 on the same
  input with the [README command](README.md#compare-conversion-coverage-and-time).

## 0.2.0

- Added conversion for recognized oriented pillars, supported equipment
  properties, local shapeless and furnace recipes, and simple block loot.
- Added `automatic`, `manual`, and `unsupported` compatibility reporting.
  Stair, slab, and wall traits alone still require manual conversion, as does
  nonzero armor protection. Worn armor visuals are not converted, and complex
  loot (such as conditions and nested tables) is unsupported.
- Extended CI to build Enamel Works, check its eight named server GameTests,
  and verify its production JAR contains no GameTest content. Retained the
  two baseline fixture checks. See the [README](README.md) for local commands.

## 0.1.0

- Added a Python CLI to inspect Bedrock add-ons, report unsupported content,
  and generate Fabric projects for simple items, opaque cube blocks, and
  shaped recipes. Bedrock creative menu metadata is not preserved.
- Added deterministic regeneration that protects manual files and refuses
  conflicts with edited generated files.
- Verified two generated JARs and six server GameTests locally using two
  original fixtures.
