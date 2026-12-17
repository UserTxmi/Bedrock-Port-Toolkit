# Issue #12: taking a native coordinate-order measurement

**Not run in Bedrock.** These original fixtures isolate the variable read that the
existing [Frontier Survey](frontier_probe_assets/README.md#issue-12-stage-and-dependent-height-rejection-witness)
cannot measure. Frontier's matched Java worlds establish that accepted rules place
and rejected rules do not leak markers; they do not reproduce Bedrock world generation.
Run `python -B -m unittest tests.test_worldgen12_bedrock_inputs` from the repository root
for fixture integrity, not for engine results.

## Why this case decides more

The reported dependent form reads `query.heightmap((v.worldx ?? 0), (v.worldz ?? 0))`
during Y evaluation in `xyz`. Final Z is not a reliable proxy for the value exposed
at that moment. The direct marker reads the coordinate itself instead of inferring it
from possibly identical column heights. A second pair measures the actual height query.

Use a normal Overworld and test a nonzero chunk Z origin `B`. Fix X and Z offsets
at +7 and +5, respectively. For a base `(16, 32)`, the final column should be
`(23, 37)`. At Y time, compare Z missing (so the reported expression uses 0),
Z already initialized to 0, Z equal to the chunk origin (32), and Z equal to the
later scattered coordinate (37). Also leave a distinct marker for unexpected values.

| Marker Y with raw probe | Observation in the chosen target column |
| --- | --- |
| 192 | `worldz` cannot be resolved; the direct encoding's fallback was used |
| 208 | `worldz` is initialized and equals 0 |
| 224 | `worldz` equals the base chunk Z |
| 229 | `worldz` equals the final scattered Z |
| 240 | `worldz` holds some other value; no listed hypothesis wins |
| 244 | `worldx` is not the expected final X; do not classify Z |

For 192 and 208, the reported height query is expected to use the same probe column
Z=0, although the direct observations differ. All markers should be lime concrete.
The direct read is a standalone alternate expression; the height comparison below
is required before drawing conclusions about the query.

## Run paired worlds

1. Select an authorized Bedrock build with its exact version and platform noted.
   Make **new** disposable worlds with the same seed, generator settings, experiments,
   other packs disabled, and identical initial generation/loading sequence. Never
   switch cases in an already-populated world. Use one case pack per world, with
   pack applied before target chunks generate. The pack emits a fixed marker per
   eligible chunk, so record only the authored chunk and target column. A no-pack
   world made under the same conditions is the absence control.
2. Choose target origin X/Z divisible by 16 and nonzero Z, near enough to origin
   that the control column Z=0 is in range. For example, start with `(16,32)` and
   replicate at `(16,-32)` in fresh worlds. These are candidate coordinates, not
   verified seed sites. If the query cannot access a column during generation,
   preserve the error; loading it after the fact cannot fix a failed trial.
   Build the packs before Minecraft runs (paths must be new):

       for case in fixed raw_xyz raw_xzy height_xyz height_xzy height_zero height_base height_final; do
         python -B -m tests.worldgen12_bedrock_probe "$case" "pack_$case" \
           --base-x 16 --base-z 32 > "input_$case.json" || break
       done

   The same normalized identifier is used in each pack, so load only one at a time.
   Keep the JSON manifests/hashes, use the generated pack without edits, and retain
   the game content log. `input_only_no_engine_run` is a provenance label.
3. Generate the sample and record natural marker XYZ in each world; do not place
   or replace blocks to coax the result. `fixed` must place exactly one at
   `(base_x+7,250,base_z+5)` and the no-pack control must have no lime concrete in
   the chosen column. `raw_xzy` must give 229 in the same column, calibrating the
   offset/coordinate convention and expression. Reject the trial if those controls
   fail, if the target biomes/rule eligibility differ, or if the marker is missing,
   duplicated, displaced, obstructed or outside world limits. A missing marker is
   inconclusive, not a fallback observation.
4. Capture `raw_xyz`, then separately the five height cases. `height_xyz` and
   `height_xzy` use the same world-coordinate query plus a common +96, to place
   the witness above terrain. The three literal controls query X=`base_x+7`,
   Z=0, `base_z`, and `base_z+5`, respectively, with that same +96. No literal
   control manually reads the post-generation surface; all use the same native
   query at the same `surface_pass`. Choose two or more successful sites/seeds
   where the literal predicted Ys are **distinct**, within bounds and clear.
   Require `height_xzy == height_final`; then require `height_xyz` to match the
   literal predicted by `raw_xyz` on each replicate. A tie, unknown value or
   inconsistent control is unresolved; record it rather than extrapolating.
5. Preserve the original logs, fixture SHA-256s and photos/export or console
   confirmations of XYZ plus the generator settings, seed, chunk origin,
   loading sequence, observation time, and failures. Rerun both orders on
   a second site or seed; include a Bedrock build change as a separate cohort.
   This proves only the chosen experiment, not the distribution or engine parity
   of the reported add-on. A follow-on can try that add-on's exact expressions,
   selected license-compatible input, actual scattered distribution and adjacent
   pass boundaries. Keep the manual diagnostic until separately validated.

## Pass-order evidence is separate

The coordinate witness holds `surface_pass` fixed and does not test any new
placement stage mapping. To test a named stage, use adjacent *different* passes
as controls and hold the rule distribution fixed. A first feature writes an
otherwise absent witness at a dedicated cell; a later feature only replaces that
witness. Run forward and inverted pairings in fresh same-seed worlds, and each
feature alone (writer appears; replacement-only never does). Use isolated cells
per pair. Suggested brackets: `first_pass` → `before_underground_pass`;
`after_underground_pass` → `before_surface_pass` → `surface_pass`;
`after_sky_pass` → `final_pass`. Also test whether native terrain/surface work
overwrites or prevents each witness, rather than relying on marker presence at
the end. Only then consider an independent Java counterpart with equivalents
of the bracketing steps. Do not infer same-pass ordering or equivalence from
activation/parse success or a marker in a generated chunk.

References: Microsoft [feature rules and pass order](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/featuresreference/examples/featuresintroduction?view=minecraft-bedrock-stable),
[rule schema](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/featuresreference/examples/features/feature_rule_definition?view=minecraft-bedrock-stable),
[`query.heightmap`](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/molangreference/examples/molangconcepts/queryfunctions/query_heightmap?view=minecraft-bedrock-stable)
and [MoLang syntax](https://learn.microsoft.com/en-us/minecraft/creator/documents/molang/syntax-guide?view=minecraft-bedrock-stable).
