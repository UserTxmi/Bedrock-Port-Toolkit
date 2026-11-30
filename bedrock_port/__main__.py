"""Local command-line entry point."""
import argparse
import json
import sys
from time import perf_counter

from .entity_export import configure_export_commands, export_entities
from .generator import convert_addon
from .inspect_summary import render_summary
from .partial_export import CONSTRAINTS, export_structures
from .planner import plan_addon
from .reader import InputError


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect or convert a local Minecraft Bedrock add-on.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser(
        "inspect", help="inventory supported and unsupported content",
        usage="%(prog)s [-h] [--rotation {0,90,180,270}] input [--summary]",
    )
    inspect.add_argument("input", help="directory or ZIP-based Bedrock archive")
    inspect.add_argument("--summary", action="store_true",
                         help="show a concise compatibility summary (default: full JSON report)")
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
    configure_export_commands(commands)
    native = commands.add_parser("generate-entity", help="generate an opt-in native Fabric entity preview",
                                 description="Generate a native Fabric preview for one resource-pack geometry, "
                                             "not a whole-addon conversion or client validation.")
    native.add_argument("input", help="directory or ZIP-based Bedrock archive with a resource-pack manifest")
    native.add_argument("output", help="new directory for the Fabric preview project")
    native.add_argument("--geometry", required=True, metavar="ID", help="exact supported geometry identifier")
    native.add_argument("--texture", required=True, metavar="RP_RELATIVE_PATH", help="pack-relative texture path")
    native.add_argument("--clip", metavar="ID",
                        help="optional animation clip identifier (numeric tracks or supported MoLang waves)")
    behavior = commands.add_parser(
        "export-behaviors", help="export independent base behavior profiles, not a Fabric project",
        description="Export supported base physics and goal pieces to JSON, not a Fabric project. "
                    "Scripts, groups, events, and automatic spawning are not converted. "
                    "A fresh output directory is required; no runtime parity is implied.",
    )
    behavior.add_argument("input", help="directory or ZIP-based Bedrock archive with a behavior-pack manifest")
    behavior.add_argument("output", help="new directory for standalone JSON profiles")
    behavior.add_argument("--id", metavar="ID", help="exact custom namespace:name (default: all eligible declarations)")
    mob = commands.add_parser(
        "generate-mob", help="generate a native Fabric mob from a supported behavior profile",
        description="Generate one supported native mob, not a whole-addon conversion. "
                    "Requires an exact linked resource pack and matching client entity bindings. "
                    "Scripts, groups, events, automatic spawning, and unsupported behavior are rejected.",
    )
    mob.add_argument("input", help="directory or ZIP-based Bedrock archive with linked behavior and resource packs")
    mob.add_argument("output", help="new directory for the native Fabric project")
    mob.add_argument("--entity", required=True, metavar="ID", help="exact custom namespace:name")
    mob.add_argument("--geometry", required=True, metavar="ID", help="exact geometry bound by the client entity")
    mob.add_argument("--texture", required=True, metavar="RP_RELATIVE_PATH", help="bound PNG path within the linked pack")
    mob.add_argument("--clip", metavar="ID", help="optional supported clip bound by the client entity")
    args = parser.parse_args(argv)
    try:
        if args.command == "generate-mob":
            from .behavior_native import generate_mob

            try:
                report = generate_mob(args.input, args.output, args.entity, args.geometry, args.texture,
                                      clip_id=args.clip)
            except ValueError as exc:
                raise InputError(str(exc)) from exc
        elif args.command == "export-behaviors":
            from .behavior_export import export_behaviors

            report = export_behaviors(args.input, args.output, args.id)
        elif args.command == "generate-entity":
            from .entity_native import generate

            report = generate(args.input, args.output, args.geometry, args.texture, clip_id=args.clip)
        elif args.command in ("export-models", "export-animations"):
            report = export_entities(args.input, args.output, models=args.command == "export-models",
                                     identifiers=args.id, samples=getattr(args, "sample", ()))
        else:
            summarize = args.command == "inspect" and args.summary
            if summarize:
                started = perf_counter()
            plan = plan_addon(args.input, rotation=args.rotation)
            if args.command == "export-structures":
                report = export_structures(plan, args.input, args.output, rotation=args.rotation)
            elif args.command == "convert":
                report = convert_addon(plan, args.input, args.output)
            else:
                report = plan.report()
                if summarize:
                    summary = render_summary(report, perf_counter() - started)
                    if encoding := sys.stdout.encoding:
                        summary = summary.encode(encoding, errors="backslashreplace").decode(encoding)
                    print(summary)
                    return 0
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
