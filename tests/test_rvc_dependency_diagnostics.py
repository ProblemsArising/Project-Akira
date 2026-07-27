from __future__ import annotations

import unittest
from unittest.mock import patch

from audio import rvc as rvc_module


class RVCDependencyDiagnosticTests(unittest.TestCase):
    def test_dependency_error_names_nested_missing_module(self):
        missing = ModuleNotFoundError(
            "No module named 'numba.core.runtime'",
            name="numba.core.runtime",
        )

        with (
            patch.object(rvc_module, "import_module", side_effect=missing),
            patch.object(rvc_module, "_emit_rvc_traceback") as emit_traceback,
        ):
            with self.assertRaises(rvc_module.RVCDependencyError) as raised:
                rvc_module._default_loader_factory()

        emit_traceback.assert_called_once_with()
        self.assertIn("numba.core.runtime", str(raised.exception))
        self.assertIn("packaged RVC runtime", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
