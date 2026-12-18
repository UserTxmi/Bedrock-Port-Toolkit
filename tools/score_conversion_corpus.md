# Ordinary conversion: authored corpus scoreboard

From a trusted checkout, run `python -B -m tools.score_conversion_corpus`.
The stdlib-only tool runs **ordinary** `bedrock_port convert` into eight empty
temporary directories. It never opens Minecraft, builds a JAR or runs add-on
scripts. It is a repository developer tool, not an installed-wheel feature.

The inputs are original test packs in this repository: Clay Lab, Pixel Kiln
(a nested .mcaddon), Grove Circuit, Dune Survey, Hinge, Moon Biscuit, Star
Cracker and the family benchmark model plate. Generated fixtures use their
existing builders. They are not a representative sample of third-party packs.
The report identifies input bytes and converter Python sources with SHA-256.
Keep the checkout revision and JSON when comparing changes. Compare identical
corpus hashes, target definitions, and schema; directory fingerprints hash
ordered (relative filename, file SHA-256) pairs. Revision changes to this tool
or its fixtures also require reviewing the comparison.

There are two **different denominators**:
- The inventory totals count pack-qualified source rows detected by the normal
  converter. Absent definitions are not in that denominator. Emission is the
  converter's report, reconciled with the plan using the existing version
  comparator. Manual does not imply no output; partial world features emit.
- The 14 named targets are fixed independently of the converter report.
  Missing detection is recorded. Eight have a hand-selected generated JSON
  path and expected field value. Six are discovery-only, since an item model
  or Java scaffold is not an oracle for a callback or mob. A field witness
  counts only if the named source was reported emitted **and** its expected
  field matched on disk. It is not proof of complete output, successful
  compilation, Java gameplay, or Bedrock parity. Uninstrumented does not mean
  unsupported. A failed conversion or malformed report aborts the run instead
  of publishing a misleading partial total.

Do not divide file counts, witnesses or CI success by entry counts to estimate
whole-add-on conversion. A reliable next gate for an individual player-facing
behavior is a content-specific assertion in a compiled and running Java
26.3/Fabric project. Record the exact SHA, command/path, case and test run.
Bedrock parity requires separate evidence.

## Baseline of the normal path

At [46f773f1](https://github.com/UserTxmi/Bedrock-Port-Toolkit/commit/46f773f1fe5b7a30e6a4892ec81d4967dda81a06)
the tool found 38 inventory entries, 25 reported emitted (13 automatic and 12
manual/partial), 14 named targets detected, and six matching generated fields
of eight instrumented. All four Grove entries categorized automatic and the
nine categorized manual emitted; that does not mean full world-generation
parity. Pixel Kiln emitted five of seven entries; the tagged block and the
recipe depending on it were not emitted.

Default conversion reported zero emitted for Hinge (four detected), Moon
Biscuit (four) and Star Cracker (two). This is a **default workflow gap**, not
proof the toolkit cannot handle those behaviors. In the independently
[verified baseline Java job](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50226892486/job/154907445233),
the Hinge server checks used `generate-mob`, and the two food checks used
`generate-mechanic`. That historical result is not counted by the scoreboard
as runtime evidence for any new checkout or for the normal convert outputs.

High-value next experiment: try a deterministic, unambiguous handoff on one
known fixture; confirm the same Java behavior through the regular user path,
and use a near-miss input to verify that ambiguous evidence still requires
manual work. Do not automatically integrate a project exporter that expects
its own Fabric host into a shared output tree.
