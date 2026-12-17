"""Synthetic framebuffer tests for the oracle; these are not native Minecraft captures."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _png
from tests.item_glint_probe import COUNT, HEADER, SIDE, check, prepare


BASE = (213, 100, 29)
WALL = (18, 18, 18)


def frame(kind, t):
    raw = bytearray(HEADER)
    for y in range(SIDE):
        for x in range(SIDE):
            color = WALL
            if 14 <= x < 50 and 14 <= y < 50 and kind != "empty":
                strength = 0
                if kind == "moving" and (x + y + 3 * t) % 18 < 7:
                    strength = 42
                elif kind == "paint":
                    strength = 50 if (x + y) % 18 < 7 else 0
                elif kind == "pulse":
                    strength = 12 + 11 * t
                color = (BASE[0] + strength // 3, BASE[1], BASE[2] + strength)
            if kind == "unstable" and y < 4:
                color = (70, 69, 63)
            raw.extend(color)
    return bytes(raw)


class ItemGlintPixelsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.frames = Path(tmp.name)
        (self.frames / "empty.ppm").write_bytes(frame("empty", 0))
        for label, effect in (("chip", "plain"), ("positive", "moving"),
                              ("removed", "plain"), ("bright", "moving")):
            self.replace(label, effect)

    def replace(self, label, effect):
        for t in range(COUNT):
            (self.frames / f"{label}-{t}.ppm").write_bytes(frame(effect, t + int(label == "bright")))

    def test_known_pattern_on_unenchanted_candidate_and_positive(self):
        metrics = check(self.frames)
        self.assertGreater(metrics["bright_lit_fraction"], .2)
        self.assertGreater(metrics["positive_contrast"], 50)

    def test_absent_candidate_glint_fails_while_positive_still_works(self):
        self.replace("bright", "plain")
        with self.assertRaisesRegex(ValueError, "candidate: no comparable"):
            check(self.frames)

    def test_static_painted_pattern_and_uniform_flash_are_not_glint(self):
        for kind in ("paint", "pulse"):
            with self.subTest(kind=kind):
                self.replace("bright", kind)
                with self.assertRaisesRegex(ValueError, "candidate: no comparable"):
                    check(self.frames)

    def test_unusable_positive_is_inconclusive_even_if_candidate_looks_right(self):
        self.replace("positive", "paint")
        with self.assertRaisesRegex(ValueError, "inconclusive: forced-positive"):
            check(self.frames)

    def test_component_removal_must_restore_the_ordinary_item(self):
        self.replace("removed", "moving")
        with self.assertRaisesRegex(ValueError, "inconclusive: removed control"):
            check(self.frames)

    def test_background_change_invalidates_measurement(self):
        self.replace("bright", "unstable")
        with self.assertRaisesRegex(ValueError, "inconclusive: camera or background"):
            check(self.frames)

    def test_no_chip_or_missing_sequence_does_not_pass(self):
        self.replace("chip", "empty")
        with self.assertRaisesRegex(ValueError, "inconclusive: no isolated"):
            check(self.frames)
        (self.frames / "positive-2.ppm").unlink()
        with self.assertRaises(FileNotFoundError):
            check(self.frames)

    def test_noncanonical_or_truncated_samples_are_rejected(self):
        # Incomplete and noncanonical byte sequences cannot be interpreted as a capture.
        for data in (b"", HEADER, frame("empty", 0) + b"garbage"):
            with self.subTest(size=len(data)):
                (self.frames / "empty.ppm").write_bytes(data)
                with self.assertRaisesRegex(ValueError, "invalid framebuffer crop"):
                    check(self.frames)


class ItemGlintPreparationTest(unittest.TestCase):
    def test_mismatched_textures_fail_before_copying_and_valid_input_is_not_modified(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, output = root / "source", root / "evidence"
            assets = source / "src/generated/main/resources/assets/pixelkiln"
            for sub in ("items", "models/item", "textures/item"):
                (assets / sub).mkdir(parents=True)
            for name in ("chip", "bright"):
                model = f"pixelkiln:item/{name}"
                (assets / f"items/{name}.json").write_text(json.dumps(
                    {"model": {"type": "minecraft:model", "model": model}}), encoding="utf-8")
                (assets / f"models/item/{name}.json").write_text(json.dumps(
                    {"parent": "minecraft:item/generated", "textures": {"layer0": model}}), encoding="utf-8")
            tex = assets / "textures/item"
            original = _png((215, 101, 29))
            (tex / "chip.png").write_bytes(original)
            (tex / "bright.png").write_bytes(_png((27, 102, 212)))
            for name in ("build.gradle", "settings.gradle"):
                (source / name).touch()
            with self.assertRaisesRegex(ValueError, "byte-identical"):
                prepare(source, output)
            self.assertFalse(output.exists())
            (tex / "bright.png").write_bytes(original)
            prepare(source, output)
            copied = output / "project" / tex.relative_to(source) / "bright.png"
            self.assertEqual(copied.read_bytes(), original)
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare(source, output)
            copied.write_bytes(b"test copy")
            self.assertEqual((tex / "bright.png").read_bytes(), original)
