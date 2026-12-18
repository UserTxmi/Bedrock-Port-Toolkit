# Binary texture alpha on a Java preview entity

Hinge and Prism check that opaque color marks appear but do not compare the inside of a face
against the background. This isolated test uses an original stationary pane. Its center is cyan
in RGB but has alpha zero; outer edges have the same cyan and alpha 255. Both sides use the same
UV. The production candidate texture is not modified. A separate control copy sets only the
center's alpha to 255. Its rendered silhouette locates the hole and the solid edges without
depending on absolute framebuffer coordinates. A distinct dark and light backdrop rule out a solid dark center disguised as a hole. The plate is centered at standing eye height. Frames without an entity before and after catch
background drift; the hole must match the background, while the candidate's edges and the
control's whole plate must render. This does not test partial translucency or Bedrock material parity.

In an authorized warmed Minecraft Java 26.3 runner, from the repository root:

```sh
set -eu
scratch=$(mktemp -d)
python -B -m tests.roadmap_alpha_assets.probe build "$scratch/input"
python -B -m bedrock_port generate-entity "$scratch/input" "$scratch/candidate" \
  --geometry geometry.alpha_probe --texture textures/entity/alpha.png
python -B -m tests.roadmap_alpha_assets.probe control "$scratch/candidate" "$scratch/opaque"
export BPT_ALPHA_ASSETS="$PWD/tests/roadmap_alpha_assets"
for variant in candidate opaque; do
  export BPT_ALPHA_FRAMES="$scratch/$variant-frames"
  LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s '-screen 0 1280x720x24' \
    gradle --offline --no-daemon --max-workers=2 --console=plain -p "$scratch/$variant" \
    -I "$BPT_ALPHA_ASSETS/overlay.gradle" -Dorg.gradle.jvmargs=-Xmx1g \
    -Pfabric.loom.disableObfuscation=true -Porg.gradle.java.installations.auto-download=false \
    -Porg.gradle.java.installations.auto-detect=false runClient
done
python -B -m tests.roadmap_alpha_assets.probe check "$scratch/candidate-frames" "$scratch/opaque-frames"
```

Keep the full PNGs and the small RGB samples in each dark/light subdirectory if diagnosing a native run. Compare both frames with
the same runner, client build and viewport. A malformed/empty/clipped result is inconclusive, not a
successful transparency check. To test rejection of an opacity regression, supply the opaque
capture again in place of the candidate; the checker must reject the filled center. The synthetic
Python controls and compilation alone are not native rendering evidence.

## Verified example

In [the isolated Java 26.3 run](https://github.com/UserTxmi/Bedrock-Port-Toolkit/actions/runs/50216019616),
two fresh clients rendered this fixture and its opaque control. On both the dark and
light backdrops the 100 sampled center pixels preserved the background; the opaque
control was rejected when substituted for the candidate. This result applies to fully
transparent pixels in this fixture, not to partial transparency or Bedrock rendering.
