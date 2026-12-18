#!/usr/bin/env bash
set -Eeuo pipefail

stage=input
trap 'rc=$?; echo "::error::Ordinary Hinge probe failed at $stage (exit $rc)."; exit "$rc"' ERR
harness="$PWD/validation_hinge"
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-hinge.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
gradle_bin=$(type -P gradle)

python -B -m tests.convert_mob_probe prepare "$scratch/fixture"
fixture="$scratch/fixture"
# Exercise the exact public command again on the same source. No generate-mob.
python -B -m bedrock_port convert "$fixture/input" "$fixture/converted" > "$scratch/repeated.json"
cmp "$fixture/conversion.json" "$scratch/repeated.json"
for variant in warm-server warm-client server client; do
    mkdir "$scratch/$variant"
    cp -a "$fixture/converted/build.gradle" "$fixture/converted/settings.gradle" "$fixture/converted/src" "$scratch/$variant/"
    if [[ -f "$fixture/converted/gradle.properties" ]]; then
        cp -a "$fixture/converted/gradle.properties" "$scratch/$variant/"
    fi
    diff -qr "$fixture/converted/src" "$scratch/$variant/src"
done

stage=display
sudo apt-get -q update
sudo apt-get install -y --no-install-recommends xvfb xauth libgl1-mesa-dri libglx-mesa0 mesa-vulkan-drivers
server_overlay="$fixture/server-overlay"
export BEHAVIOR_PROBE_ASSETS="$server_overlay"
export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$harness/client"
export ENTITY_PROBE_ID=behavior_probe:hinge
client_overlay="$PWD/tests/behavior_probe_assets/client/overlay.gradle"
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)

stage=dependency-warmup
cat > "$scratch/warm-only.gradle" <<'GRADLE'
gradle.rootProject { project ->
    project.tasks.withType(org.gradle.api.tasks.JavaExec).configureEach { task ->
        if (!(task.name in ['runGameTest', 'runClient'])) return
        task.onlyIf {
            task.classpath.files
            task.jvmArgumentProviders.each { it.asArguments() }
            task.argumentProviders.each { it.asArguments() }
            logger.lifecycle("Dependency warmup only; skipping application launch for " + task.name)
            return false
        }
    }
}
GRADLE
# Warm in disposable projects and retain no world, launch output or observations.
# A log marker and nonexistence of reports both guard against accidental warm launches.
export BEHAVIOR_PROBE_REPORT="$scratch/warm-server.xml"
export ENTITY_PROBE_REPORT="$scratch/warm-client.json"
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm-server" -I "$server_overlay/overlay.gradle" \
        -I "$scratch/warm-only.gradle" runGameTest >"$scratch/warm-server.log" 2>&1; then
    tail -n 120 "$scratch/warm-server.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runGameTest' "$scratch/warm-server.log"
if ! timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm-client" -I "$ENTITY_PROBE_ASSETS/overlay.gradle" \
        -I "$client_overlay" -I "$scratch/warm-only.gradle" runClient >"$scratch/warm-client.log" 2>&1; then
    tail -n 120 "$scratch/warm-client.log"
    exit 1
fi
grep -Fq 'Dependency warmup only; skipping application launch for runClient' "$scratch/warm-client.log"
[[ ! -e "$BEHAVIOR_PROBE_REPORT" && ! -e "$ENTITY_PROBE_REPORT" ]]

stage=offline-fresh-server
export BEHAVIOR_PROBE_REPORT="$scratch/server.xml"
[[ ! -e "$BEHAVIOR_PROBE_REPORT" && ! -e "$scratch/server/.gradle" && ! -e "$scratch/server/run" ]]
if ! timeout 5m "$gradle_bin" --offline "${args[@]}" -p "$scratch/server" -I "$server_overlay/overlay.gradle" \
        jar runGameTest >"$scratch/server.log" 2>&1; then
    tail -n 150 "$scratch/server.log"
    exit 1
fi
python -B -m tests.behavior_probe check "$BEHAVIOR_PROBE_REPORT"
# Only the production jar: no generated fixture or observer may be packaged in it.
shopt -s nullglob
jars=("$scratch/server"/build/libs/*.jar)
test "${#jars[@]}" -eq 1

stage=offline-fresh-client
export ENTITY_PROBE_REPORT="$scratch/client.json"
[[ ! -e "$ENTITY_PROBE_REPORT" && ! -e "$scratch/client/.gradle" && ! -e "$scratch/client/probe-client" ]]
if ! LIBGL_ALWAYS_SOFTWARE=1 timeout 5m xvfb-run -a -s '-screen 0 1280x720x24' \
        "$gradle_bin" --offline "${args[@]}" -p "$scratch/client" -I "$ENTITY_PROBE_ASSETS/overlay.gradle" \
        -I "$client_overlay" runClient >"$scratch/client.log" 2>&1; then
    tail -n 150 "$scratch/client.log"
    exit 1
fi

stage=observation-controls
python -B -m tests.convert_mob_probe check "$fixture" "${jars[0]}" "$BEHAVIOR_PROBE_REPORT" "$ENTITY_PROBE_REPORT"
python -B "$harness/check_evidence.py" "$fixture" "${jars[0]}" "$BEHAVIOR_PROBE_REPORT" "$ENTITY_PROBE_REPORT"
