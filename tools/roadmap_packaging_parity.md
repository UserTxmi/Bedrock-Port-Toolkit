# Exercise a distribution, not just its metadata

`tools.verify_installed_wheel` checks installation and the capabilities CLI.
This optional release check runs the real Clay Lab conversion from the checkout
and from a locally built wheel installed in a fresh venv. It requires the same
conversion report and the same relative paths and bytes (including images and
the ownership manifest). The installed CLI runs outside the checkout with
Python isolation. It does not start Minecraft or certify other add-ons.

From a clean **trusted** checkout, with `build` and the declared build backend
already installed, use new empty external directories (POSIX shell example):

    scratch=$(mktemp -d)
    python -m build --no-isolation --wheel --outdir "$scratch/direct" .
    python -m build --no-isolation --outdir "$scratch/via-sdist" .
    python3.11 -m tools.roadmap_packaging_parity "$scratch/direct/"*.whl
    python3.11 -m tools.roadmap_packaging_parity "$scratch/via-sdist/"*.whl
    python3.12 -m tools.roadmap_packaging_parity "$scratch/direct/"*.whl
    python3.12 -m tools.roadmap_packaging_parity "$scratch/via-sdist/"*.whl

The default `build` invocation (without distribution selectors) creates the
sdist, unpacks it, and builds the wheel from that source distribution. Keep
both commands' logs so the origin of each wheel can be verified. The parity
checker takes a wheel, not an untrusted archive, and **does not infer its
provenance from its filename**. Installation uses no index, runtime dependency
downloads or pip cache. Each target Python needs working `venv` and `ensurepip`.
For comparisons, record the Git SHA, Python and build tool versions as well as
the JSON receipts. Matching manifest hashes refer to generated files, not to
reproducible wheel archive timestamps or third-party JARs.
