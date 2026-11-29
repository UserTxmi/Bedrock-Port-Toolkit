# Bedrock Port Toolkit

A work-in-progress toolkit for porting Minecraft Bedrock add-ons to Fabric.

Requires Python 3.11 or newer. From a local checkout, no installation is needed:

```sh
python -m bedrock_port inspect PATH
python -m tests.fixtures DIRECTORY
python -B -m unittest discover
```

`inspect` reads an unpacked add-on or ZIP-based `.mcaddon`/`.mcpack` without
extracting it. Its JSON inventory marks recognized static items, opaque cubes,
and local crafting-table shaped recipes as `planned`; other entries include an
`unsupported` reason. Resource packs are linked by manifest UUID and version.
Unreadable or invalid inputs exit with an error. Fabric project and JAR
generation are not part of `inspect`.

The toolkit’s own code is MIT-licensed. Do not commit original add-ons,
third-party binaries or assets, credentials, or unauthorized derivatives.
