"""Smoke-test a prebuilt wheel in a fresh venv and outside the source checkout.

Build first with "python -m build --wheel", then run
"python -m tools.verify_installed_wheel dist/<wheel>.whl". The smoke test
installs only that wheel, offline, using the Python that runs this module.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


_ORIGIN_CHECK = """
from importlib.metadata import distribution
from pathlib import Path
import sys

import bedrock_port

dist = distribution("bedrock-port")
origin = Path(bedrock_port.__file__).resolve()
installed = Path(dist.locate_file("bedrock_port/__init__.py")).resolve()
if origin != installed or not origin.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit("bedrock_port was not imported from the installed wheel")
print(dist.version)
"""


def _run(*args, cwd):
    return subprocess.run([*map(str, args)], cwd=cwd, check=True,
                          encoding="utf-8", capture_output=True, timeout=120)


def verify(wheel):
    wheel = Path(wheel).resolve()
    if wheel.suffix != ".whl" or not wheel.is_file():
        raise ValueError(f"expected a wheel file: {wheel}")
    checkout = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="bedrock-wheel-") as scratch:
        root = Path(scratch).resolve()
        if root.is_relative_to(checkout):
            raise ValueError("set the temporary directory outside the source checkout")
        env = root / "venv"
        _run(sys.executable, "-I", "-B", "-m", "venv", env, cwd=root)
        installed_python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        python = (installed_python, "-I", "-B")
        _run(*python, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
             "--no-index", "--no-deps", "--no-cache-dir", wheel, cwd=root)
        version = _run(*python, "-c", _ORIGIN_CHECK, cwd=root).stdout.strip()
        cli = _run(*python, "-m", "bedrock_port", "capabilities", "--family", "planning", cwd=root)
        report = json.loads(cli.stdout)
        if (cli.stderr or not isinstance(report, dict) or report.get("families") != {"planning": ["plan-port"]}
                or not isinstance(report.get("commands"), dict) or set(report["commands"]) != {"plan-port"}):
            raise ValueError("installed CLI did not produce the expected planning capabilities report")
        return version


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("wheel", type=Path, help="path to a built bedrock-port wheel")
    try:
        version = verify(parser.parse_args().wheel)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        parser.exit(1, f"wheel smoke failed: {exc}\n{detail}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"wheel smoke failed: {exc}\n")
    print(f"bedrock-port {version}: installed wheel and CLI verified outside the checkout")


if __name__ == "__main__":
    main()
