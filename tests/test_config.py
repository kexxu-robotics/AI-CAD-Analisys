import os
import unittest
from pathlib import Path
from unittest.mock import patch

from api.src.config import Settings


class SettingsTests(unittest.TestCase):
    def test_visual_comparison_needs_no_env_file(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)
        self.assertEqual(settings.BINARY_PATH, Path("/app/engine_bin"))
        self.assertEqual(settings.TMP_DIR, Path("tmp"))
        self.assertEqual(settings.CORS_ORIGINS, ["*"])
        self.assertEqual(settings.VLM_BASE_URL, "")
        self.assertEqual(settings.VLM_MODEL, "")


if __name__ == "__main__":
    unittest.main()
