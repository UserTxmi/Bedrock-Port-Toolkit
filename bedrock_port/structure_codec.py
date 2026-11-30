"""Binary structure formats; block-state translation belongs to the caller."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import gzip
from io import BytesIO
from math import prod
import struct


JAVA_DATA_VERSION = 5023  # world_version in the Minecraft Java 26.3 client JAR

Position = tuple[int, int, int]
Cell = tuple[Position, int]


class StructureError(ValueError):
    """Malformed or unsupported structure data."""


@dataclass(frozen=True)
class BedrockState:
    name: str
    states: dict[str, int | str]
    version: int


@dataclass(frozen=True)
class BedrockStructure:
    size: Position
    origin: Position
    palette: tuple[BedrockState, ...]
    cells: tuple[Cell, ...]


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

    def payload(self, tag, depth):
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
                if name in result:
                    raise StructureError(f"duplicate NBT field {name!r}")
                result[name] = (child, self.payload(child, depth + 1))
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
            return element, count, [self.payload(element, depth + 1) for _ in range(count)]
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
    for key, (tag, value) in _value(entry, "states", _COMPOUND, "TAG_Compound").items():
        if tag not in (_BYTE, _INT, _STRING):
            raise StructureError(f"{label}.states[{key!r}] must be TAG_Byte, TAG_Int, or TAG_String")
        states[key] = value
    return BedrockState(name, states, version)


def decode_mcstructure(raw: bytes) -> BedrockStructure:
    """Decode uncompressed Bedrock v1 with relative cells in Z-fastest order.

    The palette retains its original order. Cells reference that palette; -1
    is omitted and an explicit air index remains a cell. Origin is metadata.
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
    if _value(default, "block_position_data", _COMPOUND, "TAG_Compound"):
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
        x, rest = divmod(offset, height * depth)
        y, z = divmod(rest, depth)
        cells.append(((x, y, z), index))
    return BedrockStructure(size, origin, palette, tuple(cells))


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


def encode_java_structure(size: Position, palette: Sequence[JavaState], cells: Iterable[Cell]) -> bytes:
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
            nbt.write(b"\0")
        nbt.write(_java_list(_COMPOUND, "entities", 0) + b"\0")
    return output.getvalue()
