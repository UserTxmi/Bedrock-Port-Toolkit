# Changelog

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
