"""The data-only sinusoid subset of MoLang transform components."""

from math import cos, isfinite, radians, sin
import re


_FLOAT32_MAX = float.fromhex("0x1.fffffep127")
_UNSIGNED = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?"
_SIGNED = rf"[+-]?{_UNSIGNED}"
# [offset +/-] [unary +/-] math.sin|cos(query.clock [* n [* n]] [+/- n]) [* n]
_WAVE = re.compile(
    rf"\s*(?:(?P<offset>{_SIGNED})\s*(?P<combine>[+-])\s*)?"
    rf"(?P<sign>[+-])?\s*math\.(?P<op>sin|cos)\s*\(\s*(?:query|q)\."
    rf"(?P<clock>anim_time|life_time)\s*"
    rf"(?:\*\s*(?P<first>{_SIGNED})\s*(?:\*\s*(?P<second>{_SIGNED})\s*)?)?"
    rf"(?:(?P<phase_sign>[+-])\s*(?P<phase>{_UNSIGNED})\s*)?\)\s*"
    rf"(?:\*\s*(?P<amplitude>{_SIGNED})\s*)?",
    re.IGNORECASE | re.ASCII,
)


def parse_wave(value):
    """Return a canonical sinusoid or None for anything outside the subset."""
    match = _WAVE.fullmatch(value) if len(value) <= 160 else None
    if match is None:
        return None
    offset, first, second, phase, amplitude = (
        float(match[name] or default) for name, default in
        (("offset", 0), ("first", 1), ("second", 1), ("phase", 0), ("amplitude", 1))
    )
    frequency = first * second
    if (not all(-_FLOAT32_MAX <= x <= _FLOAT32_MAX for x in (first, second, frequency, phase))
            or not abs(offset) + abs(amplitude) <= _FLOAT32_MAX):
        return None
    if match["phase_sign"] == "-":
        phase = -phase
    if (match["combine"] == "-") != (match["sign"] == "-"):
        amplitude = -amplitude
    return {"op": match["op"].lower(), "clock": match["clock"].lower(), "frequency": frequency,
            "phase": phase, "amplitude": amplitude, "offset": offset}


def sample_wave(wave, animation_seconds, life_time_seconds):
    """Evaluate a normalized descriptor using its declared clock and degrees."""
    if wave["clock"] == "anim_time":
        seconds = animation_seconds
    else:
        seconds = life_time_seconds
        if seconds is None:
            raise ValueError("life_time_seconds: expected finite nonnegative seconds")
    angle = seconds * wave["frequency"] + wave["phase"]
    if not isfinite(angle):
        raise ValueError("life_time_seconds: expression angle exceeds finite range")
    operation = sin if wave["op"] == "sin" else cos
    return wave["offset"] + operation(radians(angle)) * wave["amplitude"]
