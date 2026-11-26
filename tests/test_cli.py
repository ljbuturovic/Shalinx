from contextlib import redirect_stdout
from importlib.metadata import version
from io import StringIO
import sys
import unittest
from unittest.mock import patch

from shalinx.cli import main


class CliTests(unittest.TestCase):
    def test_version_exits_without_importing_gui(self):
        output = StringIO()
        with patch.dict(sys.modules, {"shalinx.gui": None}), redirect_stdout(output):
            result = main(["--version"])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue(), f"shalinx {version('shalinx')}\n")


if __name__ == "__main__":
    unittest.main()
