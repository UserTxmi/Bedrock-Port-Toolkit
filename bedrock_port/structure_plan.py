"""Structure inventory, dependency checks, and Java template planning."""
import re

from .reader import InputError, safe_path
from .structure_codec import JavaState, MalformedPositionData, StructureError, decode_mcstructure, encode_java_structure
from .structure_states import (CustomBlockDependency, rotate_position, rotate_size, translate_ender_chest,
                               translate_palette_entry)


_SEGMENT = re.compile(r"[a-z0-9_][a-z0-9_.-]*")


def structure_identifier(path):
    namespace, slash, name = path.removeprefix("structures/").removesuffix(".mcstructure").partition("/")
    parts = (namespace, *name.split("/"))
    output = f"src/generated/main/resources/data/{namespace}/structure/{name}.nbt"
    try:
        safe_path("/".join(parts))
        safe_path(output)
    except InputError as exc:
        raise InputError(f"invalid Java structure path: {path}") from exc
    if (not slash or namespace == "minecraft" or not all(_SEGMENT.fullmatch(part) for part in parts)
            or any(len(part) > 255 for part in output.split("/"))):
        raise InputError(f"invalid Java structure path: {path}")
    return f"{namespace}:{name}"


def conflicting_structures(identifiers):
    """Find duplicates and output files that would also have to be directories."""
    paths, conflicts = {}, set()
    for identifier in identifiers:
        namespace, name = identifier.split(":", 1)
        path = tuple((namespace + "/" + name + ".nbt").split("/"))
        if path in paths:
            conflicts.add(identifier)
        paths[path] = identifier
    for path, identifier in paths.items():
        for length in range(2, len(path)):
            parent = paths.get(path[:length])
            if parent is not None:
                conflicts.update((parent, identifier))
    return conflicts


def structure_data(rotation):
    return {"source_size": None, "size": None, "rotation": rotation, "dependencies": [],
            "nbt": "not_encoded", "fidelity": "not_verified", "worldgen": "out_of_scope"}


def plan_structure(raw, rotation, lookup_block, *, allow_block_entities=True):
    """Return entry fields; only validated, pack-visible registrations reach the state resolver."""
    data = structure_data(rotation)
    try:
        source = decode_mcstructure(raw, allow_block_entities=allow_block_entities)
        size = rotate_size(source.size, rotation)
        data.update(source_size=list(source.size), size=list(size))
        if not source.cells:
            return {"data": data, "manual": True,
                    "reason": "Structure has no placed blocks (all cells are omitted); "
                              "add a block or handle the no-op manually"}
        # Require a proven record for every ender chest using a palette index.
        # The ordinary palette resolver also serves world features; keep this rule local.
        ender_chests = {pos for pos, entity in source.block_entities if entity.id == "minecraft:ender_chest"}
        ender_indices = set()
        if ender_chests:
            ender_indices = ({index for pos, index in source.cells if pos in ender_chests}
                             - {index for pos, index in source.cells if pos not in ender_chests})
        palette, indices, remap = [], {}, []
        dependencies, failures = {}, []
        unsupported = False
        for index, block in enumerate(source.palette):
            if block.name not in dependencies:
                target, missing = (None, None) if block.name.startswith("minecraft:") else lookup_block(block.name)
                dependency = {"id": block.name, "status": "automatic"}
                custom = None
                if missing is not None:
                    dependency.update(status="missing", reason=missing)
                elif target is not None:
                    if target.reason is not None:
                        dependency.update(status=target.compatibility, reason=target.reason)
                    else:
                        family = "cube" if target.block_plan is None else target.block_plan.family
                        custom = CustomBlockDependency(target.id, family)
                dependencies[block.name] = dependency, custom, dependency.get("reason")
            dependency, custom, unavailable = dependencies[block.name]
            translated = (translate_ender_chest(block.states, rotation) if index in ender_indices else
                          translate_palette_entry(block.name, block.states, rotation=rotation,
                                                  resolve_custom=lambda _: custom))
            if translated.state is None:
                reason = unavailable or translated.reason
                if dependency["status"] == "automatic":
                    dependency.pop("java_id", None)
                    dependency.update(status="manual", reason=reason)
                unsupported |= dependency["status"] == "unsupported"
                failures.append(f"block_palette[{index}]: {reason}")
                continue
            state = translated.state
            if dependency["status"] == "automatic":
                dependency["java_id"] = state.id
            key = state.id, tuple(sorted(state.properties.items()))
            if key not in indices:
                indices[key] = len(palette)
                palette.append(JavaState(state.id, state.properties))
            remap.append(indices[key])
        data["dependencies"] = [dependency for dependency, _, _ in dependencies.values()]
        if failures:
            return {"data": data, "reason": "; ".join(failures), "manual": not unsupported}
        cells = ((rotate_position(pos, source.size, rotation), remap[index]) for pos, index in source.cells)
        block_entities = {rotate_position(pos, source.size, rotation): entity
                          for pos, entity in source.block_entities}
        nbt = encode_java_structure(size, palette, cells, block_entities=block_entities)
    except MalformedPositionData as exc:
        data["block_position_data"] = "malformed"
        return {"data": data, "reason": str(exc)}
    except StructureError as exc:
        return {"data": data, "reason": str(exc)}
    data["nbt"] = "encoded"
    return {"data": data, "structure_nbt": nbt}
