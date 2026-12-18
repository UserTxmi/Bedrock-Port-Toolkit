#!/usr/bin/env bash
set -Eeuo pipefail
stage=ordinary-convert
# Phases are literals or one of the two pinned variants. Never emit raw logs,
# file paths, exception messages, caller environment or match contents.
phase() { printf 'age-hold-gate: %s %s\n' "$stage" "$1"; }
failed() { printf '::error::Ordinary Hinge age-hold gate failed at %s (exit %d).\n' "$stage" "$1"; }
trap 'rc=$?; failed "$rc"; exit "$rc"' ERR
phase started
harness="$PWD/validation_ordinary_hold"
scratch=$(mktemp -d "$RUNNER_TEMP/ordinary-entity-age-hold.XXXXXX")
export GRADLE_USER_HOME="$scratch/gradle"
unset GRADLE_RO_DEP_CACHE JAVA_OPTS CLASSPATH GRADLE_OPTS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS
for key in "${!ORG_GRADLE_PROJECT_@}"; do unset "$key"; done
gradle_bin=$(type -P gradle)

# Report only fixed labels. Multiple matches are useful when wrappers describe
# consequences as well as a cause; they are signals, not a diagnosed root cause.
signal() {
    if LC_ALL=C grep -Eqi -- "$2" "$log"; then
        printf 'age-hold-gate: %s signal=%s\n' "$stage" "$1"
        found=true
    fi
}
logged_failure() {
    local rc=$1 log=$2 found=false
    case $rc in
        124) printf 'age-hold-gate: %s signal=timeout\n' "$stage"; found=true ;;
        126|127) printf 'age-hold-gate: %s signal=command-unavailable\n' "$stage"; found=true ;;
        137) printf 'age-hold-gate: %s signal=sigkill-or-timeout-escalation\n' "$stage"; found=true ;;
    esac
    signal display '(xvfb-run: error|xauth: .*error|xvfb failed to start|couldn.t open x11 display|glfw error|no display name)'
    signal repository '(could not resolve|could not (find|download|fetch)|unable to download|unknownhostexception|sslhandshakeexception|checksum verification failed)'
    signal gradle-configuration '(failed to apply plugin|problem occurred evaluating|could not (create|determine|find method)|evaluationexception)'
    signal gradle-daemon '(gradle build daemon disappeared|daemondisappearedexception|outofmemoryerror|could not reserve enough space)'
    signal socket-or-port '(socketexception|bindexception|failed to bind|unable to start the minecraft server)'
    signal java-compile '(compilation failed|:compile(java|entityprobejava) failed|unsupported class file major version)'
    signal warm-launch-skip 'Dependency warmup only; skipping application launch for runClient'
    signal client-task-executed '^> Task :runClient( +FAILED)?[[:space:]]*$'
    signal minecraft-loader 'Loading Minecraft 26[.]3 with Fabric Loader'
    signal observer-mixin '(mixinapplyerror|invalidmixin|injection failure|mixintransformererror)'
    signal native-test-timeout '(condition was not met within|condition not met after|test timed out|timeout exception|timeoutexception)'
    signal foreground-baseline 'Unclean framebuffer control'
    signal visible-markers 'missing expected visible markers'
    signal framebuffer-capture 'Invalid framebuffer capture'
    signal pose-windows 'Missing age samples'
    signal original-renderer '(Expected original Hinge entity registry ID|Unexpected entity draw|Hinge draw did not use ordinary converted texture|Ordinary Hinge produced no visible|Missing loaded texture)'
    signal observer-io '(UncheckedIOException|FileAlreadyExistsException)'
    signal minecraft-crash '(this crash report has been saved|minecraft crash report|the game crashed)'
    signal oracle-source '(paired inputs differ|wrong selected authored client binding|wrong source geometry or texture|wrong linked active clip|clip policy|hold/loop clip differs)'
    signal oracle-artifact '(missing or duplicated ordinary packed class/resource|native oracle classes leaked|production jar contents differed)'
    signal oracle-motion-or-pose '(wrong ordinary route|missing distinct age window|native pose differs|no observed first-loop progression|native hold drifted|loop control failed|did not bracket)'
    signal oracle-framebuffer '(bad native background control|entity did not visibly draw|missing valid native framebuffer observation)'
    if ! "$found"; then
        if [[ -s "$log" ]]; then printf 'age-hold-gate: %s signal=unclassified\n' "$stage"
        else printf 'age-hold-gate: %s signal=empty-log\n' "$stage"; fi
    fi
    failed "$rc"
    exit "$rc"
}

