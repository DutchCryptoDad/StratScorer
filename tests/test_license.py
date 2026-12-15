"""Verify licensing from a source export, without Git or application services."""

from hashlib import sha256
from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGPL_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"


class LicenseTests(unittest.TestCase):
    def test_license_and_attribution_survive_export(self):
        """Check the complete license, grant and public credit in the exported tree."""
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["license"], "AGPL-3.0-only")
        self.assertIn({"name": "DutchCryptoDad"}, project["authors"])
        self.assertTrue({"LICENSE", "COPYRIGHT"}.issubset(project["license-files"]))
        self.assertEqual(sha256((ROOT / "LICENSE").read_bytes()).hexdigest(), AGPL_SHA256)
        readme = (ROOT / project["readme"]).read_text(encoding="utf-8")
        for target in ("LICENSE", "COPYRIGHT"):
            self.assertIn(f"]({target})", readme)
        for document in (readme, (ROOT / "COPYRIGHT").read_text(encoding="utf-8")):
            self.assertIn(project["license"], document)
            self.assertIn("Copyright (C) 2026 DutchCryptoDad", document)

    def test_asset_notices_survive_export(self):
        """Keep the upstream distribution and original artwork identifiable."""
        metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertIn("THIRD_PARTY.md", metadata["license-files"])
        notes = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
        self.assertIn("AGPL-3.0-only", notes)
        self.assertIn("DutchCryptoDad", notes)
        files = {
            "static/lib/echarts.min.js": "b66b25aeb4df84e33199dc21694014d336d222cbd9deb0e5a7c14bd6aa0d0fd0",
            "static/favicon.ico": "b30c23fc17d213b9c5d8c547555dd0888afae551bf0a3e43063b3fd3534713e3",
            "static/favicon.svg": "e055310fa825c591b69d94392777a64acd3dc3d9ea1861b153e525e42021c855",
            "static/lib/echarts-6.1.0/LICENSE": "634293835b43a6dd2094fa39182a3d9a6b9ca43b7fdb9ac354e8037af2a3093a",
            "static/lib/echarts-6.1.0/NOTICE": "d491d358344f842685c1b1585970999db65fe30ecf7ef3867af8814f4016c016",
            "static/lib/echarts-6.1.0/licenses/LICENSE-d3": "e1211892da0b0e0585b7aebe8f98c1274fba15bafe47fa1f4ee8a7a502c06304",
        }
        for path, digest in files.items():
            self.assertIn(f"]({path})", notes)
            self.assertEqual(sha256((ROOT / path).read_bytes()).hexdigest(), digest)
            if "echarts-6.1.0/" in path:
                self.assertIn(path, metadata["license-files"])
        for path in ("btc-data/binance-spot.sha256", "deployment/download_btc_benchmark.py"):
            self.assertTrue((ROOT / path).is_file())
            self.assertIn(f"]({path})", notes)


if __name__ == "__main__":
    unittest.main()
