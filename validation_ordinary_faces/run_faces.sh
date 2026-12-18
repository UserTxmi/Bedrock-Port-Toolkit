#!/usr/bin/env bash
set -Eeuo pipefail
stage=preflight
phase() { printf 'six-face-gate: %s %s\n' "$stage" "$1"; }
hard_fail() { printf '::error::Six-face gate failed at %s (exit %d).\n' "$stage" "$1"; }
trap 'rc=$?; hard_fail "$rc"; exit "$rc"' ERR
harness="$PWD/validation_ordinary_faces"
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-faces.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
gradle_bin=$(type -P gradle)
gradle_opts=(--no-daemon --no-build-cache --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
    -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
    -Porg.gradle.java.installations.auto-detect=false)

# Do not echo captured paths, stacks, logs or environment variables.
run_logged() {
    local out=$1 rc signal=unclassified
    shift
    if "$@" >"$out" 2>&1; then return; else rc=$?; fi
    if [[ $rc = 124 ]] || [[ $rc = 137 ]]; then signal=timeout-or-kill
    elif LC_ALL=C grep -Fq 'Received status code 429 from server:' "$out" &&
         LC_ALL=C grep -Eq "Could not (GET|HEAD) 'https://repo[.]maven[.]apache[.]org/maven2/" "$out"; then
        signal=maven-central-rate-limit
    elif LC_ALL=C grep -Eqi '(could not resolve|could not (find|download)|unable to download|checksum verification failed)' "$out"; then
        signal=dependency-resolution
    elif LC_ALL=C grep -Eqi '(display|xvfb-run: error|glfw error)' "$out"; then signal=display
    elif LC_ALL=C grep -Eqi 'IllegalClassLoadError|is in a defined mixin package .*cannot be referenced directly' "$out"; then
        signal=mixin-package-classload
    elif LC_ALL=C grep -Eqi '(compilation failed|unsupported class file major version|mixinapplyerror|invalidmixin)' "$out"; then
        signal=compile-or-overlay
    elif LC_ALL=C grep -Fq 'BakedFaces:' "$out"; then signal=client-model-or-pixels
    elif LC_ALL=C grep -Eqi '(gametest.*failed|AssertionException|test failed)' "$out"; then signal=game-assertion
    fi
    printf 'six-face-gate: %s signal=%s\n' "$stage" "$signal"
    hard_fail "$rc"
    exit "$rc"
}

phase started
run_logged "$scratch/fixture.log" python -B -m validation_ordinary_faces.probe build "$scratch/input"
python -B -m bedrock_port convert "$scratch/input" "$scratch/ordinary" \
    >"$scratch/report.json" 2>"$scratch/convert.log"
run_logged "$scratch/shape.log" python -B -m validation_ordinary_faces.probe preflight \
    "$scratch/input" "$scratch/ordinary" "$scratch/report.json"
for lane in warm server client; do
    cp -a "$scratch/ordinary" "$scratch/$lane"
    mkdir -m 700 "$scratch/$lane-home"
done
export FACES_CLIENT_ASSETS="$harness/client"
export FACES_SERVER_ASSETS="$harness/server"
export FACES_SERVER_RESOURCES="$scratch/server-overlay-resources"
run_logged "$scratch/overlay.log" python -B -m validation_ordinary_faces.probe overlay \
    "$scratch/ordinary" "$FACES_SERVER_ASSETS" "$FACES_SERVER_RESOURCES"
phase passed

stage=dependency-warmup
phase started
cat > "$scratch/no-java-launch.gradle" <<'GRADLE'
gradle.rootProject { project ->
    project.tasks.withType(org.gradle.api.tasks.JavaExec).configureEach { task ->
        if (task.name == 'runGameTest' || task.name == 'runClient') task.onlyIf {
            task.classpath.files
            task.jvmArgumentProviders.each { it.asArguments() }
            task.argumentProviders.each { it.asArguments() }
            logger.lifecycle("six-face dependency warmup: skip ${task.name}")
            return false
        }
    }
}
GRADLE
export FACES_SERVER_XML="$scratch/warm.xml"
export FACES_CLIENT_RECEIPT="$scratch/warm.receipt"
run_logged "$scratch/warm.log" env HOME="$scratch/warm-home" timeout -k 10s 8m \
    "$gradle_bin" "${gradle_opts[@]}" -p "$scratch/warm" -I "$FACES_SERVER_ASSETS/overlay.gradle" \
    -I "$FACES_CLIENT_ASSETS/overlay.gradle" -I "$scratch/no-java-launch.gradle" runGameTest runClient
grep -Fxq 'six-face dependency warmup: skip runGameTest' "$scratch/warm.log"
grep -Fxq 'six-face dependency warmup: skip runClient' "$scratch/warm.log"
test ! -e "$FACES_SERVER_XML"
test ! -e "$FACES_CLIENT_RECEIPT"
phase passed

stage=offline-server-game-tests
phase started
export FACES_SERVER_XML="$scratch/native.xml"
test ! -e "$scratch/server/probe-server"
run_logged "$scratch/server.log" env HOME="$scratch/server-home" timeout -k 10s 6m \
    "$gradle_bin" --offline "${gradle_opts[@]}" -p "$scratch/server" \
    -I "$FACES_SERVER_ASSETS/overlay.gradle" runGameTest
test -s "$FACES_SERVER_XML"
run_logged "$scratch/server-xml.log" python -B -m validation_ordinary_faces.probe verify-server "$FACES_SERVER_XML"
printf 'six-face-gate: %s xml=verified cases=5\n' "$stage"
phase passed

stage=display
phase started
run_logged "$scratch/apt-update.log" sudo apt-get -q update
run_logged "$scratch/apt-install.log" sudo apt-get install -y --no-install-recommends \
    xvfb xauth libgl1-mesa-dri libglx-mesa0 mesa-vulkan-drivers
phase passed

stage=offline-native-client-baked-atlas
phase started
export FACES_CLIENT_RECEIPT="$scratch/client.receipt"
test ! -e "$scratch/client/probe-client"
mkdir -m 700 "$scratch/client-runtime"
run_logged "$scratch/client.log" env HOME="$scratch/client-home" XDG_RUNTIME_DIR="$scratch/client-runtime" \
    LIBGL_ALWAYS_SOFTWARE=1 timeout -k 10s 6m xvfb-run -a -s '-screen 0 1280x720x24' \
    "$gradle_bin" --offline "${gradle_opts[@]}" -p "$scratch/client" \
    -I "$FACES_CLIENT_ASSETS/overlay.gradle" jar runClient
test -s "$FACES_CLIENT_RECEIPT"
phase passed

stage=receipts-and-unchanged-production
phase started
for lane in warm server client; do
    cmp -s "$scratch/ordinary/build.gradle" "$scratch/$lane/build.gradle"
    cmp -s "$scratch/ordinary/settings.gradle" "$scratch/$lane/settings.gradle"
    diff -qr "$scratch/ordinary/src" "$scratch/$lane/src" >/dev/null 2>&1
done
shopt -s nullglob
jars=("$scratch/client"/build/libs/*.jar)
test "${#jars[@]}" = 1
run_logged "$scratch/summary.json" python -B -m validation_ordinary_faces.probe result "$scratch/ordinary" \
    "${jars[0]}" "$FACES_SERVER_XML" "$FACES_CLIENT_RECEIPT"
cat "$scratch/summary.json"
phase passed
