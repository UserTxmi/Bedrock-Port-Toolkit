"""Build the matched Hinge age-playback packs or check native client draw evidence."""
import argparse
import json
from pathlib import Path
import shutil
import sys

from tests.behavior_probe import _json, build as build_hinge


_ASSETS = Path(__file__).resolve().with_name("auto_mob_assets")
_CLIENT = "rp/entity/hinge.entity.json"


def build(output):
    if output.exists() or output.is_symlink():
        raise ValueError("destination already exists")
    animated = output / "animated"
    build_hinge(animated)
    shutil.copy2(_ASSETS / "age.animation.json", animated / "rp/animations")
    client = json.loads((animated / _CLIENT).read_bytes())
    description = client["minecraft:client_entity"]["description"]
    description["animations"]["idle_age"] = "animation.hinge_probe.age"
    _json(animated / _CLIENT, client)
    shutil.copytree(animated, output / "static")
    description["scripts"] = {"animate": ["idle_age"]}
    _json(animated / _CLIENT, client)


def _check_draws(path, mode):
    try:
        draws = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError(f"{mode}: missing or invalid draw evidence") from error
    if not isinstance(draws, list) or len(draws) != 3:
        raise ValueError(f"{mode}: expected three draw samples")
    for draw, (low, high) in zip(draws, ((4, 9), (12, 18), (26, 34))):
        age = draw.get("age") if isinstance(draw, dict) else None
        if type(age) not in (int, float) or not low <= age < high:
            raise ValueError(f"{mode}: unexpected draw age")
        if any(type(draw.get(key)) not in (int, float) or draw[key] != 0 for key in ("speed", "walk")):
            raise ValueError(f"{mode}: draw was not at rest")
        # Hand-authored stem pivot (1,8,0), basis (-x,-y,z), linear 20-tick loop.
        phase = (age % 20) / 20 if mode == "animated" else 0
        expected = (-1 - 8 * phase, -8 + 4 * phase, -2 * phase)
        if not all(type(draw.get(key)) in (int, float) and abs(draw[key] - value) <= 0.002
                   for key, value in zip("xyz", expected)):
            raise ValueError(f"{mode}: pose differs at age {age}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("build", help="write animated and static original BP/RP pairs into a new directory").add_argument(
        "output", type=Path)
    checker = modes.add_parser("check", help="check matched native draw reports without launching Minecraft")
    checker.add_argument("animated", type=Path)
    checker.add_argument("static", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.output)
        else:
            _check_draws(args.animated, "animated")
            _check_draws(args.static, "static")
            print("auto mob probe: three entity-age poses and three static controls verified")
    except (OSError, ValueError) as error:
        print(f"auto mob probe: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
