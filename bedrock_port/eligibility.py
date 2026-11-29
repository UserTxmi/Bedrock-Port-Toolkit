"""Report-only eligibility with known Script API manifest blockers factored out."""


_SCRIPT_ISSUES = {"unsupported manifest module: script"} | {
    f"unsupported module dependency: @minecraft/{module}" for module in (
        "common", "debug-utilities", "diagnostics", "server", "server-admin", "server-editor", "server-gametest",
        "server-net", "server-ui",
    )
}
STATUSES = ("eligible", "partial", "manual", "unsupported")


def script_blockers(packs, visible):
    """Keep the source pack of each blocker, including blockers inherited via UUID links."""
    direct = {pack.uuid: blockers for pack in packs
              if (blockers := tuple((pack.uuid, reason) for reason in dict.fromkeys(pack.issues)
                                    if reason in _SCRIPT_ISSUES))}
    if not direct:
        return {}
    return {uuid: blockers for uuid, linked in visible.items()
            if (blockers := tuple(blocker for pack in linked for blocker in direct.get(pack.uuid, ())))}


def declarative_issues(issues, blockers):
    """Preserve every other issue, notably unresolved UUIDs and unsupported modules."""
    return {uuid: tuple(reason for reason in reasons if reason not in _SCRIPT_ISSUES) if uuid in blockers else reasons
            for uuid, reasons in issues.items()}


def individual_report(entry):
    if entry.reason is None:
        status = "partial" if entry.manual else "eligible"
    else:
        status = entry.compatibility
    report = {"basis": "declarative_only", "status": status}
    if entry.reason is not None:
        report["reason"] = entry.reason
    elif limitations := entry.report().get("limitations"):
        report["limitations"] = limitations
    return report


def pack_report(blockers):
    return {"status": "blocked", "script_blockers": [{"pack_uuid": uuid, "reason": reason}
                                                      for uuid, reason in blockers],
            "script_side_effects": "unknown", "parity": "not_verified"}
