import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class DatabasePathTests(unittest.TestCase):
    def test_frozen_app_stores_database_next_to_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "LineagePlus.exe"
            with (
                patch.object(main.sys, "frozen", True, create=True),
                patch.object(main.sys, "executable", str(executable)),
            ):
                self.assertEqual(
                    main._database_path(),
                    executable.resolve().with_name("family-tree.lineage"),
                )

    def test_source_app_stores_database_next_to_source(self):
        with patch.object(main.sys, "frozen", False, create=True):
            self.assertEqual(
                main._database_path(),
                Path(main.__file__).resolve().with_name("family-tree.lineage"),
            )


if __name__ == "__main__":
    unittest.main()
