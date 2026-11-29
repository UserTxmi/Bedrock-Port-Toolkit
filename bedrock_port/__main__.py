"""Local command-line entry point."""
import argparse
import json
import sys

from .planner import plan_addon
from .reader import InputError


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect a local Minecraft Bedrock add-on.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="inventory supported and unsupported content")
    inspect.add_argument("input", help="directory or ZIP-based Bedrock archive")
    args = parser.parse_args(argv)
    try:
        report = plan_addon(args.input).report()
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
