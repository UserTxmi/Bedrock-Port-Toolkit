"""Normalize bounded Bedrock clips without a MoLang interpreter or controllers.

Poses and tracks use source bone names and Bedrock-local position (model units),
Euler rotation (degrees), and scale (multipliers). The renderer owns conversion
into its native coordinate system and application to the rest pose.
"""

from bisect import bisect_right
from math import isfinite
import re

from .animation_math import parse_wave, sample_wave


_CHANNEL_DEFAULTS = {"position": 0, "rotation": 0, "scale": 1}
_FORMAT_VERSIONS = ("1.8.0", "1.10.0")
_CLIP_ID = re.compile(r"animation\.[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*")
_FLOAT32_MAX = float.fromhex("0x1.fffffep127")
_TIMESTAMP = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _object(value, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected an object")
    return value


def _number(value, path):
    if isinstance(value, str):
        raise ValueError(f"{path}: MoLang expressions are unsupported")
    if type(value) not in (int, float) or not -_FLOAT32_MAX <= value <= _FLOAT32_MAX:
        raise ValueError(f"{path}: expected a finite number within float32 range")
    return float(value)


def _vector(value, path, channel, clocks):
    def component(value, path):
        if clocks is not None and isinstance(value, str):
            wave = parse_wave(value)
            if wave is not None:
                clocks.add(wave["clock"])
                return wave
        return _number(value, path)

    if isinstance(value, str) or (channel == "scale" and type(value) in (int, float)):
        scalar = component(value, path) if channel == "scale" else _number(value, path)
        return [scalar] * 3
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{path}: expected a numeric three-component vector")
    return [component(value, f"{path}[{axis}]") for axis, value in enumerate(value)]


def _track(value, path, channel, duration, clocks):
    if not isinstance(value, dict):
        return {"vector": _vector(value, path, channel, clocks)}
    if not value:
        raise ValueError(f"{path}: expected a nonempty timestamp channel")
    frames = {}
    for timestamp, frame in value.items():
        location = f"{path}[{timestamp}]"
        if not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp):
            raise ValueError(f"{location}: invalid keyframe timestamp")
        time = float(timestamp)
        if not 0 <= time <= _FLOAT32_MAX:
            raise ValueError(f"{location}: invalid keyframe timestamp")
        if duration is not None and time > duration:
            raise ValueError(f"{location}: keyframe exceeds animation_length")
        if time in frames:
            raise ValueError(f"{path}: duplicate numeric keyframe timestamp")
        if isinstance(frame, dict):
            for field in frame:
                if field not in {"pre", "post", "lerp_mode"}:
                    raise ValueError(f"{location}.{field}: unsupported keyframe field")
            if frame.get("lerp_mode", "linear") != "linear":
                raise ValueError(f"{location}.lerp_mode: only linear interpolation is supported")
            if "pre" not in frame and "post" not in frame:
                raise ValueError(f"{location}: keyframe requires pre or post")
            pre = _vector(frame["pre"], f"{location}.pre", channel, clocks) if "pre" in frame else None
            post = _vector(frame["post"], f"{location}.post", channel, clocks) if "post" in frame else pre
            pre = pre if pre is not None else post
        else:
            pre = post = _vector(frame, location, channel, clocks)
        frames[time] = {"time_seconds": time, "pre": pre.copy(), "post": post.copy()}
    return {"interpolation": "linear", "keyframes": [frames[time] for time in sorted(frames)]}


