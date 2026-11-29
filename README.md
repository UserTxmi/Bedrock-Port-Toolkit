# Bedrock Port Toolkit

A work-in-progress toolkit for porting Minecraft Bedrock add-ons to Fabric.

Requires Python 3.11 or newer. From a local checkout, no installation is needed:

```sh
python -m bedrock_port inspect INPUT
python -m bedrock_port convert INPUT OUTPUT
python -m tests.fixtures DIRECTORY
python -B -m unittest discover
```

`inspect` reads an unpacked add-on or ZIP-based `.mcaddon`/`.mcpack` without
extracting it. Its JSON inventory marks recognized static items, opaque cubes,
and local crafting-table shaped recipes as `planned`; other entries include an
`unsupported` reason. Resource packs are linked by manifest UUID and version.
Unreadable or invalid inputs exit with an error. `convert` writes a Fabric
project to a separate directory and reports the inventory, emitted IDs, and
counts of planned, emitted, and unsupported entries. It does not run Gradle.

With Java 25 and Gradle 9.8.2 installed, enter `OUTPUT` and run `gradle build`
for the mod JAR in `build/libs/`, or `gradle runClient` for local testing on
Minecraft 26.3.

Keep custom Java and resources in `src/main/java` and `src/main/resources`.
The toolkit owns `build.gradle`, `settings.gradle`, and the files it records
under `src/generated/main/` in `.bedrock-port-generated.json`. Regenerating
updates unchanged generated files and removes stale ones; it refuses to
proceed if generated files were edited or an unowned file conflicts. Do not
edit the ownership manifest or run concurrent conversions into the same
project. Keep conversion outputs and add-ons outside the checkout (or in an
ignored `output/` directory); generated projects include converted assets.

The toolkit’s own code is MIT-licensed. Do not commit original add-ons,
third-party binaries or assets, credentials, or unauthorized derivatives.
