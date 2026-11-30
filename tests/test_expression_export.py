"""Standalone expression exports through the public CLI, with synthetic pack data."""
from hashlib import sha256
import json

from tests.fixtures import _bytes, _pack, _uuid
from tests.test_entity_export import ExportFixture


class ExpressionExportTests(ExportFixture):
    def test_default_exports_descriptors_and_samples_independent_clocks(self):
        path = "animations/wave.json"
        doc = {"format_version": "1.10.0", "animations": {"animation.wave": {
            "animation_length": 2, "loop": True, "bones": {"root": {
                "rotation": ["1 - math.sin(q.anim_time * 90) * 2", 0, 0],
                "position": {"0": ["math.cos(query.life_time * 90) * 4", 0, 0], "2": [4, 0, 0]},
            }},
        }, "animation.sibling": {}, "animation.bad": {"bones": {"root": {
            "rotation": ["math.sin(q.anim_time) + math.cos(q.anim_time)", 0, 0],
        }}}}}
        self.resources[path] = doc
        self.archive()
        provenance = {"source": f"Art.mcpack!{path}", "pack_uuid": _uuid(102),
                      "source_sha256": sha256(_bytes(doc)).hexdigest()}
        report = self.cli("export-animations", "--sample", -1, "--sample", 1, "--sample", 2, "--sample", 3)
        self.assertEqual(report, {"mode": "animations_only", "status": "partial", "whole_addon": "not_converted",
                                  "parity": "not_verified", "requested": [], "unmatched": [],
                                  "selected": [dict(provenance, id=name, entry=f"animations.{name}", output=f"{name}.json")
                                               for name in ("animation.sibling", "animation.wave")],
                                  "rejected": [dict(provenance, id="animation.bad", entry="animations.animation.bad",
                                                    reason="animation.bad.bones.root.rotation[0]: "
                                                           "MoLang expressions are unsupported")]})
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"animation.wave.json", "animation.sibling.json"})
        asset = json.loads(files["animation.wave.json"])
        self.assertEqual(asset["id"], "animation.wave")
        self.assertEqual(asset["units"], {"axes": "Bedrock local space", "position": "model pixels (16 per block)",
                                          "rotation": "degrees", "scale": "multiplier", "time": "seconds"})
        rotation = {"op": "sin", "clock": "anim_time", "frequency": 90, "phase": 0, "amplitude": -2, "offset": 1}
        position = {"op": "cos", "clock": "life_time", "frequency": 90, "phase": 0, "amplitude": 4, "offset": 0}
        self.assertEqual(asset["data"], {"duration_seconds": 2, "loop": True, "bones": {"root": {
            "rotation": {"vector": [rotation, 0, 0]},
            "position": {"interpolation": "linear", "keyframes": [
                {"time_seconds": 0, "pre": [position, 0, 0], "post": [position, 0, 0]},
                {"time_seconds": 2, "pre": [4, 0, 0], "post": [4, 0, 0]},
            ]},
        }}})
        samples = asset.pop("samples")
        self.assertEqual([sample["time_seconds"] for sample in samples], [-1, 1, 2, 3])
        for sample, x, angle in zip(samples, (4, 2, -4, 2), (1, -1, 1, -1)):
            root = sample["pose"]["root"]
            self.assertAlmostEqual(root["position"][0], x)
            self.assertEqual(root["position"][1:], [0, 0])
            self.assertEqual(root["rotation"], [angle, 0, 0])
            self.assertEqual(root["scale"], [1, 1, 1])
        no_samples = self.root / "without-samples"
        selected = self.cli("export-animations", "--id", "animation.wave", output=no_samples)
        self.assertEqual(selected["selected"], report["selected"][1:])
        self.assertEqual(selected["rejected"], report["rejected"])
        self.assertEqual(json.loads((no_samples / "animation.wave.json").read_bytes()), asset)

    def test_lifetime_wave_needs_no_clip_duration_and_huge_sample_fails_cleanly(self):
        self.resources["animations/wave.json"] = {"animations": {"animation.wave": {"bones": {"root": {
            "scale": "1 + math.cos(q.life_time * 180) * 0.5",
        }}}}}
        self.directory()
        self.cli("export-animations", "--sample", "1e308",
                 error="life_time_seconds: expression angle exceeds finite range")
        self.cli("export-animations", "--sample", 0, "--sample", 1)
        asset = json.loads((self.output / "animation.wave.json").read_bytes())
        self.assertEqual(asset["data"]["duration_seconds"], 0)
        self.assertEqual([sample["pose"]["root"]["scale"] for sample in asset["samples"]],
                         [[1.5, 1.5, 1.5], [0.5, 0.5, 0.5]])
        self.cli("export-animations", "--sample", 0, error="structure export requires a new output directory")

    def test_unsupported_expressions_and_casefold_collisions_create_no_artifacts(self):
        self.resources["animations/mixed.json"] = {"animations": {
            "animation.Clash": {"bones": {"root": {"scale": "math.sin(q.life_time)"}}},
            "animation.no_length": {"bones": {"root": {"scale": "math.sin(q.anim_time)"}}},
            "animation.query": {"bones": {"root": {"scale": "math.sin(q.body_y_rotation)"}}},
            "animation.descriptor": {"bones": {"root": {"rotation": [{"op": "sin", "clock": "life_time"}, 0, 0]}}},
            "animation.dynamic": {"loop": "math.cos(q.life_time)"},
        }}
        _, other = _pack("other", "Other", 200, extra=False)
        other["animations/clash.json"] = {"animations": {"animation.clash": {}}}
        self.archive(Other=other)
        report = self.cli("export-animations", "--sample", 1)
        self.assertEqual((report["status"], report["selected"], report["unmatched"], self.output.exists()),
                         ("no_artifacts", [], [], False))
        self.assertEqual({row["id"]: row["reason"] for row in report["rejected"]}, {
            "animation.Clash": "conflicting export identifier",
            "animation.clash": "conflicting export identifier",
            "animation.no_length": "animation.no_length: anim_time expressions require a positive animation duration",
            "animation.query": "animation.query.bones.root.scale: MoLang expressions are unsupported",
            "animation.descriptor": "animation.descriptor.bones.root.rotation[0]: "
                                    "expected a finite number within float32 range",
            "animation.dynamic": "animation.dynamic.loop: MoLang expressions are unsupported",
        })
