#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
trap 'rc=$?; echo "::error::Ordinary Moon Biscuit gate failed at $stage (exit $rc)."; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-moon.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle" PYTHONPATH="$PWD"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
harness="$PWD/validation_moon_convert"
gradle_bin=$(type -P gradle)
python -B -m tests.callback_probe build "$scratch/source"
python -B -m bedrock_port convert "$scratch/source" "$scratch/converted" > "$scratch/report.json"
python -B "$harness/probe.py" source "$scratch/source" "$scratch/converted" "$scratch/report.json"
cp -a "$scratch/converted" "$scratch/original-snapshot"
python -B -m bedrock_port convert "$scratch/source" "$scratch/converted" > "$scratch/repeat.json"
cmp "$scratch/report.json" "$scratch/repeat.json"
diff -qr "$scratch/original-snapshot" "$scratch/converted"

stage=oracle-staging
for variant in warm native; do
    python -B -m tests.callback_probe prepare "$scratch/converted" "$scratch/$variant"
    python -B "$harness/probe.py" stage "$scratch/converted" "$scratch/$variant"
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
export MECHANIC_PROBE_ASSETS="$scratch/warm/overlay"
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm/project" -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" \
        -I "$scratch/warm-only.gradle" runGameTest >"$scratch/warm.log" 2>&1; then
    tail -n 120 "$scratch/warm.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runGameTest' "$scratch/warm.log"
test ! -e "$scratch/warm/results.xml"

stage=offline-fresh-server
export MECHANIC_PROBE_ASSETS="$scratch/native/overlay"
[[ ! -e "$scratch/native/results.xml" && ! -e "$scratch/native/project/.gradle" && ! -e "$scratch/native/project/run" ]]
if ! timeout 5m "$gradle_bin" --offline "${args[@]}" -p "$scratch/native/project" -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" \
        jar runGameTest >"$scratch/native.log" 2>&1; then
    tail -n 150 "$scratch/native.log"
    exit 1
fi

stage=runtime-controls
diff -qr "$scratch/original-snapshot" "$scratch/converted"
shopt -s nullglob
jars=("$scratch/native/project"/build/libs/*.jar)
test "${#jars[@]}" -eq 1
python -B -m tests.mechanic_probe check "$scratch/native/results.xml"
python -B "$harness/probe.py" check "$scratch/source" "$scratch/converted" "$scratch/report.json"     "$scratch/native" "${jars[0]}" "$scratch/native/results.xml"
