from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RVCPackagingTests(unittest.TestCase):
    def test_rvc_pyinstaller_hook_collects_package_as_source(self):
        hook = ROOT / "pyinstaller_hooks" / "hook-infer_rvc_python.py"
        self.assertTrue(hook.is_file())
        text = hook.read_text(encoding="utf-8")
        self.assertIn('"infer_rvc_python": "py"', text)
        self.assertIn('"fairseq": "py"', text)

    def test_spec_registers_project_hook_directory(self):
        spec = (ROOT / "ProjectAkira.spec").read_text(encoding="utf-8")
        normalized = spec.replace("\\", "/")
        self.assertIn("pyinstaller_hooks", normalized)
        self.assertRegex(
            normalized,
            r"hookspath\s*=\s*\[[^\]]*pyinstaller_hooks[^\]]*\]",
        )

    def test_runtime_does_not_disable_torchscript(self):
        rvc = (ROOT / "audio" / "rvc.py").read_text(encoding="utf-8")
        self.assertNotIn("_frozen_torchscript_source_compatibility", rvc)
        self.assertNotIn("jit_module.script =", rvc)


if __name__ == "__main__":
    unittest.main()
