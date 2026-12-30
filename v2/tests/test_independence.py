"""独立资源入口的关键边界；不使用模型替身冒充真实推理验收。"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from eyeguide.operations.assets import PROJECT, asset_path, require_ai_runtime

sys.path.insert(0, str(PROJECT/"scripts"))
from register_model_assets import link_file, write_owned


class IndependenceTests(unittest.TestCase):
    def test_asset_root_is_project_relative_not_working_directory(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EYEGUIDE_ASSET_DIR": ".local/example-assets"}):
            previous = Path.cwd()
            try:
                os.chdir(folder)
                self.assertEqual(asset_path("obstacles"), PROJECT/".local/example-assets/models/obstacles/yolo26n.pt")
            finally: os.chdir(previous)

    def test_registration_links_bytes_without_overwriting_source_or_existing_targets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"approved.bin"; source.write_bytes(b"owned-test-resource")
            target = root/"assets/linked.bin"
            info = link_file(source, target)
            self.assertTrue(target.samefile(source))
            self.assertEqual(info["method"], "hardlink")
            self.assertEqual(source.read_bytes(), b"owned-test-resource")
            other = root/"other.bin"; other.write_bytes(b"different")
            with self.assertRaises(ValueError): link_file(other, target)
            write_owned(root/"config.json", b"{}")
            with self.assertRaises(ValueError): write_owned(root/"config.json", b"different")
            self.assertEqual((root/"config.json").read_bytes(), b"{}")

    def test_another_interpreter_cannot_be_borrowed(self):
        with self.assertRaises(ValueError): require_ai_runtime(Path(sys.executable).parent/"another-python.exe")
