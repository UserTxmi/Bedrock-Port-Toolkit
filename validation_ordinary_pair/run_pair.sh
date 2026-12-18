#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
phase(){ printf 'static-pair-gate: %s %s\n' "$stage" "$1"; }
failed(){ printf '::error::Static pair gate stopped at %s (exit %d).\n' "$stage" "$1"; }
trap 'rc=$?; failed "$rc"; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/static-pair.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
export BPT_PAIR_HARNESS="$PWD/validation_ordinary_pair"
gradle=$(type -P gradle)
args=(--no-daemon --no-build-cache --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
    -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
    -Porg.gradle.java.installations.auto-detect=false)
probe=(python -B -m validation_ordinary_pair.probe)

# Allowlisted information only: do not print matching input, raw log, stack
# material, entity handles, paths, coordinates or any configured values.
summarize_server_failure() {
    local log=$1 code event n=0
    while IFS= read -r code; do
        case "$code" in
            'PAIR-PROBE arena-rotation'|'PAIR-PROBE arena-dimensions'| \
            'PAIR-PROBE arena-route-outside'|'PAIR-PROBE arena-floor'| \
            'PAIR-PROBE arena-obstruction'|'PAIR-PROBE arena-route-not-ticking'| \
            'PAIR-PROBE arena-actor-outside'|'PAIR-PROBE arena-actor-not-ticking'| \
            'PAIR-PROBE hinge-initial-obstructed'|'PAIR-PROBE finch-far-obstructed'| \
            'PAIR-PROBE finch-near-obstructed'|'PAIR-PROBE wrong-id-or-dead'|'PAIR-PROBE registry-or-pathfinder'| \
            'PAIR-PROBE profile-class'|'PAIR-PROBE initial-health'| \
            'PAIR-PROBE max-health'|'PAIR-PROBE movement-speed'| \
            'PAIR-PROBE attack-damage'|'PAIR-PROBE knockback'|'PAIR-PROBE width-x'| \
            'PAIR-PROBE width-z'|'PAIR-PROBE height'|'PAIR-PROBE gravity'| \
            'PAIR-PROBE distinct-pushability'|'PAIR-PROBE finch-piston'| \
            'PAIR-PROBE aliased-mobs'|'PAIR-PROBE setup-distance'| \
            'PAIR-PROBE hinge-wrong-target'|'PAIR-PROBE finch-wrong-target'| \
            'PAIR-PROBE finch-outside-range'|'PAIR-PROBE hinge-pig-damaged'| \
            'PAIR-PROBE finch-pig-damaged'|'PAIR-PROBE missing-finch-range-control'| \
            'PAIR-PROBE missing-finch-positive-control'|'PAIR-PROBE missing-live-pursuit'| \
            'PAIR-PROBE no-pursuit-damage'|'PAIR-PROBE wrong-damage-owner'| \
            'PAIR-PROBE jar-path'|'PAIR-PROBE jar-mod-origin'|'PAIR-PROBE jar-digest'| \
            'PAIR-PROBE jar-code-source'|'PAIR-PROBE jar-provenance'|'PAIR-PROBE jar-classpath')
                printf 'static-pair-gate: offline-server assertion=%s\n' "${code#PAIR-PROBE }"
                n=$((n+1))
                if (( n >= 3 )); then break; fi ;;
        esac
    done < <(LC_ALL=C grep -oE 'PAIR-PROBE [a-z0-9-]+' "$log" | LC_ALL=C awk '!seen[$0]++' || :)
    if (( n == 0 )); then printf 'static-pair-gate: offline-server assertion=not-captured\n'; fi
    while IFS= read -r event; do
        case "$event" in
            'PAIR-WITNESS authored-arena-and-route-ticking'|'PAIR-WITNESS both-initial-los-clear'| \
            'PAIR-WITNESS jar-origin'|'PAIR-WITNESS registered-physical-both'| \
            'PAIR-WITNESS initial-target-geometry'|'PAIR-WITNESS rotation-none'| \
            'PAIR-WITNESS rotation-clockwise-90'|'PAIR-WITNESS rotation-clockwise-180'| \
            'PAIR-WITNESS rotation-counterclockwise-90'|'PAIR-WITNESS finch-far-minimum'| \
            'PAIR-WITNESS finch-near-control-set'|'PAIR-WITNESS hinge-selected-own-cow'| \
            'PAIR-WITNESS finch-selected-own-cow'|'PAIR-WITNESS hinge-reachable-travel'| \
            'PAIR-WITNESS finch-reachable-travel'|'PAIR-WITNESS hinge-cow-wounded'| \
            'PAIR-WITNESS finch-cow-wounded'|'PAIR-WITNESS hinge-attributed-damage'| \
            'PAIR-WITNESS finch-attributed-damage')
                printf 'static-pair-gate: offline-server witness=%s\n' "${event#PAIR-WITNESS }" ;;
        esac
    done < <(LC_ALL=C grep -oE 'PAIR-WITNESS [a-z0-9-]+' "$log" | LC_ALL=C awk '!seen[$0]++' || :)
}

