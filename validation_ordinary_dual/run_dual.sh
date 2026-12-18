#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
trap 'rc=$?; echo "::error::Ordinary dual-effect gate failed at $stage (exit $rc)."; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-dual.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
gradle_bin=$(type -P gradle)

classify() {
    local reason=unclassified
    if grep -Eqi 'could not resolve|not available for offline' "$1"; then reason=dependency-resolution;
    elif grep -Eqi 'mixinapplyerror|invalidmixin|injection failure' "$1"; then reason=observer-mixin;
    elif grep -Eqi 'did not load from|wrong ordinary mod origin|class directory or different artifact|carry the one ordinary jar' "$1"; then reason=jar-provenance;
    elif grep -Eqi 'native completion|Wrong number of live item-use ticks|Premature food/effect' "$1"; then reason=survival-completion;
    elif grep -Eqi 'Negative control|nearby player was affected|unexpected hunger change' "$1"; then reason=survival-control; fi
    printf '::error::Ordinary dual-effect gate failed at %s; category=%s\n' "$stage" "$reason"
}

for order in ab ba; do
    b="$scratch/$order"
    mkdir "$b"
    python -B -m validation_ordinary_dual.probe build "$b/source" "$order"
    python -B -m bedrock_port convert "$b/source" "$b/generated" >"$b/report.json"
    python -B -m validation_ordinary_dual.probe source "$b/generated" "$b/report.json" "$order"
    cp -a "$b/generated" "$b/before"
    python -B -m bedrock_port convert "$b/source" "$b/generated" >"$b/repeat.json"
    cmp "$b/report.json" "$b/repeat.json"
    diff -qr "$b/before" "$b/generated"
done
cmp "$scratch/ab/generated/build.gradle" "$scratch/ba/generated/build.gradle"
cmp "$scratch/ab/generated/settings.gradle" "$scratch/ba/generated/settings.gradle"

stage=production-dependencies
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)
if ! timeout 7m "$gradle_bin" "${args[@]}" -p "$scratch/ab/generated" compileJava >"$scratch/compile.log" 2>&1; then
    classify "$scratch/compile.log"; exit 1
fi
shopt -s nullglob
for order in ab ba; do
    stage="ordinary-jar-$order"
    b="$scratch/$order"
    if ! timeout 4m "$gradle_bin" --offline "${args[@]}" -p "$b/generated" jar >"$b/jar.log" 2>&1; then
        classify "$b/jar.log"; exit 1
    fi
    jars=("$b/generated"/build/libs/*.jar)
    test "${#jars[@]}" -eq 1
    python -B -m validation_ordinary_dual.probe artifact "$b/generated" "${jars[0]}" "$order"
    sha256sum "${jars[0]}" >"$b/artifact.sha"
    python -B -m validation_ordinary_dual.probe prepare "$b/generated" "$b/native"
    test ! -e "$b/native/project/src"
done

stage=server-dependencies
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
python -B -m validation_ordinary_dual.probe prepare "$scratch/ab/generated" "$scratch/warm"
jars=("$scratch/ab/generated"/build/libs/*.jar)
export ORDINARY_DUAL_OVERLAY="$scratch/warm/overlay" ORDINARY_DUAL_ORDER=ab ORDINARY_DUAL_JAR="${jars[0]}"
if ! timeout 7m "$gradle_bin" "${args[@]}" -p "$scratch/warm/project" -I "$ORDINARY_DUAL_OVERLAY/overlay.gradle" \
        -I "$scratch/warm-only.gradle" runGameTest >"$scratch/warm.log" 2>&1; then
    classify "$scratch/warm.log"; exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runGameTest' "$scratch/warm.log"
[[ ! -e "$scratch/warm/results.xml" && -z "$(find "$scratch/warm/observations" -mindepth 1 -print -quit)" ]]

for order in ab ba; do
    stage="offline-ordinary-jar-$order"
    b="$scratch/$order"
    jars=("$b/generated"/build/libs/*.jar)
    export ORDINARY_DUAL_OVERLAY="$b/native/overlay" ORDINARY_DUAL_ORDER="$order" ORDINARY_DUAL_JAR="${jars[0]}"
    [[ ! -e "$b/native/results.xml" && ! -e "$b/native/project/.gradle" && ! -e "$b/native/project/src" \
       && ! -e "$b/native/project/run" && -z "$(find "$b/native/observations" -mindepth 1 -print -quit)" ]]
    if ! timeout 5m "$gradle_bin" --offline "${args[@]}" -p "$b/native/project" \
            -I "$ORDINARY_DUAL_OVERLAY/overlay.gradle" runGameTest >"$b/native.log" 2>&1; then
        classify "$b/native.log"; exit 1
    fi
    sha256sum --check --status "$b/artifact.sha"
    diff -qr "$b/before/src" "$b/generated/src"
    for name in build.gradle settings.gradle; do cmp "$b/before/$name" "$b/generated/$name"; done
    stage="proof-$order"
    python -B -m validation_ordinary_dual.probe result "$scratch" "$order"
done
stage=paired-result
python -B -m validation_ordinary_dual.probe check "$scratch"
