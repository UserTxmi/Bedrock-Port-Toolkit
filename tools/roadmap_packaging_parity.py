"""Compare one trusted release wheel's real conversion with its checkout.

Run from the same clean revision as the artifacts (examples in
tools/roadmap_packaging_parity.md). Tests only Clay Lab, not Minecraft behavior.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from tests.fixtures import build
from tools.verify_installed_wheel import _ORIGIN_CHECK, _run


def _files(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _compare(expected, actual):
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    changed = sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k])
    if missing or extra or changed:
        raise ValueError(f"generated files differ: missing={missing}; extra={extra}; changed={changed}")


def verify(wheel):
    wheel = Path(wheel).resolve(strict=True)
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise ValueError("expected a trusted built wheel")
    checkout = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="bedrock-package-parity-") as temp:
        root = Path(temp).resolve()
        if root.is_relative_to(checkout):
            raise ValueError("set the temporary directory outside the source checkout")
        fixture, _ = build(root / "fixtures")
        # Ignore PYTHONPATH and user-site packages; only this side runs in the checkout.
        source = _run(sys.executable, "-E", "-s", "-B", "-m", "bedrock_port", "convert",
                      fixture, root / "source-out", cwd=checkout)
        report = json.loads(source.stdout)
        ids = [entry["id"] for entry in report["emitted"]]
        if source.stderr or sorted(ids) != ["claylab:chip", "claylab:tile", "claylab:tile_recipe"]:
            raise ValueError("unexpected source conversion for Clay Lab")
        env = root / "venv"
        _run(sys.executable, "-I", "-B", "-m", "venv", env, cwd=root)
        python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        _run(python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
             "--no-index", "--no-deps", "--no-cache-dir", wheel, cwd=root)
        version = _run(python, "-I", "-B", "-c", _ORIGIN_CHECK, cwd=root).stdout.strip()
        installed = _run(python, "-I", "-B", "-m", "bedrock_port", "convert",
                         fixture, root / "installed-out", cwd=root)
        if installed.stderr or installed.stdout != source.stdout:
            raise ValueError("installed conversion report differs from source or wrote stderr")
        expected = _files(root / "source-out")
        if not expected:
            raise ValueError("source produced no files")
        _compare(expected, _files(root / "installed-out"))
        return {"package_version": version, "python": sys.version.split()[0],
                "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "emitted": sorted(ids), "matched_files": len(expected),
                "file_manifest_sha256": hashlib.sha256(
                    json.dumps(expected, sort_keys=True).encode("utf-8")).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("wheel", type=Path)
    wheel = parser.parse_args().wheel
    try:
        result = verify(wheel)
    except subprocess.CalledProcessError as exc:
        parser.exit(1, f"packaging parity failed: {exc}\n{exc.stderr or exc.stdout or ''}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"packaging parity failed: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
