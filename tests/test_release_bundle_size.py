from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReleaseBundleSizeTests(unittest.TestCase):

    def test_torch_testing_runtime_root_is_preserved(self):
        spec = (ROOT / "ProjectAkira.spec").read_text(encoding="utf-8")
        self.assertIn('"torch.testing"', spec)
        self.assertNotIn('    "torch.testing",\n    "torch.utils.tensorboard"', spec)

    def test_spec_does_not_collect_duplicate_nvidia_runtime_packages(self):
        spec = (ROOT / "ProjectAkira.spec").read_text(encoding="utf-8")
        binaries_block = re.search(
            r"binaries\s*=\s*\[\].*?hiddenimports\s*=",
            spec,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(binaries_block)
        text = binaries_block.group(0)
        self.assertNotIn('"nvidia.cublas"', text)
        self.assertNotIn('"nvidia.cudnn"', text)
        self.assertNotIn('"nvidia.cuda_runtime"', text)

    def test_spec_relies_on_official_torch_and_numba_hooks(self):
        spec = (ROOT / "ProjectAkira.spec").read_text(encoding="utf-8")
        binaries_block = re.search(
            r"binaries\s*=\s*\[\].*?hiddenimports\s*=",
            spec,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(binaries_block)
        self.assertNotIn('"torch"', binaries_block.group(0))

        hidden_block = re.search(
            r"for package in \(.*?hiddenimports \+=.*?excludes\s*=",
            spec,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(hidden_block)
        self.assertNotIn('    "numba",', hidden_block.group(0))
        self.assertIn("collect_numba_runtime_submodules", spec)
        self.assertIn('name.startswith("numba.tests.")', spec)
        self.assertIn('name.startswith("numba.cuda.tests.")', spec)

    def test_development_only_module_trees_are_excluded(self):
        spec = (ROOT / "ProjectAkira.spec").read_text(encoding="utf-8")
        for module in (
            "numba.tests",
            "numba.cuda.tests",
            "fairseq.examples",
            "fairseq.test_utils",
            "torch.utils.tensorboard",
        ):
            self.assertIn(f'"{module}"', spec)


if __name__ == "__main__":
    unittest.main()
