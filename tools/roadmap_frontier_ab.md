# Frontier daemon screening (optional; not part of CI)

This compares **Java Edition** Frontier worldgen probe times on one Linux VM at a
time. It does not run Minecraft Bedrock or exercise a new conversion feature. It
neither dispatches CI nor changes the current workflow.

## Before running

- Use an authorized disposable cloud runner that can already run the existing
  Java/Fabric tests. No installation, network access or terms acceptance is
  performed by this tool. The Node 24 workflow migration should be validated
  independently first. Use AMD64 Ubuntu on a standard runner and record the exact
  image build, CPU model, JDK, Python, Gradle and revision. No paid runners.
- Provide a separate, static export of the **already prewarmed** Gradle
  `caches/modules-2` and `caches/fabric-loom` directories from that same checkout and
  platform in a directory with `caches/` at its root. Take the export while no
  process is using the source home. Exclude lock files when exporting; do not
  remove locks from an active home. Do not pass your personal Gradle home.
  Other cache folders, Gradle configuration, projects, build outputs, old reports,
  daemon registries and worlds are not imported. If this seed cannot run offline,
  the pair is inconclusive. Do not silently let one arm download dependencies.
- `gradle --version` must report 9.8.2. Use the same Java 25 and target Minecraft
  selection as the unmodified CI. Do not compare against timings on an
  independently patched checkout or with a different seed. Use an unmodified
  Gradle distribution with no distribution-level init scripts. Remove custom JVM
  options and `ORG_GRADLE_PROJECT_*` overrides. The harness drops `GRADLE_RO_DEP_CACHE`,
  inherited `GRADLE_HOME`, and `CLASSPATH` from both arms.

Preview only: `python -B -m tools.roadmap_frontier_ab ../frontier-pair --order BA`

From the repository root, only after prerequisites are satisfied:

    python -B -m tools.roadmap_frontier_ab ../frontier-pair --order BA \
      --seed-home /path/to/trusted-static-export --execute

The harness snapshots and hashes the allowed seed once, copies and verifies it in
two disposable homes, then runs the existing build/convert/source/run/check
sequence for both `random` and `omitted`. Each treatment has its own generated
project, candidate and control worlds, reports, daemon registry and locks. The
wrapper accepts only the existing Frontier arguments and changes only the daemon
flag in arm B. All four commands in each arm must have identical fingerprints
after project directory/daemon-mode normalization. The appended Gradle 9.8.2
log slice must attribute each invocation to one unique executed build and its
PID, UID and private registry. A requires four independent, stopped daemons; B
requires the same live daemon throughout and verifies it exited after cleanup.
The unchanged source, JAR and runtime gates must pass, and all four JSON reports
must agree across arms. A probe and a cleanup error are retained separately.
A missing log marker or process state is inconclusive. Inspect phase and native
logs under the output directory rather than interpreting a gate failure as speed.
Keep or delete disposable outputs per repository policy, and never upload cache
contents, worlds or unrelated logs.

## Decision

Use up to three same-VM pairs, with order AB, BA, AB on fresh runners. The JSON
includes snapshot/copy overhead, phase time, launcher wall time and B teardown
(the last is already included in arm wall time). Separate the common seeding cost
and any future CI queue time; never infer engine-only speed from launcher timing.
Use `candidate.log` and `control.log` to distinguish Gradle/startup overhead from
world generation. Do not treat either evidence bytes or durations as interchangeable
across image builds, even when the label is identical.

Only advance to matched full-workflow runs if all three clean pairs improve the
treated step at least 15% and 10 s including teardown and differential preparation,
with all gates still passing. Match first-attempt event, image build, workload,
cache policy and revision for the full runs; track both elapsed and runner time.
A noisy or failed experiment never disables or replaces existing tests.