run_logged() {
    local log=$1
    shift
    if "$@" >"$log" 2>&1; then return 0
    else logged_failure "$?" "$log"; fi
}

run_logged "$scratch/fixture.log" python -B -m validation_ordinary_hold.check_hold build "$scratch/input"
for variant in hold loop; do
    if python -B -m bedrock_port convert "$scratch/input/$variant" "$scratch/$variant" \
            >"$scratch/$variant-conversion.json" 2>"$scratch/convert-$variant.log"; then
        :
    else
        logged_failure "$?" "$scratch/convert-$variant.log"
    fi
    test ! -e "$scratch/$variant/.bedrock-port-entity-preview"
    cp -a "$scratch/$variant" "$scratch/$variant-before"
    if python -B -m bedrock_port convert "$scratch/input/$variant" "$scratch/$variant" \
            >"$scratch/$variant-repeat.json" 2>"$scratch/repeat-$variant.log"; then
        :
    else
        logged_failure "$?" "$scratch/repeat-$variant.log"
    fi
    cmp -s "$scratch/$variant-conversion.json" "$scratch/$variant-repeat.json"
    diff -qr "$scratch/$variant-before" "$scratch/$variant" >/dev/null 2>&1
done
run_logged "$scratch/preflight.log" python -B -m validation_ordinary_hold.check_hold preflight "$scratch"
cmp -s "$scratch/hold/build.gradle" "$scratch/loop/build.gradle"
cmp -s "$scratch/hold/settings.gradle" "$scratch/loop/settings.gradle"
diff -qr "$scratch/hold/src/generated/main/java" "$scratch/loop/src/generated/main/java" >/dev/null 2>&1
cp -a "$scratch/hold" "$scratch/warm"
phase passed

stage=display
phase started
run_logged "$scratch/display-update.log" sudo apt-get -q update
run_logged "$scratch/display-install.log" sudo apt-get install -y --no-install-recommends \
    xvfb xauth libgl1-mesa-dri libglx-mesa0 mesa-vulkan-drivers
phase passed
export ENTITY_PROBE_ASSETS="$PWD/tests/entity_client_assets"
export BEHAVIOR_CLIENT_ASSETS="$harness/overlay"
export ENTITY_PROBE_ID="behavior_probe:hinge"
unset ENTITY_PROBE_PRISM
args=(--no-daemon --max-workers=2 --console=plain -Dorg.gradle.jvmargs=-Xmx1g
      -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false
      -Porg.gradle.java.installations.auto-detect=false -I "$ENTITY_PROBE_ASSETS/overlay.gradle"
      -I "$PWD/tests/behavior_probe_assets/client/overlay.gradle")

stage=dependency-warmup
phase started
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
if HOME="$scratch/warm-home" timeout 6m "$gradle_bin" "${args[@]}" -p "$scratch/warm" \
        -I "$scratch/warm-only.gradle" runClient >"$scratch/warm.log" 2>&1; then
    :
else
    logged_failure "$?" "$scratch/warm.log"
fi
grep -Fq 'Dependency warmup only; skipping application launch for runClient' "$scratch/warm.log"
test ! -e "$ENTITY_PROBE_REPORT"
phase passed

for variant in hold loop; do
    stage="offline-$variant-client"
    phase started
    project="$scratch/$variant"
    export ENTITY_PROBE_REPORT="$scratch/$variant-draws.json"
    [[ ! -e "$ENTITY_PROBE_REPORT" && ! -e "$project/.gradle" && ! -e "$project/probe-client" ]]
    mkdir -m 700 "$scratch/$variant-home" "$scratch/$variant-runtime"
    if HOME="$scratch/$variant-home" XDG_RUNTIME_DIR="$scratch/$variant-runtime" LIBGL_ALWAYS_SOFTWARE=1 \
            timeout 5m xvfb-run -a -s '-screen 0 1280x720x24' \
            "$gradle_bin" --offline "${args[@]}" -p "$project" jar runClient >"$scratch/$variant.log" 2>&1; then
        :
    else
        logged_failure "$?" "$scratch/$variant.log"
    fi
    phase passed
done

stage=authored-numeric-and-framebuffer
phase started
if python -B -m validation_ordinary_hold.check_hold check "$scratch" >"$scratch/verified.json" 2>"$scratch/oracle.log"; then
    cat "$scratch/verified.json"  # the exact verifier's fixed JSON receipt
else
    logged_failure "$?" "$scratch/oracle.log"
fi
phase passed
