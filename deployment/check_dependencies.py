"""Release gates for clean Linux environments and the vendored chart bundle."""

import argparse
from importlib.metadata import distributions
import json
from pathlib import Path
import re
import sys
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
APPROVED = {
    "Apache-2.0", "Apache License, Version 2.0", "Apache-2.0 OR BSD-2-Clause",
    "Apache-2.0 OR BSD-3-Clause", "BSD-2-Clause", "BSD-3-Clause", "MIT", "MIT-0",
    "MIT-CMU", "MIT OR Apache-2.0", "MPL-2.0", "MPL-2.0 AND MIT", "PSF-2.0", "ZPL 2.1",
    "BSD License", "MIT License", "Python Software Foundation License",
}


def check_python(lock):
    """Match every installed distribution to its lock and check license declarations."""
    if sys.version_info[:2] != (3, 12) or sys.platform != "linux":
        raise SystemExit("Use the tested Linux CPython 3.12 target")
    expected = dict(re.findall(r"^([\w.-]+)==(\S+)", lock.read_text(), re.M))
    actual = {}
    for dist in distributions():
        name = re.sub(r"[-_.]+", "-", dist.name.lower())
        if name == "pip":
            continue
        metadata = dist.metadata
        classifiers = [c.split(" :: ")[-1] for c in metadata.get_all("Classifier", [])
                       if c.startswith("License :: OSI Approved :: ")]
        declared = metadata.get("License-Expression") or metadata.get("License")
        if (not declared or "\n" in declared) and len(classifiers) == 1:
            declared = classifiers[0]
        if declared not in APPROVED:
            raise SystemExit(f"Review license for {name} {dist.version}")
        print(name, dist.version, declared)
        actual[name] = dist.version
    if not expected or actual != expected:
        raise SystemExit(f"Install the exact {lock.name} set in a clean virtual environment")


def check_charts():
    """Submit only the public package name and pinned version to npm's advisory service."""
    entries = list((ROOT / "static/lib").glob("echarts-*/NOTICE"))
    if len(entries) != 1:
        raise SystemExit("Expected one chart distribution")
    version = entries[0].parent.name.removeprefix("echarts-")
    request = urllib.request.Request(
        "https://registry.npmjs.org/-/npm/v1/security/advisories/bulk",
        data=json.dumps({"echarts": [version]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    if result != {}:
        raise SystemExit(f"Review ECharts {version} advisories or registry response")
    print(f"No npm advisories returned for ECharts {version}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("web", "test", "mcp", "charts"))
    target = parser.parse_args().target
    if target == "charts":
        check_charts()
    else:
        suffix = "" if target == "web" else "-" + target
        check_python(ROOT / f"requirements{suffix}.txt")
