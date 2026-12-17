# Bedrock barrel capture kit (issue #4)

**Status: offline fixture and capture comparator, not an engine result.** Run from this checkout with
Python 3.11 or 3.12. Neither the kit nor a passing comparator enables a new converter mapping.
The [pinned Microsoft Creator Camp example](https://github.com/microsoft/minecraft-samples/blob/5e04b6f719c316b0611f569af0cab7d6e9a2fb26/creator_camp/behavior_packs/creator_camp/structures/campsite/tents/blue_tent.mcstructure)
has SHA-256 `b47163660b0655dbebab16a6f65048988a867169794251cd4a39d5de3984500d`.
It motivates testing a closed dry barrel with byte `Findable=0` and an empty `Items` list
whose element tag is End; it is not a runtime oracle. The test pack is original, not a copy of that build.

## Prepare

    python -B -m tests.nbt_barrel_probe prepare nbt_barrel_pack > nbt_barrel_inputs.json
    python -B -m unittest tests.test_nbt_barrel_capture tests.test_native_oracle_contracts

Use a **new** directory for each preparation. Preserve the input hashes. The pack includes:

| ID (namespace: `nbt_barrel`) | Findable | Items |
| --- | --- | --- |
| plain_compound | absent | empty Compound list |
| plain_end | absent | empty End list |
| findable_compound | Byte 0 | empty Compound list |
| findable_end | Byte 0 | empty End list |
| filled_control | absent | Compound list: 3 cookies in slot 0, 2 black dye in slot 26 |
| secondary_control | absent | empty Compound list; nonempty water layer at the barrel |

The sixth is deliberately a **converter negative**, not a native parity case:
it must not emit Java NBT at 0° or 90°. This experiment does not support waterlogging,
Ender Chests, other tags or other values of Findable.

## Obtain real Bedrock observations (not performed by the kit)

1. Use an authorized Bedrock installation that can export a `.mcstructure`; do not use a
   Java run as a substitute. Create a disposable Creative world with cheats enabled and activate
   the generated behavior pack. Record the exact edition/build, platform, pack hashes, world settings
   and enabled experiments. Do not use a live or shared world.
2. Test the first five cases at **both** 0° and 90° (ten placements). For each, use a fresh
   dry test area. Prefill all blocks at placement height around the intended location with gold
   blocks (e.g. `/fill 88 70 88 112 70 112 gold_block` in this disposable area). Give the
   operator a clear view from above. Use an identical prefill for each independent trial.
3. For example, `/structure load nbt_barrel:plain_compound 100 70 100 0_degrees none false true`.
   Substitute the case and `90_degrees` for its paired trial; keep mirror, entities, integrity
   and placement conditions fixed. Record the command result and the world coordinates of
   the actual oriented footprint. Use its minimum world X/Y/Z as the capture origin, not an
   assumed rotation pivot. The region is 2×1×3 at 0°, 3×1×2 at 90°.
4. Before opening the barrel, export **this placed region** via a structure block (not the
   original pack file, world database or a 3D model). Include blocks, exclude entities. Record
   which case was loaded and the export hash independently; export normalization may cause two
   distinct inputs to produce identical bytes. Retain the capture and game output even on failure.
5. Check the closed barrel in its expected cell, its facing and the stone witness. Inspect inventory:
   all 27 slots empty in the four empty cases; in the filled control only the two listed stacks.
   Record an image or equivalent native observation of each inventory. Compare opening and closing
   under the same conditions; close it and verify the closed state after unload/reload (record how
   and when). Export the region again. Keep the two epochs separate; e.g. `plain_end_90_before.mcstructure`
   and `plain_end_90_reloaded.mcstructure`. Record Bedrock version, operator or test runner,
   command/rotation, unclipped region origin and timing for each export.
6. Check each export from the repo root, using the **original case** and **placement angle**:

       python -B -m tests.nbt_barrel_probe capture plain_end_90_before.mcstructure plain_end 90

   Save stdout, stderr and exit code. The label `export_comparison_only` records
   that the comparator cannot authenticate a capture or establish gameplay parity. The report includes the fixture/capture hashes, observed
   Findable tag/value (null means absent), list element tag (0=End, 10=Compound), typed states,
   recorded coordinates, slots and both layers. An omitted input cell preserves the gold block;
   explicit air clears it. At 0° the unrotated witnesses are air (0,0,0), stone (0,0,2) and
   barrel (1,0,2) facing west; at 90° they are (2,0,0), (0,0,0) and (0,0,1) facing north.
   The other three cells must still be gold. Coordinates here are relative to the export minimum.
   A difference may expose a placement, rotation, capture or assumption error: investigate rather
   than adjusting expected data to match an unverified capture.

## Decision boundary

Even if all ten trials and both epochs match, this demonstrates only the listed observable
properties on that build. It does **not** establish what Findable means or that every relevant
game mechanic is unchanged. Record any extra position/entity fields and list normalization;
resolve differences separately. Before any support change, obtain either primary documentation
or a reproducible native test exercising the behavior controlled by Findable; compare the
two candidate cases against their corresponding controls. Validate the Java-side placement,
inventory, sentinels and rotations on an independent engine runner. Unexplained differences,
missing native captures or absent evidence for the tag's semantics leave the candidate unsupported.
For the offline gate alone, the original Java-encoded/rejection controls remain in
`tests/test_native_oracle_contracts.py`.

References: Microsoft’s [structure command](https://learn.microsoft.com/en-us/minecraft/creator/commands/commands/structure?view=minecraft-bedrock-stable)
and [structure block export guide](https://learn.microsoft.com/en-us/minecraft/creator/documents/structures/introductiontostructureblocks?view=minecraft-bedrock-stable).
