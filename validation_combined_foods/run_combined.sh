#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
trap 'rc=$?; echo "::error::Combined food gate failed at $stage (exit $rc)."; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-combined.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle" PYTHONPATH="$PWD"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
harness="$PWD/validation_combined_foods"
gradle_bin=$(type -P gradle)
python -B "$harness/probe.py" build "$scratch/input" "$scratch/input.mcaddon"
python -B -m bedrock_port convert "$scratch/input.mcaddon" "$scratch/converted" >"$scratch/report.json"
python -B "$harness/probe.py" product "$scratch/input" "$scratch/converted" "$scratch/report.json"
cp -a "$scratch/converted" "$scratch/source-snapshot"
python -B -m bedrock_port convert "$scratch/input.mcaddon" "$scratch/converted" >"$scratch/repeat.json"
cmp "$scratch/report.json" "$scratch/repeat.json"
diff -qr "$scratch/source-snapshot" "$scratch/converted"

stage=ordinary-jar
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/converted" compileJava >"$scratch/compile.log" 2>&1; then
    tail -n 120 "$scratch/compile.log"
    exit 1
fi
if ! timeout 3m "$gradle_bin" --offline "${args[@]}" -p "$scratch/converted" jar >"$scratch/jar.log" 2>&1; then
    tail -n 120 "$scratch/jar.log"
    exit 1
fi
shopt -s nullglob
jars=("$scratch/converted"/build/libs/*.jar)
test "${#jars[@]}" -eq 1
export COMBINED_PRODUCT_JAR="${jars[0]}"
python -B "$harness/probe.py" artifact "$scratch/converted" "$COMBINED_PRODUCT_JAR"
sha256sum "$COMBINED_PRODUCT_JAR" >"$scratch/artifact.sha"
diff -qr "$scratch/source-snapshot/src" "$scratch/converted/src"
for name in build.gradle settings.gradle; do cmp "$scratch/source-snapshot/$name" "$scratch/converted/$name"; done
for variant in warm native; do
    python -B "$harness/probe.py" launcher "$scratch/converted" "$scratch/$variant"
    test ! -e "$scratch/$variant/project/src"
done

stage=server-dependency-warmup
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
export COMBINED_OVERLAY="$scratch/warm/overlay"
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm/project" -I "$COMBINED_OVERLAY/overlay.gradle" \
        -I "$scratch/warm-only.gradle" runGameTest >"$scratch/warm.log" 2>&1; then
    tail -n 120 "$scratch/warm.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runGameTest' "$scratch/warm.log"
[[ ! -e "$scratch/warm/results.xml" && -z "$(find "$scratch/warm/observations" -mindepth 1 -print -quit)" ]]

stage=offline-jar-only-server
export COMBINED_OVERLAY="$scratch/native/overlay"
[[ ! -e "$scratch/native/results.xml" && ! -e "$scratch/native/project/.gradle" && \
   ! -e "$scratch/native/project/src" && ! -e "$scratch/native/project/run" && \
   -z "$(find "$scratch/native/observations" -mindepth 1 -print -quit)" ]]
if ! timeout 5m "$gradle_bin" --offline "${args[@]}" -p "$scratch/native/project" -I "$COMBINED_OVERLAY/overlay.gradle" \
        runGameTest >"$scratch/native.log" 2>&1; then
    tail -n 150 "$scratch/native.log"
    exit 1
fi

stage=exact-native-controls
sha256sum --check "$scratch/artifact.sha"
diff -qr "$scratch/source-snapshot/src" "$scratch/converted/src"
python -B "$harness/probe.py" check "$scratch/converted" "$COMBINED_PRODUCT_JAR" \
    "$scratch/native/results.xml" "$scratch/native/observations"
