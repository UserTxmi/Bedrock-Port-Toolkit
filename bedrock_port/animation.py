"""Normalize bounded numeric Bedrock clips, without running MoLang or controllers.

Poses and tracks use source bone names and Bedrock-local position (model units),
Euler rotation (degrees), and scale (multipliers). The renderer owns conversion
into its native coordinate system and application to the rest pose.
"""

from bisect import bisect_right
from math import isfinite
import re


_CHANNEL_DEFAULTS = {"position": 0, "rotation": 0, "scale": 1}
_FORMAT_VERSION = "1.8.0"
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


def _vector(value, path, channel):
    if isinstance(value, str) or (channel == "scale" and type(value) in (int, float)):
        return [_number(value, path)] * 3
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{path}: expected a numeric three-component vector")
    return [_number(component, f"{path}[{axis}]") for axis, component in enumerate(value)]


def _track(value, path, channel, duration):
    if not isinstance(value, dict):
        return {"vector": _vector(value, path, channel)}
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
            pre = _vector(frame["pre"], f"{location}.pre", channel) if "pre" in frame else None
            post = _vector(frame["post"], f"{location}.post", channel) if "post" in frame else pre
            pre = pre if pre is not None else post
        else:
            pre = post = _vector(frame, location, channel)
        frames[time] = {"time_seconds": time, "pre": pre.copy(), "post": post.copy()}
    return {"interpolation": "linear", "keyframes": [frames[time] for time in sorted(frames)]}


def parse_animations(document: dict) -> dict[str, dict]:
    """Return JSON-safe clips keyed by source ID, or raise a path-qualified ValueError.

    Each clip has duration_seconds, loop (false, true, or "hold_on_last_frame"),
    and bones. A bone's present channels each contain a constant vector or
    linear keyframes with time_seconds and incoming (pre) and outgoing (post)
    vectors. An omitted length is inferred from the last keyframe (or zero).
    A declared format_version must be "1.8.0"; unversioned inputs still use
    the same numeric subset. Clip IDs are dot-separated under animation.*.
    """
    _object(document, "animation document")
    if "animation_controllers" in document:
        raise ValueError("animation_controllers: controller playback is unsupported")
    for field in document:
        if field not in {"format_version", "animations"}:
            raise ValueError(f"{field}: unsupported animation document field")
    if document.get("format_version", _FORMAT_VERSION) != _FORMAT_VERSION:
        raise ValueError(f'format_version: expected "{_FORMAT_VERSION}"')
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
        bones_path = f"{clip_id}.bones"
        for bone, channels in _object(source.get("bones", {}), bones_path).items():
            if not isinstance(bone, str) or not bone:
                raise ValueError(f"{bones_path}: expected a nonempty bone name")
            path = f"{bones_path}.{bone}"
            tracks = {}
            for channel, value in _object(channels, path).items():
                if channel not in _CHANNEL_DEFAULTS:
                    raise ValueError(f"{path}.{channel}: unsupported transform channel")
                track = _track(value, f"{path}.{channel}", channel, duration)
                if "keyframes" in track:
                    end = max(end, track["keyframes"][-1]["time_seconds"])
                tracks[channel] = track
            bones[bone] = tracks
        clips[clip_id] = {"duration_seconds": end if duration is None else duration, "loop": loop, "bones": bones}
    return clips


def _sample_track(track, time):
    if "vector" in track:
        return track["vector"].copy()
    frames = track["keyframes"]
    index = bisect_right(frames, time, key=lambda frame: frame["time_seconds"])
    if index == 0:
        return frames[0]["pre"].copy()
    left = frames[index - 1]
    if index == len(frames) or time == left["time_seconds"]:
        return left["post"].copy()
    right = frames[index]
    weight = (time - left["time_seconds"]) / (right["time_seconds"] - left["time_seconds"])
    return [start + (end - start) * weight for start, end in zip(left["post"], right["pre"])]


def sample_pose(clip: dict, time_seconds: int | float) -> dict:
    """Sample a normalized clip in seconds, returning fresh local transform lists.

    Negative time samples the start. Positive-duration repeat clips wrap at the
    end; held clips clamp. Play-once clips contribute through the end boundary
    and return the neutral pose thereafter. Zero-duration clips sample time 0.
    """
    try:
        finite = type(time_seconds) in (int, float) and isfinite(time_seconds)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("time_seconds: expected finite seconds")
    duration = clip["duration_seconds"]
    loop = clip["loop"]
    active = not (loop is False and duration > 0 and time_seconds > duration)
    time = max(0.0, float(time_seconds))
    time = time % duration if loop is True and duration else min(time, duration)
    return {
        bone: {channel: _sample_track(tracks[channel], time) if active and channel in tracks else [default] * 3
               for channel, default in _CHANNEL_DEFAULTS.items()}
        for bone, tracks in clip["bones"].items()
    }
