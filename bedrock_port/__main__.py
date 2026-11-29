"""Local command-line entry point."""
import argparse
import json
import sys

from .generator import convert_addon
from .partial_export import CONSTRAINTS, export_structures
from .planner import plan_addon
from .reader import InputError


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect or convert a local Minecraft Bedrock add-on.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="inventory supported and unsupported content")
    inspect.add_argument("input", help="directory or ZIP-based Bedrock archive")
    convert = commands.add_parser("convert", help="generate a Fabric project from supported content")
    convert.add_argument("input", help="directory or ZIP-based Bedrock archive")
    convert.add_argument("output", help="separate directory for the generated project")
    export = commands.add_parser(
        "export-structures", help="export standalone Java structure NBT, not a Fabric project",
        description=" ".join(CONSTRAINTS),
    )
    export.add_argument("input", help="original directory or ZIP-based Bedrock archive")
    export.add_argument("output", help="new directory for standalone templates")
    for command in (inspect, convert, export):
        command.add_argument("--rotation", type=int, choices=(0, 90, 180, 270), default=0,
                             help="clockwise structure rotation in degrees (default: 0)")
    args = parser.parse_args(argv)
    try:
        plan = plan_addon(args.input, rotation=args.rotation)
        if args.command == "export-structures":
            report = export_structures(plan, args.input, args.output, rotation=args.rotation)
        elif args.command == "convert":
            report = convert_addon(plan, args.input, args.output)
        else:
            report = plan.report()
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