def parse_animations(document: dict, *, allow_time_expressions: bool = False) -> dict[str, dict]:
    """Return JSON-safe clips keyed by source ID, or raise a path-qualified ValueError.

    Each clip has duration_seconds, loop (false, true, or "hold_on_last_frame"),
    and bones. A bone's present channels each contain a constant vector or
    linear keyframes with time_seconds and incoming (pre) and outgoing (post)
    vectors. An omitted length is inferred from the last keyframe (or zero).
    The same bounded clip subset applies to 1.8.0, 1.10.0 and unversioned
    inputs. Clip IDs are dot-separated under animation.*. Consumers that can
    evaluate time expressions may opt in to tagged sinusoid components in
    vectors. Existing numeric-only consumers use the default.
    """
    _object(document, "animation document")
    if "animation_controllers" in document:
        raise ValueError("animation_controllers: controller playback is unsupported")
    for field in document:
        if field not in {"format_version", "animations"}:
            raise ValueError(f"{field}: unsupported animation document field")
    if document.get("format_version", _FORMAT_VERSIONS[0]) not in _FORMAT_VERSIONS:
        raise ValueError('format_version: expected "1.8.0" or "1.10.0"')
    clips = {}
    for clip_id, source in _object(document.get("animations"), "animations").items():
        if not isinstance(clip_id, str) or not _CLIP_ID.fullmatch(clip_id):
            raise ValueError("clip ID must be a nonempty animation.* identifier")
        _object(source, clip_id)
        for field in source:
            if field not in {"animation_length", "loop", "bones"}:
                raise ValueError(f"{clip_id}.{field}: custom timing, blending and events are unsupported")
        loop = source.get("loop", False)
        if isinstance(loop, str) and loop != "hold_on_last_frame":
            raise ValueError(f"{clip_id}.loop: MoLang expressions are unsupported")
        if type(loop) is not bool and loop != "hold_on_last_frame":
            raise ValueError(f'{clip_id}.loop: expected false, true, or "hold_on_last_frame"')
        duration = None
        if "animation_length" in source:
            duration = _number(source["animation_length"], f"{clip_id}.animation_length")
            if duration < 0:
                raise ValueError(f"{clip_id}.animation_length: expected nonnegative seconds")
        end = 0.0
        bones = {}
        clocks = set() if allow_time_expressions else None
        bones_path = f"{clip_id}.bones"
        for bone, channels in _object(source.get("bones", {}), bones_path).items():
            if not isinstance(bone, str) or not bone:
                raise ValueError(f"{bones_path}: expected a nonempty bone name")
            path = f"{bones_path}.{bone}"
            tracks = {}
            for channel, value in _object(channels, path).items():
                if channel not in _CHANNEL_DEFAULTS:
                    raise ValueError(f"{path}.{channel}: unsupported transform channel")
                track = _track(value, f"{path}.{channel}", channel, duration, clocks)
                if "keyframes" in track:
                    end = max(end, track["keyframes"][-1]["time_seconds"])
                tracks[channel] = track
            bones[bone] = tracks
        duration = end if duration is None else duration
        if clocks and "anim_time" in clocks and duration == 0:
            raise ValueError(f"{clip_id}: anim_time expressions require a positive animation duration")
        clips[clip_id] = {"duration_seconds": duration, "loop": loop, "bones": bones}
    return clips


def _sample_track(track, time, life_time_seconds):
    def vector(values):
        return [sample_wave(value, time, life_time_seconds) if isinstance(value, dict) else value for value in values]

    if "vector" in track:
        return vector(track["vector"])
    frames = track["keyframes"]
    index = bisect_right(frames, time, key=lambda frame: frame["time_seconds"])
    if index == 0:
        return vector(frames[0]["pre"])
    left = frames[index - 1]
    if index == len(frames) or time == left["time_seconds"]:
        return vector(left["post"])
    right = frames[index]
    weight = (time - left["time_seconds"]) / (right["time_seconds"] - left["time_seconds"])
    return [start + (end - start) * weight for start, end in zip(vector(left["post"]), vector(right["pre"]))]


def _finite_seconds(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def sample_pose(clip: dict, time_seconds: int | float, *, life_time_seconds: int | float | None = None) -> dict:
    """Sample a normalized clip in seconds, returning fresh local transform lists.

    Negative time samples the start. Positive-duration repeat clips wrap at the
    end; held clips clamp. Play-once clips contribute through the end boundary
    and return the neutral pose thereafter. Zero-duration clips sample time 0.
    Time expressions use this adjusted clip time or the independently supplied
    nonnegative entity age. Both linear endpoints use the current clocks.
    """
    if not _finite_seconds(time_seconds):
        raise ValueError("time_seconds: expected finite seconds")
    if life_time_seconds is not None and (not _finite_seconds(life_time_seconds) or life_time_seconds < 0):
        raise ValueError("life_time_seconds: expected finite nonnegative seconds")
    duration = clip["duration_seconds"]
    loop = clip["loop"]
    active = not (loop is False and duration > 0 and time_seconds > duration)
    time = max(0.0, float(time_seconds))
    time = time % duration if loop is True and duration else min(time, duration)
    return {
        bone: {channel: _sample_track(tracks[channel], time, life_time_seconds)
               if active and channel in tracks else [default] * 3
               for channel, default in _CHANNEL_DEFAULTS.items()}
        for bone, tracks in clip["bones"].items()
    }
