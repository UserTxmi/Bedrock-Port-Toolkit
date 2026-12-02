"""Binary structure formats; block-state translation belongs to the caller."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import gzip
from io import BytesIO
from math import prod
import struct

from .structure_items import JavaStructureItem, resolve_plain_item


JAVA_DATA_VERSION = 5023  # world_version in the Minecraft Java 26.3 client JAR

Position = tuple[int, int, int]
Cell = tuple[Position, int]


class StructureError(ValueError):
    """Malformed or unsupported structure data."""


class MalformedPositionData(StructureError):
    """Invalid position records, not a supported-subset limitation."""


@dataclass(frozen=True)
class BedrockState:
    name: str
    states: dict[str, int | str]
    version: int


@dataclass(frozen=True)
class JavaBlockEntity:
    id: str
    items: tuple[JavaStructureItem, ...] = ()


@dataclass(frozen=True)
class BedrockStructure:
    size: Position
    origin: Position
    palette: tuple[BedrockState, ...]
    cells: tuple[Cell, ...]
    block_entities: tuple[tuple[Position, JavaBlockEntity], ...] = ()


@dataclass(frozen=True)
class JavaState:
    name: str
    properties: Mapping[str, str] = field(default_factory=dict)


_END, _BYTE, _SHORT, _INT, _LONG, _FLOAT, _DOUBLE, _BYTE_ARRAY, _STRING, _LIST, _COMPOUND, _INT_ARRAY, _LONG_ARRAY = range(13)
_MAX_VOLUME = 1_048_576
_MAX_ENTRIES = 1_048_576
_MAX_DEPTH = 32
_MAX_BYTES = 16 * 1024 * 1024
# Minimum bytes per list element, including length or end markers where needed.
_MIN_WIDTH = (0, 1, 2, 4, 8, 4, 8, 4, 2, 5, 1, 4, 4)
_NUMERIC = (None, "b", "h", "i", "q", "f", "d")
_ARRAY_WIDTH = {_BYTE_ARRAY: 1, _INT_ARRAY: 4, _LONG_ARRAY: 8}


class _LittleEndianNBT:
    def __init__(self, raw: bytes):
        if len(raw) > _MAX_BYTES:
            raise StructureError("Bedrock structure exceeds 16 MiB")
        self.data = memoryview(raw)
        self.offset = 0
        self.remaining_entries = _MAX_ENTRIES

    def take(self, count):
        end = self.offset + count
        if end > len(self.data):
            raise StructureError("truncated NBT")
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def number(self, fmt):
        return struct.unpack("<" + fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self):
        length = self.number("H")
        try:
            return bytes(self.take(length)).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StructureError("invalid UTF-8 in NBT string") from exc

    def claim(self, count):
        if count > self.remaining_entries:
            raise StructureError(f"NBT document exceeds {_MAX_ENTRIES} allocated entries")
        self.remaining_entries -= count

    def payload(self, tag, depth, path=()):
        if depth > _MAX_DEPTH:
            raise StructureError(f"NBT nesting exceeds {_MAX_DEPTH} levels")
        if _BYTE <= tag <= _DOUBLE:
            return self.number(_NUMERIC[tag])
        if tag == _STRING:
            return self.string()
        if tag == _COMPOUND:
            result = {}
            while child := self.number("B"):
                self.claim(1)
                name = self.string()
                field_path = (*path, name)
                try:
                    if name in result:
                        raise StructureError(f"duplicate NBT field {name!r}")
                    result[name] = (child, self.payload(child, depth + 1, field_path))
                except StructureError as exc:
                    if field_path == ("structure", "palette", "default", "block_position_data"):
                        raise MalformedPositionData(str(exc)) from exc
                    raise
            return result
        if tag == _LIST:
            element, count = self.number("B"), self.number("i")
            if count < 0:
                raise StructureError("negative NBT list length")
            if count > _MAX_ENTRIES:
                raise StructureError(f"NBT list length exceeds {_MAX_ENTRIES} entries")
            if element > _LONG_ARRAY or (element == _END and count):
                raise StructureError(f"invalid NBT list element tag: {element}")
            minimum = count * _MIN_WIDTH[element]
            if minimum > len(self.data) - self.offset:
                raise StructureError("truncated NBT list")
            # In particular, don't materialize dense block layers. Keep them as
            # bounded views and inspect indices after validating the shape.
            if _BYTE <= element <= _DOUBLE:
                return element, count, self.take(minimum)
            self.claim(count)
            return element, count, [self.payload(element, depth + 1, (*path, None)) for _ in range(count)]
        if tag in _ARRAY_WIDTH:
            count = self.number("i")
            if not 0 <= count <= _MAX_ENTRIES:
                raise StructureError("invalid NBT array length")
            return self.take(count * _ARRAY_WIDTH[tag])
        raise StructureError(f"invalid NBT tag: {tag}")

    def root(self):
        if self.number("B") != _COMPOUND or self.string():
            raise StructureError("expected an unnamed NBT compound")
        root = self.payload(_COMPOUND, 0)
        if self.offset != len(self.data):
            raise StructureError("trailing NBT bytes")
        return root


def _fields(fields, label, *names):
    if fields.keys() != set(names):
        raise StructureError(f"unexpected {label} fields (expected {', '.join(names)})")


def _value(fields, key, tag, label):
    actual, value = fields[key]
    if actual != tag:
        raise StructureError(f"{key} must be {label}")
    return value


def _items(fields, key, element, label):
    actual, count, items = _value(fields, key, _LIST, "TAG_List")
    if actual != element and (actual != _END or count):
        raise StructureError(f"{key} must be a list of {label}")
    return items


def _triplet(fields, key) -> Position:
    tag, value = fields[key]
    if tag != _LIST or value[:2] != (_INT, 3):
        raise StructureError(f"{key} must contain three TAG_Int values")
    return struct.unpack("<iii", value[2])


def _volume(size):
    if len(size) != 3 or any(type(n) is not int or n <= 0 for n in size):
        raise StructureError("structure size must be positive")
    volume = prod(size)
    if volume > _MAX_VOLUME:
        raise StructureError(f"structure volume exceeds {_MAX_VOLUME} cells")
    return volume


def _block_state(entry, index):
    label = f"block_palette[{index}]"
    _fields(entry, label, "name", "states", "version")
    name = _value(entry, "name", _STRING, "TAG_String")
    version = _value(entry, "version", _INT, "TAG_Int")
    states = {}
    raw_states = _value(entry, "states", _COMPOUND, "TAG_Compound")
    if name == "minecraft:barrel" and any(
        key in raw_states and raw_states[key][0] != tag
        for key, tag in (("facing_direction", _INT), ("open_bit", _BYTE))
    ):
        raise StructureError(f"{label}: barrel facing_direction must be TAG_Int and open_bit must be TAG_Byte")
    for key, (tag, value) in raw_states.items():
        if tag not in (_BYTE, _INT, _STRING):
            raise StructureError(f"{label}.states[{key!r}] must be TAG_Byte, TAG_Int, or TAG_String")
        states[key] = value
    return BedrockState(name, states, version)


_BLOCK_ENTITY_IDS = {"Barrel": "minecraft:barrel", "EnchantTable": "minecraft:enchanting_table",
                     "EnderChest": "minecraft:ender_chest"}


def _local_position(offset, height, depth):
    x, rest = divmod(offset, height * depth)
    y, z = divmod(rest, depth)
    return x, y, z


def _barrel_items(stacks, label):
    items, slots = [], set()
    unsupported = None
    for index, stack in enumerate(stacks):
        entry = f"{label}.Items[{index}]"
        slot_tag, slot = stack.get("Slot", (_END, None))
        if slot_tag != _BYTE or not 0 <= slot < 27:
            raise MalformedPositionData(f"{entry}: Slot must be a TAG_Byte in 0..26")
        if slot in slots:
            raise MalformedPositionData(f"{entry}: duplicate Slot {slot}")
        slots.add(slot)
        count_tag, count = stack.get("Count", (_END, None))
        if count_tag != _BYTE or count <= 0:
            raise MalformedPositionData(f"{entry}: Count must be a positive TAG_Byte")
        name_tag, name = stack.get("Name", (_END, None))
        if name_tag != _STRING or not name:
            raise MalformedPositionData(f"{entry}: Name must be a nonempty TAG_String")
        damage_tag, damage = stack.get("Damage", (_END, None))
        if damage_tag != _SHORT:
            raise MalformedPositionData(f"{entry}: Damage must be a TAG_Short")
        pickup_tag, pickup = stack.get("WasPickedUp", (_END, None))
        if pickup_tag != _BYTE or pickup not in (0, 1):
            raise MalformedPositionData(f"{entry}: WasPickedUp must be a TAG_Byte in 0..1")
        mapping = resolve_plain_item(name, damage)
        if mapping is not None and count > mapping[1]:
            raise MalformedPositionData(f"{entry}: Count exceeds stack limit {mapping[1]}")
        if stack.keys() != {"Slot", "Count", "Name", "Damage", "WasPickedUp"}:
            reason = "unsupported item fields"
        elif pickup != 0:
            reason = "non-default WasPickedUp is not supported"
        elif mapping is None:
            reason = "no verified plain item mapping"
        else:
            items.append(JavaStructureItem(slot, mapping[0], count))
            continue
        unsupported = unsupported or f"{entry}: {reason}"
    return tuple(sorted(items, key=lambda item: item.slot)), unsupported


def _position_entities(records, primary, palette, size, origin):
    _, height, depth = size
    volume = prod(size)
    entities = []
    unsupported = None
    for key, (tag, record) in records.items():
        if (not key.isascii() or not key.isdecimal() or len(key) > len(str(volume - 1))
                or str(offset := int(key)) != key or offset >= volume):
            raise MalformedPositionData("invalid block_position_data index")
        label = f"block_position_data[{offset}]"
        index, = struct.unpack_from("<i", primary, offset * 4)
        if tag != _COMPOUND or ("block_entity_data" in record and record["block_entity_data"][0] != _COMPOUND):
            raise MalformedPositionData(f"{label}: expected only block_entity_data")
        if "tick_queue_data" in record:
            tick_tag, ticks = record["tick_queue_data"]
            if tick_tag != _LIST or ticks[0] not in (_COMPOUND, _END):
                raise MalformedPositionData(f"{label}: tick_queue_data must be a TAG_List of TAG_Compound")
            unsupported = unsupported or f"{label}: tick_queue_data has no Java structure equivalent"
        if "block_entity_data" not in record:
            unsupported = unsupported or f"{label}: expected only block_entity_data"
            continue
        if index == -1:
            raise MalformedPositionData(f"{label}: no primary block")
        fields = record["block_entity_data"][1]
        entity_tag, entity_id = fields.get("id", (_END, None))
        if entity_tag != _STRING or not entity_id:
            raise MalformedPositionData(f"{label}: unsupported block entity type")
        if entity_id not in _BLOCK_ENTITY_IDS:
            unsupported = unsupported or f"{label}: unsupported block entity type"
            continue
        target = _BLOCK_ENTITY_IDS[entity_id]
        if palette[index].name != target:
            raise MalformedPositionData(f"{label}: {entity_id} requires {target}")
        position = _local_position(offset, height, depth)
        # The index is local; block-entity x/y/z are in the source world frame.
        if any(fields.get(k) != (_INT, local + source) for k, local, source in zip("xyz", position, origin)):
            raise MalformedPositionData(f"{label}: block entity coordinates do not match its cell")
        movable_tag, movable = fields.get("isMovable", (_BYTE, None))
        if movable_tag != _BYTE or movable not in (0, 1):
            raise MalformedPositionData(f"{label}: expected isMovable=1")
        items_tag, items = fields.get("Items", (_LIST, None))
        if items_tag != _LIST or (items is not None and items[0] not in (_END, _COMPOUND)):
            raise MalformedPositionData(f"{label}: expected an empty TAG_Compound Items list")
        inventory, inventory_error = (), None
        if entity_id == "Barrel" and items[0] == _COMPOUND:
            inventory, inventory_error = _barrel_items(items[2], label)
        if record.keys() != {"block_entity_data"}:
            unsupported = unsupported or f"{label}: expected only block_entity_data"
        elif fields.keys() != {"id", "x", "y", "z", "isMovable", "Items"}:
            unsupported = unsupported or f"{label}: unsupported {entity_id} fields"
        elif movable != 1:
            unsupported = unsupported or f"{label}: expected isMovable=1"
        elif entity_id != "Barrel" and items[:2] != (_COMPOUND, 0):
            unsupported = unsupported or f"{label}: expected an empty TAG_Compound Items list"
        elif items[0] != _COMPOUND:
            unsupported = unsupported or f"{label}: expected a TAG_Compound Items list"
        elif inventory_error is not None:
            unsupported = unsupported or inventory_error
        else:
            entities.append((position, JavaBlockEntity(target, inventory)))
    if unsupported is not None:
        raise StructureError(unsupported)
    return tuple(entities)


def decode_mcstructure(raw: bytes, *, allow_block_entities: bool = True) -> BedrockStructure:
    """Decode uncompressed Bedrock v1 with relative cells in Z-fastest order.

    The palette retains its original order. Cells reference that palette; -1
    is omitted and an explicit air index remains a cell. Origin is used to
    validate block-entity coordinates, never as an offset in the Java output.
    """
    root = _LittleEndianNBT(raw).root()
    _fields(root, "structure root", "format_version", "size", "structure_world_origin", "structure")
    version = _value(root, "format_version", _INT, "TAG_Int")
    if version != 1:
        raise StructureError(f"unsupported Bedrock structure format version: {version}")
    size = _triplet(root, "size")
    volume = _volume(size)
    origin = _triplet(root, "structure_world_origin")
    source = _value(root, "structure", _COMPOUND, "TAG_Compound")
    _fields(source, "structure", "block_indices", "entities", "palette")
    entity_tag, entity_count, _ = _value(source, "entities", _LIST, "TAG_List")
    # Some exporters write TAG_Byte for empty entity lists.
    if entity_tag != _COMPOUND and (entity_count or entity_tag not in (_END, _BYTE)):
        raise StructureError("entities must be a list of TAG_Compound")
    if entity_count:
        raise StructureError("entities are not supported")
    palettes = _value(source, "palette", _COMPOUND, "TAG_Compound")
    _fields(palettes, "palette", "default")
    default = _value(palettes, "default", _COMPOUND, "TAG_Compound")
    _fields(default, "default palette", "block_palette", "block_position_data")
    try:
        records = _value(default, "block_position_data", _COMPOUND, "TAG_Compound")
    except StructureError as exc:
        raise MalformedPositionData(str(exc)) from exc
    if records and not allow_block_entities:
        raise StructureError("block position data is not supported")
    entries = _items(default, "block_palette", _COMPOUND, "TAG_Compound")
    layers = _items(source, "block_indices", _LIST, "TAG_List")
    if len(layers) != 2:
        raise StructureError("expected primary and secondary block index layers")
    for label, (tag, count, _) in zip(("primary", "secondary"), layers):
        if tag != _INT and (tag != _END or count):
            raise StructureError(f"{label} block indices must be a list of TAG_Int")
        if count != volume:
            raise StructureError(f"{label} block index count must equal volume {volume}")

    primary, secondary = (layer[2] for layer in layers)
    for offset, (index,) in enumerate(struct.iter_unpack("<i", secondary)):
        if index == -1:
            continue
        if not 0 <= index < len(entries):
            raise StructureError(f"secondary palette index out of range at offset {offset}: {index}")
        raise StructureError(f"secondary block layer is not empty at offset {offset}")

    palette = tuple(_block_state(entry, index) for index, entry in enumerate(entries))
    cells = []
    _, height, depth = size
    for offset, (index,) in enumerate(struct.iter_unpack("<i", primary)):
        if index == -1:
            continue
        if not 0 <= index < len(palette):
            raise StructureError(f"primary palette index out of range at offset {offset}: {index}")
        cells.append((_local_position(offset, height, depth), index))
    entities = _position_entities(records, primary, palette, size, origin)
    return BedrockStructure(size, origin, palette, tuple(cells), entities)


def _java_string(value):
    # Java NBT uses modified UTF-8. The converted state's names and properties
    # use printable ASCII, whose bytes are identical in both encodings.
    if (not isinstance(value, str) or len(value) > 65535 or not value
            or not value.isascii() or not value.isprintable()):
        raise StructureError("Java NBT state strings must be nonempty printable ASCII (at most 65535 bytes)")
    return struct.pack(">H", len(value)) + value.encode("ascii")


def _java_field(tag, name, payload):
    return bytes((tag,)) + _java_string(name) + payload


def _java_list(tag, name, count):
    return _java_field(_LIST, name, struct.pack(">Bi", tag, count))


def _java_triplet(name, values):
    return _java_list(_INT, name, 3) + struct.pack(">iii", *values)


def encode_java_structure(size: Position, palette: Sequence[JavaState], cells: Iterable[Cell], *,
                          block_entities: Mapping[Position, JavaBlockEntity] | None = None) -> bytes:
    """Encode translated states and local cells as deterministic Java 26.3 NBT.

    Palette order is preserved; state properties are sorted by name and cells
    by (Y, X, Z). Cells must be unique and reference the supplied palette.
    """
    _volume(size)
    if len(palette) > _MAX_ENTRIES:
        raise StructureError(f"Java palette exceeds {_MAX_ENTRIES} entries")
    positions = {}
    for position, index in cells:
        if (len(position) != 3 or any(type(n) is not int or not 0 <= n < bound
                                      for n, bound in zip(position, size))):
            raise StructureError(f"Java cell position out of bounds: {position}")
        if type(index) is not int or not 0 <= index < len(palette):
            raise StructureError(f"Java palette index out of range at {position}: {index}")
        if position in positions:
            raise StructureError(f"duplicate Java cell position: {position}")
        positions[position] = index

    block_entities = {} if block_entities is None else block_entities
    for position, entity in block_entities.items():
        if (entity.id not in _BLOCK_ENTITY_IDS.values() or position not in positions
                or palette[positions[position]].name != entity.id or (entity.items and entity.id != "minecraft:barrel")):
            raise StructureError(f"invalid Java block entity at {position}")

    output = BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as nbt:
        nbt.write(b"\x0a\0\0")  # unnamed root compound
        nbt.write(_java_field(_INT, "DataVersion", struct.pack(">i", JAVA_DATA_VERSION)))
        nbt.write(_java_triplet("size", size))
        nbt.write(_java_list(_COMPOUND, "palette", len(palette)))
        for state in palette:
            nbt.write(_java_field(_STRING, "id", _java_string(state.name)))
            if state.properties:
                nbt.write(_java_field(_COMPOUND, "properties", b""))
                for key in state.properties:
                    if not isinstance(key, str):
                        raise StructureError("Java property names must be strings")
                for key, value in sorted(state.properties.items()):
                    nbt.write(_java_field(_STRING, key, _java_string(value)))
                nbt.write(b"\0")
            nbt.write(b"\0")
        nbt.write(_java_list(_COMPOUND, "blocks", len(positions)))
        for position in sorted(positions, key=lambda pos: (pos[1], pos[0], pos[2])):
            nbt.write(_java_triplet("pos", position))
            nbt.write(_java_field(_INT, "state", struct.pack(">i", positions[position])))
            if position in block_entities:
                entity = block_entities[position]
                nbt.write(_java_field(_COMPOUND, "nbt", _java_field(_STRING, "id", _java_string(entity.id))))
                if entity.id == "minecraft:barrel":
                    nbt.write(_java_list(_COMPOUND, "Items", len(entity.items)))
                    for item in entity.items:
                        nbt.write(_java_field(_BYTE, "Slot", struct.pack(">B", item.slot)))
                        nbt.write(_java_field(_STRING, "id", _java_string(item.id)))
                        nbt.write(_java_field(_INT, "count", struct.pack(">i", item.count)) + b"\0")
                nbt.write(b"\0")
            nbt.write(b"\0")
        nbt.write(_java_list(_COMPOUND, "entities", 0) + b"\0")
    return output.getvalue()
