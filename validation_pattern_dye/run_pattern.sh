#!/usr/bin/env bash
set -Eeuo pipefail
phase=ordinary-source
error(){ printf '::error::Pattern Lab gate failed at %s (exit %s).\n' "$phase" "$1"; }
trap 'rc=$?; error "$rc"; exit "$rc"' ERR
scratch=$(mktemp -d "$RUNNER_TEMP/pattern-dye.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for var in "${!ORG_GRADLE_PROJECT_@}"; do unset "$var"; done
gradle_bin=$(type -P gradle)
export BPT_PATTERN_HARNESS="$PWD/validation_pattern_dye"
probe=(python -B -m validation_pattern_dye.probe)
args=(--no-daemon --no-build-cache --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false)

run_log(){
    local log=$1 rc
    shift
    if "$@" >"$log" 2>&1; then return 0; else rc=$?; fi
    local signal=unclassified
    if [[ $rc = 124 || $rc = 137 ]]; then signal=timeout
    elif LC_ALL=C grep -Fq 'Received status code 429 from server:' "$log"; then signal=dependency-rate-limit
    elif LC_ALL=C grep -qE 'PATTERN-GATE jar-' "$log"; then signal=artifact-origin
    elif LC_ALL=C grep -qE 'PATTERN-GATE (checker|column|registry|shaped|grid)-' "$log"; then signal=recipe-assertion
    elif LC_ALL=C grep -qE 'PATTERN-GATE native-' "$log"; then signal=invalid-native-receipt
    elif LC_ALL=C grep -Eqi 'could not resolve|could not find|no cached version' "$log"; then signal=dependency-resolution
    elif LC_ALL=C grep -Eqi 'compilation failed|:compile.*failed' "$log"; then signal=java-compile
    fi
    printf 'pattern-dye-gate: %s signal=%s\n' "$phase" "$signal"
    # Optional exact assertion code: match only literals from this native oracle.
    local code
    code=$(LC_ALL=C grep -oE 'PATTERN-GATE (checker|column)-[a-z-]+' "$log" | LC_ALL=C sed -n '1p' || :)
    case "$code" in
        'PATTERN-GATE checker-canonical'|'PATTERN-GATE checker-canonical-result'| \
        'PATTERN-GATE column-canonical'|'PATTERN-GATE column-canonical-result'| \
        'PATTERN-GATE checker-ink'|'PATTERN-GATE column-ink'| \
        'PATTERN-GATE checker-former-diagonal'|'PATTERN-GATE checker-former-diagonal-mirror'| \
        'PATTERN-GATE checker-vertical-flip'|'PATTERN-GATE column-left'| \
        'PATTERN-GATE column-right'|'PATTERN-GATE column-missing-slot')
        printf 'pattern-dye-gate: %s assertion=%s\n' "$phase" "${code#PATTERN-GATE }" ;;
    esac
    error "$rc"
    exit "$rc"
}

run_log "$scratch/fixture.log" "${probe[@]}" build "$scratch/fixture"
run_log "$scratch/report.json" python -B -m bedrock_port convert "$scratch/fixture" "$scratch/ordinary"
run_log "$scratch/provenance.log" "${probe[@]}" product "$scratch/fixture" "$scratch/ordinary" "$scratch/report.json"
cp -a "$scratch/ordinary" "$scratch/original"
run_log "$scratch/repeat.json" python -B -m bedrock_port convert "$scratch/fixture" "$scratch/ordinary"
cmp -s "$scratch/report.json" "$scratch/repeat.json"
diff -qr "$scratch/original" "$scratch/ordinary" >/dev/null
run_log "$scratch/negative-input.log" "${probe[@]}" build-negative "$scratch/negative-input"
run_log "$scratch/negative.json" python -B -m bedrock_port convert "$scratch/negative-input" "$scratch/negative-project"
run_log "$scratch/negative-preflight.log" "${probe[@]}" unsupported "$scratch/negative-project" "$scratch/negative.json"

phase=seal-ordinary-jar
run_log "$scratch/jar.log" timeout -k 10s 7m "$gradle_bin" "${args[@]}" -p "$scratch/ordinary" jar
shopt -s nullglob
found=("$scratch/ordinary"/build/libs/*.jar)
test "${#found[@]}" -eq 1
export BPT_PATTERN_JAR="${found[0]}" BPT_PATTERN_TEST_JAVA="$scratch/ordinary/src/generated/gametest/java"
run_log "$scratch/digest" "${probe[@]}" artifact "$scratch/ordinary" "$BPT_PATTERN_JAR"
export BPT_PATTERN_SHA
BPT_PATTERN_SHA=$(<"$scratch/digest")
[[ $BPT_PATTERN_SHA =~ ^[a-f0-9]{64}$ ]]
chmod a-w "$BPT_PATTERN_JAR"

phase=isolated-launcher
for lane in warm native; do
    run_log "$scratch/$lane-prepare.log" "${probe[@]}" launcher "$scratch/ordinary" "$BPT_PATTERN_HARNESS" "$scratch/$lane"
    mkdir -m 700 "$scratch/$lane-home"
    test ! -e "$scratch/$lane/src"
done
vars(){
    export BPT_PATTERN_RESOURCE="$scratch/$1-resources" BPT_PATTERN_XML="$scratch/$1.xml" BPT_PATTERN_RECEIPT="$scratch/$1.receipt"
    [[ ! -e $BPT_PATTERN_XML && ! -e $BPT_PATTERN_RECEIPT && ! -e $scratch/$1/.gradle ]]
}

phase=dependency-warmup-no-game
vars warm
run_log "$scratch/warm.log" env HOME="$scratch/warm-home" BPT_PATTERN_WARM=true timeout -k 10s 5m \
    "$gradle_bin" "${args[@]}" -p "$scratch/warm" -I "$BPT_PATTERN_HARNESS/oracle.gradle" runGameTest
grep -Fxq 'PATTERN-GATE warmup-only' "$scratch/warm.log"
[[ ! -e $BPT_PATTERN_XML && ! -e $BPT_PATTERN_RECEIPT ]]

phase=offline-exact-ordinary-recipes
vars native
run_log "$scratch/native.log" env HOME="$scratch/native-home" BPT_PATTERN_WARM=false timeout -k 10s 5m \
    "$gradle_bin" --offline "${args[@]}" -p "$scratch/native" -I "$BPT_PATTERN_HARNESS/oracle.gradle" runGameTest

phase=verify-native-receipts
[[ $(sha256sum "$BPT_PATTERN_JAR" | cut -d ' ' -f1) = "$BPT_PATTERN_SHA" ]]
diff -qr "$scratch/original/src" "$scratch/ordinary/src" >/dev/null
for n in build.gradle settings.gradle; do cmp -s "$scratch/original/$n" "$scratch/ordinary/$n"; done
run_log "$scratch/verified.json" "${probe[@]}" verify "$scratch/ordinary" "$BPT_PATTERN_JAR" "$BPT_PATTERN_XML" "$BPT_PATTERN_RECEIPT"
cat "$scratch/verified.json"
