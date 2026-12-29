"""Exercise the IIS packager only against disposable, synthetic files."""

import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path


PACKAGER = Path(__file__).resolve().parents[1] / "package_for_iis.ps1"


class PackageForIisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        shutil.copy2(PACKAGER, self.source / PACKAGER.name)
        for folder in ("nvlaxsite", "portal/static/portal", "templates", "tools"):
            (self.source / folder).mkdir(parents=True, exist_ok=True)
        for name in ("app.py", "manage.py", "requirements.txt", "web.config"):
            (self.source / name).write_text("synthetic fixture", encoding="utf-8")
        for name in ("app.js", "access.js"):
            (self.source / "portal" / "static" / "portal" / name).write_text(
                "synthetic asset", encoding="utf-8"
            )
        (self.source / "nvlaxsite" / "local_settings.py").write_text("SECRET_KEY = 'test'", encoding="utf-8")
        (self.source / "portal" / ".env.test").write_text("SECRET=test", encoding="utf-8")
        self.target = self.root / "target"
        self.target.mkdir()
        self.archive = self.root / "package.zip"

    def run_packager(self, *extra):
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")
        if not shell:
            self.skipTest("PowerShell is unavailable")
        return subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-File", str(self.source / PACKAGER.name),
             "-OutputZip", str(self.archive), "-TargetShare", str(self.target),
             "-ApprovedCsv", str(self.root / "absent.csv"), *extra],
            capture_output=True, text=True, timeout=60, check=True,
        )

    def test_default_is_package_only_and_preserves_source_assets(self):
        self.run_packager()
        self.assertEqual(list(self.target.iterdir()), [])
        with zipfile.ZipFile(self.archive) as archive:
            names = {name.replace("\\", "/") for name in archive.namelist()}
        self.assertIn("portal/static/portal/app.js", names)
        self.assertIn("portal/static/portal/access.js", names)
        self.assertNotIn("nvlaxsite/local_settings.py", names)
        self.assertNotIn("portal/.env.test", names)

    def test_deploy_requires_explicit_switch(self):
        deployed_config = self.target / "web.config"
        deployed_config.write_text("site-specific configuration", encoding="utf-8")
        self.run_packager("-Deploy")
        self.assertTrue((self.target / "binsplit-parametric-django.zip").is_file())
        self.assertTrue((self.target / "portal" / "static" / "portal" / "app.js").is_file())
        self.assertFalse((self.target / "nvlaxsite" / "local_settings.py").exists())
        self.assertEqual(deployed_config.read_text(encoding="utf-8"), "site-specific configuration")


if __name__ == "__main__":
    unittest.main()