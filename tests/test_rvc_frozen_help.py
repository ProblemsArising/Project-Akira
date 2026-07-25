from __future__ import annotations

import builtins
import os
import unittest
from unittest.mock import patch

from audio import rvc as rvc_module


class FrozenRVCHelpBuiltinTests(unittest.TestCase):
    def test_restores_help_when_site_builtin_is_missing(self):
        had_help = hasattr(builtins, "help")
        original_help = getattr(builtins, "help", None)

        if had_help:
            delattr(builtins, "help")

        try:
            self.assertFalse(hasattr(builtins, "help"))
            rvc_module._ensure_help_builtin()
            self.assertTrue(hasattr(builtins, "help"))
            self.assertTrue(callable(builtins.help))
        finally:
            if had_help:
                builtins.help = original_help
            elif hasattr(builtins, "help"):
                delattr(builtins, "help")

    def test_diagnostic_traceback_is_opt_in(self):
        with (
            patch.dict(os.environ, {}, clear=False),
            patch.object(rvc_module.traceback, "print_exc") as print_exc,
        ):
            os.environ.pop("AKIRA_RVC_TRACEBACK", None)
            rvc_module._emit_rvc_traceback()
            print_exc.assert_not_called()

            os.environ["AKIRA_RVC_TRACEBACK"] = "1"
            rvc_module._emit_rvc_traceback()
            print_exc.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
