"""Local command reference, indexed without opening an add-on or Fabric project."""

from . import family_report, port_inventory, port_relations, port_schedule
from .reader import InputError


INPUT_LIMITS = "Bedrock reader: 65,536 entries, 16 MiB per member, 128 MiB total; one nested .mcpack level."
SCHEDULE_LIMITS = (f"Scheduler: {port_schedule._MAX_NODES:,} nodes or host observations; "
                   f"{port_schedule._MAX_EDGES:,} edges. Impact is potential reach, not effort or duration: "
                   f"{port_schedule._IMPACT_PER_NODE:,} edge visits per traversal and "
                   f"{port_schedule._IMPACT_TOTAL:,} total; inexact counts are lower bounds. "
                   "Only proven required implementation edges constrain ordering. The plan does not guarantee "
                   "optimality, validate gameplay or execute work.")
HOST_LIMITS = ("Static Fabric metadata, conventional src and src/generated/main, literal item/block/entity "
               "registrations and typed resource paths only. 16,384 entries, 1 MiB per read file, 32 MiB total. "
               "No Gradle, runtime or fidelity checks; an unobserved asset is not necessarily absent.")
INVENTORY_LIMITS = (f"Inventory: {port_inventory._MAX_NODES:,} source nodes and "
                    f"{port_relations._MAX_RELATIONS:,} relationships (including unresolved requirements). "
                    "Static source evidence only. Compatibility is not verified parity; uncertain links and "
                    "unsupported content may need manual investigation.")
_VIEW = "[--details] [--family FAMILY]"
_ROTATION = "[--rotation {0,90,180,270}]"
_BINDING = "--item ID --component ID"
_SOURCE = "[--source PACK_RELATIVE_PATH:LINE]"
_EXPORT_LIMITS = "4,096 candidates and requested IDs; 16 MiB total normalized JSON; requires a fresh output directory."

FAMILY_REPORT_LIMITS = (f"{INPUT_LIMITS} {INVENTORY_LIMITS} At most {family_report._MAX_IDS} ID selectors "
                        f"(512 characters each) and {family_report._MAX_FACT_BYTES // (1024 * 1024)} MiB of facts. "
                        "No match returns an empty primary selection, not proof of absence.")
FAMILY_EXPORT_LIMITS = (f"{INPUT_LIMITS} {_EXPORT_LIMITS} Standalone model geometry only; output must be outside "
                        "the input and Fabric projects. No integration, runtime validation or parity.")

# Full parameter spellings, not argparse's optional abbreviations. Command help
# remains the complete reference for per-format and per-feature restrictions.
_COMMANDS = {
    "capabilities": ("discovery", ["capabilities [--family FAMILY]"],
                     "Local command reference; does not inspect an input or host."),
    "inspect": ("inventory", [f"inspect INPUT [--summary] {_ROTATION}", f"inspect INPUT --unified {_VIEW}"],
                INPUT_LIMITS + " " + INVENTORY_LIMITS),
    "family-report": ("families", ["family-report INPUT --family FAMILY [--id ID ...]"], FAMILY_REPORT_LIMITS),
    "export-family": ("families", ["export-family INPUT OUTPUT --family model [--id ID ...]"], FAMILY_EXPORT_LIMITS),
    "plan-port": ("planning", [f"plan-port INPUT [--project HOST] [--priority {{impact,family,lexical}}] {_VIEW}"],
                  INPUT_LIMITS + " " + INVENTORY_LIMITS + " " + SCHEDULE_LIMITS + " " + HOST_LIMITS),
    "compare-project": ("integration", [f"compare-project INPUT HOST {_VIEW}"],
                        INPUT_LIMITS + " " + INVENTORY_LIMITS + " " + HOST_LIMITS),
    "convert": ("conversion", [f"convert INPUT OUTPUT {_ROTATION}"],
                INPUT_LIMITS + " Only supported content is emitted; not a fidelity guarantee."),
    "export-structures": ("structures", [f"export-structures INPUT OUTPUT {_ROTATION}"],
                          INPUT_LIMITS + " Standalone NBT for validated format-1 templates with recognized script "
                          "blockers; vanilla palettes only. No placement or gameplay."),
    "export-models": ("entities", ["export-models INPUT OUTPUT [--id ID ...]"],
                      INPUT_LIMITS + " " + _EXPORT_LIMITS + " Supported cuboids and single-axis planes, not meshes."),
    "export-animations": ("entities", ["export-animations INPUT OUTPUT [--id ID ...] [--sample SECONDS ...]"],
                          INPUT_LIMITS + " " + _EXPORT_LIMITS + " At most 32 finite sample times. No controller playback."),
    "generate-entity": ("entities", ["generate-entity INPUT OUTPUT --geometry ID --texture RP_RELATIVE_PATH [--clip ID]"],
                        INPUT_LIMITS + " Native preview for one supported geometry, not client validation."),
    "export-behaviors": ("entities", ["export-behaviors INPUT OUTPUT [--id ID]"],
                         INPUT_LIMITS + " Base and supported conditional postspawn profiles only; no runtime events."),
    "generate-mob": ("entities", ["generate-mob INPUT OUTPUT --entity ID [--geometry ID] "
                                   "[--texture RP_RELATIVE_PATH] [--clip ID]"],
                     INPUT_LIMITS + " One supported mob; no automatic spawning or conditional animation."),
    "analyze-scripts": ("scripts", ["analyze-scripts INPUT"],
                        INPUT_LIMITS + " Static evidence only; up to 256 modules, 2 MiB and 393,216 tokens per pack."),
    "generate-mechanic": ("scripts", [f"generate-mechanic INPUT OUTPUT {_BINDING} [--partial]"],
                          INPUT_LIMITS + " One evidenced binding; --partial leaves external behavior pending."),
    "export-callback": ("scripts", [f"export-callback INPUT OUTPUT {_BINDING} {_SOURCE}"],
                        INPUT_LIMITS + " Proven consumption body as Java source only; fresh output required."),
    "plan-integration": ("integration", [f"plan-integration INPUT HOST {_BINDING} {_SOURCE}"],
                         INPUT_LIMITS + " Source-only single-binding plan; does not edit the host or run Gradle."),
    "stage-integration": ("integration", [f"stage-integration INPUT HOST OUTPUT {_BINDING} {_SOURCE}"],
                          INPUT_LIMITS + " Single binding; fresh staging outside both inputs; leaves the host untouched."),
}


def capability_report(family):
    commands, families = {}, {}
    for name, (group, syntax, limits) in sorted(_COMMANDS.items()):
        if family is None or family == group:
            families.setdefault(group, []).append(name)
            commands[name] = {"family": group, "syntax": syntax, "limits": limits}
    if family is not None and not families:
        raise InputError(f"unknown capability family: {family!r}")
    return {"families": families, "commands": commands, "command_help": "python -m bedrock_port COMMAND --help"}
