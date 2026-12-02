"""Local command-line entry point."""
import argparse
import json
import sys
from time import perf_counter

from .capabilities import FAMILY_EXPORT_LIMITS, FAMILY_REPORT_LIMITS
from .entity_export import configure_export_commands, export_entities
from .family_report import FAMILIES
from .generator import convert_addon
from .inspect_summary import render_summary
from .partial_export import CONSTRAINTS, export_structures
from .planner import plan_addon
from .port_cli import configure_port_commands, port_report
from .reader import InputError


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect or convert a local Minecraft Bedrock add-on.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser(
        "inspect", help="inventory supported and unsupported content",
        usage="%(prog)s [-h] [--rotation {0,90,180,270}] input [--summary]",
        epilog="Unified inventory: %(prog)s input --unified [--details] [--family FAMILY]",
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
    inspect.set_defaults(rotation=None)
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
        "export-behaviors", help="export base and conditional postspawn behavior profiles, not a Fabric project",
        description="Export supported base and conditional postspawn profiles to JSON, not a Fabric project. "
                    "No runtime events, scripts, or automatic spawning are translated. "
                    "A fresh output directory is required; no runtime parity is implied.",
    )
    behavior.add_argument("input", help="directory or ZIP-based Bedrock archive with a behavior-pack manifest")
    behavior.add_argument("output", help="new directory for standalone JSON profiles")
    behavior.add_argument("--id", metavar="ID", help="exact custom namespace:name (default: all eligible declarations)")
    mob = commands.add_parser(
        "generate-mob", help="generate a native Fabric mob from a supported behavior profile",
        description="Generate one supported native mob, not a whole-addon conversion. "
                    "Resolves default geometry, texture, and one supported unconditional animation trigger from "
                    "the linked resource pack; without an animation trigger or --clip the model is static. "
                    "Conditional animation, controllers, nonempty groups and events, automatic spawning, "
                    "and unsupported behavior are rejected.",
    )
    mob.add_argument("input", help="directory or ZIP-based Bedrock archive with linked behavior and resource packs")
    mob.add_argument("output", help="new directory for the native Fabric project")
    mob.add_argument("--entity", required=True, metavar="ID", help="exact custom namespace:name")
    mob.add_argument("--geometry", metavar="ID", help="optional exact match to the client default geometry")
    mob.add_argument("--texture", metavar="RP_RELATIVE_PATH", help="optional exact match to the bound PNG path")
    mob.add_argument("--clip", metavar="ID", help="play a bound looping clip using native walk progress instead of source timing")
    scripts = commands.add_parser(
        "analyze-scripts", help="report script patterns and dependencies as JSON without executing code",
    )
    scripts.add_argument("input", help="directory or ZIP-based Bedrock archive")
    mechanic = commands.add_parser(
        "generate-mechanic", help="generate one evidenced native Fabric mechanic",
        description="Select one exact item/component binding. No whole-addon conversion or runtime verification. "
                    "Use --partial only to emit an isolated branch with reported external behavior still pending.",
        allow_abbrev=False,
    )
    mechanic.add_argument("input", help="directory or ZIP-based Bedrock archive")
    mechanic.add_argument("output", help="new directory for the native Fabric project")
    mechanic.add_argument("--item", required=True, metavar="ID", help="exact bound item identifier")
    mechanic.add_argument("--component", required=True, metavar="ID", help="exact custom component identifier")
    mechanic.add_argument("--partial", action="store_true", help="opt in to emitting only the isolated branch")
    callback = commands.add_parser(
        "export-callback", help="export a locally proven consumption body as Java source only",
        description="Export source and diagnostics for manual integration, not a Fabric mod or native eligibility. "
                    "No JavaScript is executed. A fresh output directory is required.",
        allow_abbrev=False,
    )
    callback.add_argument("input", help="original directory or ZIP-based Bedrock archive")
    callback.add_argument("output", help="new directory for Java source and provenance")
    callback.add_argument("--item", required=True, metavar="ID", help="exact item identifier in the original pack")
    callback.add_argument("--component", required=True, metavar="ID", help="exact direct custom component identifier")
    callback.add_argument("--source", metavar="PACK_RELATIVE_PATH:LINE",
                          help="exact pack-relative script path and registration start line when local uniqueness is unproved")
    for name, help_text in (
        ("plan-integration", "inspect an existing Fabric project and report a source-only integration plan"),
        ("stage-integration", "stage Java integration sources in a fresh directory outside the Fabric project"),
    ):
        integration = commands.add_parser(
            name, help=help_text, allow_abbrev=False,
            description=f"{help_text.capitalize()}. Does not modify the Fabric project, run Gradle, "
                        "execute scripts, or register items or events.",
        )
        integration.add_argument("input", help="original Bedrock directory or ZIP-based archive, not a Java export")
        integration.add_argument("fabric_project", help="existing Fabric project root")
        if name == "stage-integration":
            integration.add_argument("output", help="new staging directory disjoint from both inputs")
        integration.add_argument("--item", required=True, metavar="ID", help="exact item ID in the original pack")
        integration.add_argument("--component", required=True, metavar="ID", help="exact direct custom component ID")
        integration.add_argument("--source", metavar="PACK_RELATIVE_PATH:LINE",
                                 help="select the exact script and registration start line")
    configure_port_commands(commands, inspect)
    dossier = commands.add_parser(
        "family-report", help="show bounded source evidence for one family",
        description="Report declarations and proven static relationships without writing files. " + FAMILY_REPORT_LIMITS,
        allow_abbrev=False,
    )
    grouped = commands.add_parser(
        "export-family", help="stage reusable artifacts for the model family",
        description="Prepare grouped normalized geometry, not a Fabric project. " + FAMILY_EXPORT_LIMITS,
        allow_abbrev=False,
    )
    for command in (dossier, grouped):
        command.add_argument("input", help="directory or ZIP-based Bedrock archive")
        command.add_argument("--id", action="append", default=[], metavar="ID",
                             help="select an exact source identifier (repeatable; default: all family rows)")
    dossier.add_argument("--family", required=True, metavar="FAMILY",
                        help="source family: " + ", ".join(FAMILIES))
    grouped.add_argument("output", help="new directory for artifacts and their manifest")
    grouped.add_argument("--family", required=True, metavar="model", help="only model is supported")
    args = parser.parse_args(argv)
    if args.command == "inspect":
        if args.unified and (args.summary or args.rotation is not None):
            inspect.error("--unified cannot be used with --summary or --rotation")
        if not args.unified and (args.details or args.family is not None):
            inspect.error("--details and --family require --unified")
        if args.rotation is None:
            args.rotation = 0
    try:
        if args.command in ("capabilities", "plan-port", "compare-project") or (
            args.command == "inspect" and args.unified
        ):
            report = port_report(args)
        elif args.command == "family-report":
            from .family_report import family_report

            report = family_report(args.input, args.family, args.id)
        elif args.command == "export-family":
            from .family_export import export_family

            report = export_family(args.input, args.output, args.family, args.id)
        elif args.command == "analyze-scripts":
            from .script_report import inspect_script_pack

            report = inspect_script_pack(args.input)
        elif args.command == "export-callback":
            from .script_callback import export_callback

            report = export_callback(args.input, args.output, args.item, args.component, args.source)
        elif args.command in ("plan-integration", "stage-integration"):
            from .fabric_integration import integrate_callback

            report = integrate_callback(args.input, args.fabric_project, args.item, args.component,
                                        args.source, output=getattr(args, "output", None))
        elif args.command == "generate-mechanic":
            from .script_native import generate_mechanic

            try:
                report = generate_mechanic(args.input, args.output, args.item, args.component, args.partial)
            except ValueError as exc:
                raise InputError(str(exc)) from exc
        elif args.command == "generate-mob":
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
