"""Stage the Moon Biscuit fixture and its independent Minecraft Java 26.3 oracle."""
import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from bedrock_port.generator import _BUILD, _SETTINGS
from tests import mechanic_probe


_ASSETS = Path(__file__).resolve().with_name('callback_probe_assets')
_EXPORT_SOURCE = ('ConsumptionCallback.java', 'ConsumptionProbeAdapter.java')
_TEST_CARRIER = 'callback_probe:only_test_carrier'


def prepare_export(candidate, output, expectations):
    if output.is_relative_to(candidate) or candidate.is_relative_to(output):
        raise ValueError('project and output must be separate directory trees')
    mechanic_probe._new(output)
    paths = [candidate / name for name in (*_EXPORT_SOURCE, 'callback-report.json')]
    if any(not path.is_file() or path.is_symlink() for path in paths):
        raise ValueError('expected a standalone callback export')
    try:
        report = json.loads(paths[-1].read_bytes())
    except (UnicodeError, ValueError) as error:
        raise ValueError('expected a standalone callback export') from error
    if not isinstance(report, dict) or report.get('status') != 'artifact-only' or report.get('native_eligible') is not False:
        raise ValueError('expected a standalone callback export')
    expected = mechanic_probe._expectations(expectations)
    if (expected['item'], expected['use_ticks'], expected['nutrition']) != (_TEST_CARRIER, 24, 2):
        raise ValueError('expected the test carrier contract: 24 use ticks, 2 nutrition')

    # Reuse the existing GameTests and Gradle versions. All callback and adapter
    # sources compile only in the GameTest source set, never in the main output.
    with TemporaryDirectory() as scratch:
        project = Path(scratch)
        (project / 'src').mkdir()
        (project / 'build.gradle').write_text(_BUILD, encoding='utf-8')
        (project / 'settings.gradle').write_text(_SETTINGS, encoding='utf-8')
        mechanic_probe.prepare(project, output, expectations)
    overlay = output / 'overlay'
    java = overlay / 'java'
    shutil.copy2(_ASSETS / 'TestAdapter.java', java)
    for path in paths[:-1]:
        shutil.copy2(path, java)
    metadata = overlay / 'resources/fabric.mod.json'
    mod = json.loads(metadata.read_bytes())
    mod['name'] = 'Callback Probe (TEST ADAPTER; not a native port)'
    mod['entrypoints']['main'].insert(0, 'TestAdapter')
    mechanic_probe._json(metadata, mod)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('build', help='stage the authored fixture without running JavaScript').add_argument(
        'output', type=Path)
    stage = commands.add_parser('prepare', help='stage the authored oracle with a trusted generated Fabric project')
    stage.add_argument('candidate', type=Path)
    stage.add_argument('output', type=Path)
    bridge = commands.add_parser('prepare-export', help='stage trusted exported Java in a test-only carrier')
    bridge.add_argument('candidate', type=Path)
    bridge.add_argument('output', type=Path)
    bridge.add_argument('--expectations', required=True, type=Path, help='independent source-derived expectations')
    args = parser.parse_args()
    try:
        if args.command == 'build':
            mechanic_probe._new(args.output)
            shutil.copytree(_ASSETS / 'fixture', args.output)
        else:
            candidate = args.candidate.resolve()
            output = args.output.parent.resolve() / args.output.name
            if args.command == 'prepare':
                mechanic_probe.prepare(candidate, output, _ASSETS / 'expectations.json')
            else:
                prepare_export(candidate, output, args.expectations)
    except (OSError, ValueError) as error:
        print(f'callback probe: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