run_log() {
    local log=$1 rc label=unclassified
    shift
    if "$@" >"$log" 2>&1; then return 0; else rc=$?; fi
    if [[ $rc = 124 || $rc = 137 ]]; then label=timeout
    elif LC_ALL=C grep -Eq 'IllegalClassLoadError|is in a defined mixin package .*cannot be referenced directly' "$log"; then label=mixin-package-classload
    elif LC_ALL=C grep -Fq 'Received status code 429 from server:' "$log"; then label=repository-throttled
    else
        local code
        code=$(LC_ALL=C grep -oE 'PAIR-PROBE [a-z0-9-]+' "$log" | LC_ALL=C sed -n '1p' || :)
        case "$code" in
            'PAIR-PROBE jar-'*|'PAIR-PROBE product-src-leak') label=jar-provenance ;;
            'PAIR-PROBE arena-'*) label=server-arena ;;
            'PAIR-PROBE draw-'*) label=client-model-or-texture ;;
            'PAIR-PROBE server-'*) label=server-receipt ;;
            'PAIR-PROBE client-'*) label=client-receipt ;;
            'PAIR-PROBE finch-'*|'PAIR-PROBE hinge-'*|'PAIR-PROBE missing-'*|'PAIR-PROBE wrong-'*) label=server-behavior ;;
        esac
        if [[ $label = unclassified ]]; then
            if LC_ALL=C grep -Eq 'MixinApplyError|InvalidMixin|MixinTransformerError' "$log"; then label=mixin
            elif LC_ALL=C grep -Eqi 'could not resolve|could not find|no cached version' "$log"; then label=dependencies
            elif LC_ALL=C grep -Eqi 'compilation failed|:compile.* failed' "$log"; then label=compile
            elif LC_ALL=C grep -Eqi 'xvfb-run: error|glfw error|no display' "$log"; then label=display
            elif LC_ALL=C grep -Eqi 'test failed|AssertionError|AssertionException|Condition not met' "$log"; then label=assertion-or-timeout
            fi
        fi
    fi
    printf 'static-pair-gate: %s signal=%s\n' "$stage" "$label"
    if [[ $stage = offline-server ]]; then summarize_server_failure "$log"; fi
    failed "$rc"
    exit "$rc"
}

phase started
run_log "$scratch/fixture.log" "${probe[@]}" build "$scratch/input"
python -B -m bedrock_port convert "$scratch/input" "$scratch/output" >"$scratch/report.json" 2>"$scratch/convert.log"
run_log "$scratch/preflight.log" "${probe[@]}" product "$scratch/input" "$scratch/output" "$scratch/report.json"
cp -a "$scratch/output" "$scratch/original"
python -B -m bedrock_port convert "$scratch/input" "$scratch/output" >"$scratch/repeat.json" 2>"$scratch/repeat.log"
cmp "$scratch/report.json" "$scratch/repeat.json"
diff -qr "$scratch/original" "$scratch/output" >/dev/null
phase passed

