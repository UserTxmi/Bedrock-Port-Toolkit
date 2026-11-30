"""Render a compact terminal view of the effective inspection report."""
from collections import Counter, defaultdict


def _label(value):
    # Manifest names and diagnostics can contain terminal controls or very long text.
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in value[:120]) + (
        "..." if len(value) > 120 else ""
    )


def render_summary(report, duration):
    totals = report["compatibility_totals"]
    total = sum(totals.values())
    coverage = totals["automatic"] / total if total else 0
    categories = defaultdict(Counter)
    reasons = Counter()
    for entry in report["entries"]:
        categories[entry["type"]][entry["compatibility"]] += 1
        if "reason" in entry:
            reasons[entry["reason"]] += 1

    packs = report["packs"]
    lines = ["Inspect summary (conversion planning only; no output generated or gameplay verified)",
             f"Packs ({len(packs)}):"]
    for pack in packs[:10]:
        version = pack["version"]
        if not isinstance(version, str):
            version = ".".join(map(str, version))
        lines.append(f"  {_label(pack['name'])} v{_label(version)} ({pack['type']})")
    if len(packs) > 10:
        lines.append(f"  ({len(packs) - 10} more packs)")
    lines.extend([
        f"Total analyzed entries: {total}",
        f"Automatic: {totals['automatic']}", f"Manual: {totals['manual']}",
        f"Unsupported: {totals['unsupported']}", f"Automatic conversion coverage: {coverage:.1%}", "",
        "By content category (automatic / manual / unsupported):",
    ])
    ranked = sorted(categories.items(), key=lambda pair: (-sum(pair[1].values()), pair[0]))
    shown = [(_label(kind), counts) for kind, counts in ranked[:10]]
    if rest := ranked[10:]:
        other = Counter()
        for _, counts in rest:
            other.update(counts)
        shown.append((f"Other ({len(rest)} categories)", other))
    lines.extend([f"  {kind}: {counts['automatic']} / {counts['manual']} / {counts['unsupported']}"
                  for kind, counts in shown] or ["  None"])

    lines.extend(["", "Top reported reasons:"])
    ranked_reasons = sorted(reasons.items(), key=lambda pair: (-pair[1], pair[0]))
    lines.extend([f"  {count} x {_label(reason)}" for reason, count in ranked_reasons[:5]] or ["  None"])
    if len(reasons) > 5:
        lines.append(f"  ({len(reasons) - 5} more distinct reasons)")
    lines.append(f"Analysis duration: {duration:.3f} s")
    return "\n".join(lines)
