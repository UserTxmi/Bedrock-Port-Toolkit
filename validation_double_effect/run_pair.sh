#!/usr/bin/env bash
set -Eeuo pipefail
stage=input
trap 'rc=$?; echo "::error::Specialized double effect gate failed at $stage (exit $rc)."; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/specialized-pair.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle" PYTHONPATH="$PWD"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
harness="$PWD/validation_double_effect"
gradle_bin=$(type -P gradle)
python -B "$harness/probe.py" build "$scratch/source"
python -B -m bedrock_port generate-mechanic "$scratch/source" "$scratch/generated" \
    --item mechanic_probe:star_cracker --component mechanic_probe:after_cracker > "$scratch/report.json"
python -B "$harness/probe.py" source "$scratch/generated" "$scratch/report.json"
python -B "$harness/probe.py" prepare "$scratch/generated" "$scratch/warm"
python -B "$harness/probe.py" prepare "$scratch/generated" "$scratch/native"
for variant in warm native; do
    diff -qr "$scratch/generated/src" "$scratch/$variant/project/src"
    cmp "$scratch/generated/build.gradle" "$scratch/$variant/project/build.gradle"
    cmp "$scratch/generated/settings.gradle" "$scratch/$variant/project/settings.gradle"
    mkdir "$scratch/$variant/observations"
done

stage=dependency-warmup
cat > "$scratch/warm-only.gradle" <<'GRADLE'
gradle.rootProject { project ->
    project.tasks.withType(org.gradle.api.tasks.JavaExec).configureEach { task ->
        if (task.name == 'runGameTest') task.onlyIf {
            task.classpath.files
            task.jvmArgumentProviders.each { it.asArguments() }
            task.argumentProviders.each { it.asArguments() }
            logger.lifecycle("Dependency warmup only; skipping application launch for runGameTest")
            return false
        }
    }
}
GRADLE
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)
export MECHANIC_PROBE_ASSETS="$scratch/warm/overlay" PAIR_EVIDENCE="$scratch/warm/observations"
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm/project" -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" \
        -I "$scratch/warm-only.gradle" runGameTest >"$scratch/warm.log" 2>&1; then
    tail -n 120 "$scratch/warm.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runGameTest' "$scratch/warm.log"
[[ ! -e "$scratch/warm/results.xml" && -z "$(find "$PAIR_EVIDENCE" -mindepth 1 -print -quit)" ]]

stage=offline-fresh-server
export MECHANIC_PROBE_ASSETS="$scratch/native/overlay" PAIR_EVIDENCE="$scratch/native/observations"
[[ ! -e "$scratch/native/results.xml" && ! -e "$scratch/native/project/.gradle" && \
   ! -e "$scratch/native/project/run" && -z "$(find "$PAIR_EVIDENCE" -mindepth 1 -print -quit)" ]]
if ! timeout 5m "$gradle_bin" --offline "${args[@]}" -p "$scratch/native/project" -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" \
        jar runGameTest >"$scratch/native.log" 2>&1; then
    tail -n 150 "$scratch/native.log"
    exit 1
fi

stage=controls
# The oracle can add classes/resources only to gametest; verify main sources still unchanged.
diff -qr "$scratch/generated/src" "$scratch/native/project/src"
cmp "$scratch/generated/build.gradle" "$scratch/native/project/build.gradle"
cmp "$scratch/generated/settings.gradle" "$scratch/native/project/settings.gradle"
shopt -s nullglob
jars=("$scratch/native/project"/build/libs/*.jar)
test "${#jars[@]}" -eq 1
python -B -m tests.mechanic_probe check "$scratch/native/results.xml"
python -B "$harness/probe.py" check "$scratch/generated" "${jars[0]}" "$scratch/native/results.xml" "$PAIR_EVIDENCE"