stage=ordinary-jar
phase started
run_log "$scratch/build.log" timeout -k 10s 8m "$gradle" "${args[@]}" -p "$scratch/output" jar
shopt -s nullglob
jars=("$scratch/output"/build/libs/*.jar)
test "${#jars[@]}" = 1
export BPT_PAIR_JAR="${jars[0]}"
run_log "$scratch/sha" "${probe[@]}" artifact "$scratch/output" "$BPT_PAIR_JAR"
export BPT_PAIR_SHA
BPT_PAIR_SHA=$(<"$scratch/sha")
[[ $BPT_PAIR_SHA =~ ^[a-f0-9]{64}$ ]]
export BPT_PAIR_TEST_SOURCE="$scratch/output/src/generated/gametest/java"
chmod a-w "$BPT_PAIR_JAR"
phase passed

for lane in server client; do
    for context in warm live; do
        dir="$scratch/$lane-$context"
        run_log "$scratch/launcher.log" "${probe[@]}" launcher "$scratch/output" "$BPT_PAIR_HARNESS/server/shared_jar_behavior.json" "$dir"
        mkdir -m 700 "$dir-home"
        test ! -e "$dir/src"
    done
done

configure(){
    export BPT_PAIR_LANE=$1
    dir="$scratch/$1-$2"
    export BPT_PAIR_XML="$dir/result.xml"
    export BPT_PAIR_REPORT="$dir/receipt"
    if [[ $1 = server ]]; then BPT_PAIR_ASSETS="$dir-test-resources"
    else BPT_PAIR_ASSETS="$BPT_PAIR_HARNESS/client/resources"; fi
    export BPT_PAIR_ASSETS
    test ! -e "$dir/src"
    test ! -e "$dir/receipt"
    test ! -e "$dir/result.xml"
    test ! -e "$dir/.gradle"
}

for lane in server client; do
    stage="warm-$lane-dependencies"
    phase started
    configure "$lane" warm
    if [[ $lane = server ]]; then task=runGameTest; else task=runClient; fi
    run_log "$scratch/warm-$lane.log" env HOME="$dir-home" BPT_PAIR_WARM_ONLY=true timeout -k 10s 6m \
        "$gradle" "${args[@]}" -p "$dir" -I "$BPT_PAIR_HARNESS/overlay.gradle" "$task"
    grep -Fxq "pair-warm-only: $task skipped" "$scratch/warm-$lane.log"
    test ! -e "$BPT_PAIR_XML"
    test ! -e "$BPT_PAIR_REPORT"
    phase passed
done

stage=offline-server
phase started
configure server live
run_log "$scratch/native-server.log" env HOME="$dir-home" timeout -k 10s 6m "$gradle" --offline \
    "${args[@]}" -p "$dir" -I "$BPT_PAIR_HARNESS/overlay.gradle" runGameTest
run_log "$scratch/server-receipt.log" "${probe[@]}" server "$BPT_PAIR_XML" "$BPT_PAIR_REPORT" "$BPT_PAIR_SHA"
server_xml=$BPT_PAIR_XML; server_receipt=$BPT_PAIR_REPORT
phase 'verified xml=3 distinct-runtime-behaviors=yes'

stage=display
phase started
run_log "$scratch/display-update.log" sudo apt-get -q update
run_log "$scratch/display-install.log" sudo apt-get install -y --no-install-recommends \
    xvfb xauth libgl1-mesa-dri libglx-mesa0 mesa-vulkan-drivers
phase passed

stage=offline-client
phase started
configure client live
mkdir -m 700 "$dir-runtime"
run_log "$scratch/native-client.log" env HOME="$dir-home" XDG_RUNTIME_DIR="$dir-runtime" LIBGL_ALWAYS_SOFTWARE=1 \
    timeout -k 10s 6m xvfb-run -a -s '-screen 0 1280x720x24' \
    "$gradle" --offline "${args[@]}" -p "$dir" -I "$BPT_PAIR_HARNESS/overlay.gradle" runClient
phase passed

stage=verified-native-receipts
diff -qr "$scratch/original/src" "$scratch/output/src" >/dev/null
for f in build.gradle settings.gradle; do cmp "$scratch/original/$f" "$scratch/output/$f"; done
[[ $(sha256sum "$BPT_PAIR_JAR" | cut -d ' ' -f1) = "$BPT_PAIR_SHA" ]]
run_log "$scratch/summary.json" "${probe[@]}" result "$scratch/output" "$BPT_PAIR_JAR" \
    "$server_xml" "$server_receipt" "$BPT_PAIR_REPORT"
cat "$scratch/summary.json"
