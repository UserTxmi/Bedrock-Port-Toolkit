#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
trap 'rc=$?; echo "::error::Ordinary Hinge age gate failed at $stage (exit $rc)."; exit "$rc"' ERR
harness="$PWD/validation_ordinary_age"
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-entity-age.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
gradle_bin=$(type -P gradle)

python -B -m tests.auto_mob_probe build "$scratch/input"
for variant in animated static; do
    python -B -m bedrock_port convert "$scratch/input/$variant" "$scratch/$variant" >"$scratch/$variant-conversion.json"
    test ! -e "$scratch/$variant/.bedrock-port-entity-preview"
done
python -B "$harness/check_age.py" preflight "$scratch"
cmp "$scratch/animated/build.gradle" "$scratch/static/build.gradle"
cmp "$scratch/animated/settings.gradle" "$scratch/static/settings.gradle"
diff -qr "$scratch/animated/src/generated/main/java" "$scratch/static/src/generated/main/java"
cp -a "$scratch/animated" "$scratch/warm"

stage=display
sudo apt-get -q update
sudo apt-get install -y --no-install-recommends xvfb xauth libgl1-mesa-dri libglx-mesa0 mesa-vulkan-drivers
export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$harness/overlay"
export ENTITY_PROBE_ID="behavior_probe:hinge"
unset ENTITY_PROBE_PRISM
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false -I "$ENTITY_PROBE_ASSETS/overlay.gradle"
      -I "$PWD/tests/behavior_probe_assets/client/overlay.gradle")

# Only print bounded classification, not Gradle, Java or user environment log content.
classify() {
    if grep -Fqi 'Unclean framebuffer control' "$1"; then echo 'diagnostic: foreground markers before summon';
    elif grep -Fqi 'visible markers' "$1"; then echo 'diagnostic: missing visible framebuffer markers';
    elif grep -Fqi 'missing age samples' "$1"; then echo 'diagnostic: incomplete age windows';
    elif grep -Fqi 'expected ordinary' "$1"; then echo 'diagnostic: wrong ordinary renderer evidence';
    elif grep -Fqi 'could not resolve' "$1"; then echo 'diagnostic: Gradle dependency resolution';
    elif grep -Eqi 'mixinapplyerror|invalidmixin|injection failure' "$1"; then echo 'diagnostic: observer mixin failed';
    else echo 'diagnostic: occurrence not classified'; fi
}

stage=dependency-warmup
cat > "$scratch/warm-only.gradle" <<'GRADLE'
gradle.rootProject { project ->
    project.tasks.withType(org.gradle.api.tasks.JavaExec).configureEach { task ->
        if (task.name == 'runClient') task.onlyIf {
            task.classpath.files
            task.jvmArgumentProviders.each { it.asArguments() }
            task.argumentProviders.each { it.asArguments() }
            logger.lifecycle("Dependency warmup only; skipping application launch for runClient")
            return false
        }
    }
}
GRADLE
mkdir -m 700 "$scratch/warm-home"
export ENTITY_PROBE_REPORT="$scratch/warm-draws.json"
if ! HOME="$scratch/warm-home" timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm" \
        -I "$scratch/warm-only.gradle" runClient >"$scratch/warm.log" 2>&1; then
    classify "$scratch/warm.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runClient' "$scratch/warm.log"
test ! -e "$ENTITY_PROBE_REPORT"

for variant in animated static; do
    stage="offline-$variant-client"
    project="$scratch/$variant"
    export ENTITY_PROBE_REPORT="$scratch/$variant-draws.json"
    [[ ! -e "$ENTITY_PROBE_REPORT" && ! -e "$project/.gradle" && ! -e "$project/probe-client" ]]
    mkdir -m 700 "$scratch/$variant-home" "$scratch/$variant-runtime"
    if ! HOME="$scratch/$variant-home" XDG_RUNTIME_DIR="$scratch/$variant-runtime" LIBGL_ALWAYS_SOFTWARE=1 \
            timeout 5m xvfb-run -a -s '-screen 0 1280x720x24' \
            "$gradle_bin" --offline "${args[@]}" -p "$project" jar runClient >"$scratch/$variant.log" 2>&1; then
        classify "$scratch/$variant.log"
        exit 1
    fi
done

stage=authored-numeric-and-framebuffer
python -B "$harness/check_age.py" check "$scratch"
