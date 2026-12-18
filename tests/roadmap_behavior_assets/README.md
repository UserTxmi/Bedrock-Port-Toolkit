# Offhand use of an auto-linked item (Java server)

The established Moon Biscuit GameTest covers completion, cancellation and other food in the main hand. This extension retains those cases and adds two using the offhand, with three sticks in the main hand as an independent witness. Completing the 31-tick biscuit use must remove one biscuit, raise hunger from 8 to 13 and give the eater Speed III (amplifier 2) with visible particles. Cancelling after two ticks must do none of those things. The main-hand witness must be unchanged in both cases. This tests the supported auto-linked Java implementation, not Bedrock parity. It does not modify the generated mod.

From the repository root, using an authorized CI environment with the existing JDK 25, Gradle and the same warmed dependency cache as the standard GameTests:

```sh
set -eu
scratch=$(mktemp -d)
python -B -m tests.callback_probe build "$scratch/input"
python -B -m bedrock_port generate-mechanic "$scratch/input" "$scratch/candidate" \
  --item callback_probe:moon_biscuit --component callback_probe:after_biscuit
python -B -m tests.roadmap_behavior_assets.offhand prepare "$scratch/candidate" "$scratch/server"
export MECHANIC_PROBE_ASSETS="$scratch/server/overlay"
gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/server/project" \
  -I "$MECHANIC_PROBE_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
  -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
  -Porg.gradle.java.installations.auto-detect=false build runGameTest
python -B -m tests.roadmap_behavior_assets.offhand check "$scratch/server/results.xml"
```

Only the last two commands together verify all five native tests. Unittest, staging a project and compiling the Java observer do not count as runtime evidence. A useful mutation check is to make the callback run only for the main hand: the old three cases should pass and `offhand_completion` should fail. The XML checker also rejects a missing, skipped or failed negative control.
