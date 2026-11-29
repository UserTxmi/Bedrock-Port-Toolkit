# Grove Circuit: native tree and composition probe

Run from the checkout root in a POSIX shell (e.g. Git Bash on Windows), with Java 25 in `JAVA_HOME` and Gradle 9.8.2 on `PATH` (`gradle.bat` on Windows). Stop on any failure:

```sh
set -e
scratch=$(mktemp -d)
python -B -m unittest tests.test_graph_probe tests.test_worldgen_probe
python -B -m bedrock_port convert tests/graph_probe_assets/fixture "$scratch/candidate" > "$scratch/conversion.json"
python -B -m tests.graph_probe source "$scratch/candidate"
python -B -m tools.warm_worldgen_probe "$scratch/candidate" "$scratch/warm.log" --cache "$scratch/gradle"
python -B -m tests.graph_probe run "$scratch/candidate" "$scratch/evidence" --cache "$scratch/gradle"
python -B -m tests.graph_probe check "$scratch/evidence"
```

Pass `--gradle /path/to/gradle` (or `gradle.bat`) to warm and run if it is not on `PATH`. The existing warm command resolves the same dependencies online without running Minecraft; skip it when supplying a disposable, already warmed Gradle home. For an offline host, copy only the `caches/` subtree of a compatible warmed home while Gradle is stopped, excluding `*.lock`; don't copy credentials, init scripts or daemon state. The probe launches both runs offline with the existing 180-second bound per invocation. See the [ore probe README](../worldgen_probe_assets/README.md) for the shared bootstrap and cache contract. The Python tests are independent of Java/Gradle; the native sequence can be run as an independent CI job.

## Evidence and source contract

- **Conversion:** retain `conversion.json`. Use the original pack here and the trusted, fresh, unchanged output of the real converter. `source` requires all 12 configured features and the placed rule under `data/grove_circuit/worldgen/`, exactly one generated Fabric biome attachment, one aggregate runtime registration with the runtime source present, and the expected native composition, fallthrough predicate and rule payloads. The control is a byte-identical copy of the input Gradle scripts and source tree except for removal of that one biome attachment statement. No worldgen JSON, runtime code, or vanilla setting is repaired or replaced.
- **Native build and load:** retain `evidence/{candidate,control}.log`. Both production JARs must contain the configured/placed files byte-for-byte and the aggregate class, but no probe classes. The separate test source set reuses the offline dedicated Fabric server to load the unmodified normal Overworld preset in a fresh world and shut down cleanly. No blocks or features are placed directly by the bootstrap or sampler.
- **Natural generation:** retain `evidence/{candidate,control}.json`. At seed `62231`, load the four exact chunks `x=-16..-15, z=32..33` to `FULL`, then record all marker coordinates over `Y=-64..319`. For every chunk, match SHA-256 digests of the generator's unpopulated columns. Final vanilla decoration need not match: adding a feature can change decoration RNG indices. Every marker must be absent from the control; any ambient occurrence (e.g. in a structure) invalidates the sample.

The attached overlay attempts an eight-block vertical bone-block trunk with a pine canopy, an anchor (carved pumpkin) scattered at `origin + (0,13,0)`, and a custom `first_failure` aggregate at the same origin. The canopy provider uses a distinctive chiseled tuff bricks marker; these are not functional leaves. The early-out aggregate first attempts a weighted choice (2:3, crying obsidian versus emerald block) at `origin + (0,14,0)`. Its second child is a zero-attempt scatter. Its third child would replace either choice with chiseled tuff at that exact offset if reached, so surviving choice markers and no fallthrough witness stopping after failure rather than a missing child or failed replacement predicate.

The check requires both choice types, every choice exactly one block above its anchor, and at least one complete eight-block trunk with crown markers on opposite horizontal sides near its top and that same anchor/choice pair above it. All five positive markers must occur. This witnesses the supported tree layout and this fixture's aggregate, weighted branching, fixed scatter offsets and `first_failure` path. It does not measure the 2:3 probability, random scatter modes, other early-out modes, Bedrock parity, leaf decay or survival, or arbitrary addon eligibility.
