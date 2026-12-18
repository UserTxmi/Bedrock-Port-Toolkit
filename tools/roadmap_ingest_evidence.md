# Issue #9: comment evidence versus conversion eligibility

The following is a byte-level observation, not a Bedrock runtime result. These four
selected files in [Mojang/bedrock-samples at v1.26.70.3](https://github.com/Mojang/bedrock-samples/tree/8f675ac1018d3c170a8cc1027421275c7867ad2b)
are outside the three resource-pack families scanned by `audit_definition_comments.py`.
The column and line refer to the *first* opener outside a quoted string after UTF-8 BOM handling.
No Mojang files are redistributed here.

| Path in pinned tree | First comment | SHA-256 of original bytes |
| --- | --- | --- |
| `behavior_pack/trading/librarian_trades.json` | line, 110:9 | `66376c42f7783a225ddd80ac82c0ce652008f808e986b8daa8f4d68e09698ad3` |
| `behavior_pack/trading/economy_trades/librarian_trades.json` | line, 257:15 | `fbb59a89eb28c40164a71df5e64612425ce70f1ad0ce6f68f3e2efae75d0b55a` |
| `resource_pack/particles/guardian_water_move.json` | line, 61:9 | `21765d0e08cc423c7540e6c528b7a3f6b500d2652bedf0f997ce5e92951779a4` |
| `resource_pack/biomes_client.json` | block, 1:1 | `fde293c65c0216dc717eef294836f7916212c12bf30fe9192dbb8743b2efa6c3` |

**Reproduce.** In a separate checkout of the pinned sample, verify each original with
`sha256sum`. Put each member at the same path below the corresponding behavior or
resource manifest of the original Clay Lab fixture. Run `python -B -m bedrock_port
convert <addon> <fresh-output>`. Repeat with copies, not the originals: for the two
trades and the particle use `bedrock_port.json_comments.mask_line_comments` on the
UTF-8 text; for the biome remove **only its one leading, closed block comment**.
Do not use a regex over arbitrary source or strip markers inside strings.

On toolkit commit `47a7c1785ea29f2fe6beae73ba1702b30c8bd0c1`, all four originals
reported invalid JSON. The four controls were strict JSON, but still reported
`expected exactly one minecraft definition type`. In an isolated Clay Lab-style
fixture with a matching BP/RP pair, the three existing entries emitted the same
20 output files byte for byte in both cases. The committed regression uses only
independently authored inputs and the real CLI:

    python -B -m unittest tests.test_roadmap_ingest_boundaries

These examples cannot establish support for trades, particles or client biomes;
nor do they justify accepting block comments in animations, controllers, manifests
or arbitrary files. Removing a lexical rejection is not evidence of conversion.

**Independent scoped check.** At [microsoft/minecraft-samples commit 5e04b6f](https://github.com/microsoft/minecraft-samples/tree/5e04b6f719c316b0611f569af0cab7d6e9a2fb26),
the complete recursive Git tree contained 281 eligible paths (248 distinct blobs):
files ending in `.json`, size at most 256,000 bytes, with at least one parent segment
exactly `animations`, `animation_controllers`, `entity`, `models`, `blocks`,
`recipes`, or `render_controllers`. Each downloaded blob matched its Git blob ID
and declared size. Applying `tools.audit_definition_comments.scan` to UTF-8 text
with a leading BOM removed found no comment openers outside strings and no lexical
diagnostics. This negative result is limited to that revision and path/size filter;
it is not evidence that the engine forbids those comments.
