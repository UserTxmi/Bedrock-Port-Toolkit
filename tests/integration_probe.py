"""Wire reviewed callback sources into a disposable clone of the authored test host."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from bedrock_port.fabric_integration import _staging_root
from bedrock_port.fabric_target import project_root
from bedrock_port.reader import InputError, _linked
from tests import mechanic_probe


_ASSETS = Path(__file__).with_name('integration_probe_assets')
_ENTRY = Path('src/main/java/integrationprobe/ProbeHost.java')
_SLOT = b'            // Reviewed callback slot (disposable clone only).\n'
_PUBLIC = 'callback_probe:moon_biscuit'
_CARRIER = 'integration_probe_host:neutral_carrier'
_CLASSES = ('ConsumptionCallback', 'ConsumptionProbeAdapter')
_PACKAGE = re.compile(r'bedrockport\.integration\.callback_[a-f0-9]{24}')


def _run(*args):
    result = subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                            capture_output=True, encoding='utf-8')
    if result.returncode:
        raise ValueError(result.stderr.strip().removeprefix('error: '))
    if result.stderr:
        raise ValueError('unexpected integration diagnostics on stderr')
    return json.loads(result.stdout)


def _host_snapshot(host):
    # This is a probe for our reviewed host, not a general-purpose patcher.
    # Check names and types before reading any bytes from the supplied clone.
    approved = _ASSETS / 'host'
    snapshot = {}

    def visit(relative):
        actual, expected = host / relative, approved / relative
        if _linked(actual.lstat()) or actual.is_dir() != expected.is_dir():
            raise ValueError('expected the unchanged authored integration host')
        if expected.is_dir():
            if {p.name for p in actual.iterdir()} != {p.name for p in expected.iterdir()}:
                raise ValueError('expected the unchanged authored integration host')
            for child in expected.iterdir():
                visit(relative / child.name)
        else:
            if (not actual.is_file() or actual.stat().st_nlink != 1
                    or actual.stat().st_size != expected.stat().st_size):
                raise ValueError('expected the unchanged authored integration host')
            snapshot[relative] = actual.read_bytes()
            if snapshot[relative] != expected.read_bytes():
                raise ValueError('expected the unchanged authored integration host')

    visit(Path())
    return snapshot


def prepare(source, host, output, item, component, selector, expectations):
    mechanic_probe._new(output)
    host = project_root(host)
    output = _staging_root(source, host, output)
    expected_path = expectations or _ASSETS / 'expectations.json'
    expected = mechanic_probe._expectations(expected_path)
    if (expectations is None and (item != _PUBLIC or expected['item'] != _PUBLIC)) or (
            expectations is not None and (expected['item'], expected['use_ticks'], expected['nutrition']) != (_CARRIER, 24, 2)):
        raise ValueError('expected public item or neutral carrier (24 use ticks, 2 nutrition)')
    selected = b'biscuit' if expectations is None else b'carrier'
    flags = ['--item', item, '--component', component]
    if selector is not None:
        flags += ['--source', selector]

    with TemporaryDirectory() as scratch:
        staged = Path(scratch) / 'stage'
        plan = _run('plan-integration', source, host, *flags)
        original = _host_snapshot(host) if not plan['conflicts'] else None
        report = _run('stage-integration', source, host, staged, *flags)
        if (report != plan or report != json.loads((staged / 'integration-plan.json').read_bytes())
                or report['status'] != 'ready-for-manual-review' or report['runtime_validation'] != 'not_run'):
            raise ValueError('integration plan and stage must match')
        if original is None or _host_snapshot(host) != original:
            raise ValueError('planning or staging changed the authored host')
        package = report['module']['package']
        method = f'{package}.ConsumptionProbeAdapter.afterCompletedUse'
        if not _PACKAGE.fullmatch(package) or report['hook']['method'] != f'{method}(ServerPlayer)':
            raise ValueError('unexpected integration hook')
        directory = 'src/main/java/' + package.replace('.', '/')
        paths = {f'{directory}/{name}.java' for name in _CLASSES}
        if paths != report['owned_files'].keys() or any(Path(path) in original for path in paths):
            raise ValueError('unexpected integration ownership')
        sources = {path: (staged / path).read_bytes() for path in paths}
        if any(sha256(raw).hexdigest() != report['owned_files'][path] for path, raw in sources.items()):
            raise ValueError('staged Java did not match its ownership hashes')

        before = original[_ENTRY]
        slot = _SLOT if _SLOT in before else _SLOT.replace(b'\n', b'\r\n')
        if before.count(slot) != 1:
            raise ValueError('expected exactly one reviewed completion slot')
        hook = (b'            if (this == ' + selected + b' && level instanceof net.minecraft.server.level.ServerLevel\n'
                b'                    && eater instanceof net.minecraft.server.level.ServerPlayer player) {\n'
                b'                ' + method.encode('ascii') + b'(player);\n'
                b'            }\n')
        if slot != _SLOT:
            hook = hook.replace(b'\n', b'\r\n')
        # The overlay is the existing independent oracle, not a second gameplay
        # mod. Only the host's own completion method calls into the staged code.
        mechanic_probe.prepare(host, output, expected_path)
        project = output / 'project'
        if _host_snapshot(project) != original:
            raise ValueError('host clone changed before wiring')
        for path, raw in sources.items():
            destination = project / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open('xb') as stream:
                stream.write(raw)
        (project / _ENTRY).write_bytes(before.replace(slot, hook))
        if _host_snapshot(host) != original:
            raise ValueError('authored host changed while wiring the clone')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('prepare', help='stage Java and wire only the authored host clone')
    command.add_argument('input', type=Path, help='original Bedrock directory or archive')
    command.add_argument('host', type=Path, help='unchanged tests/integration_probe_assets/host')
    command.add_argument('output', type=Path, help='fresh output disjoint from the input and host')
    command.add_argument('--item', required=True, metavar='ID')
    command.add_argument('--component', required=True, metavar='ID')
    command.add_argument('--source', metavar='PACK_RELATIVE_PATH:LINE')
    command.add_argument('--expectations', type=Path, help='private, source-derived oracle for the neutral host carrier')
    args = parser.parse_args()
    try:
        prepare(args.input, args.host, args.output, args.item, args.component, args.source, args.expectations)
    except (InputError, OSError, ValueError) as error:
        print(f'integration probe: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
