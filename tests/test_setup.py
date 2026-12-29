"""Offline checks for model selection and verified model installation."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from controller import settings
from setup import downloads, model_settings, setup_models


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "FILE", self.root / "settings.json"))

    def test_select_local_model_and_keep_other_settings(self):
        settings.save(hunt_talk="Quiet")
        folder = self.root / "my vision model"
        folder.mkdir()
        (folder / "model.gguf").write_bytes(b"GGUFmodel")
        self.assertEqual(model_settings.installed(self.root), [])
        with self.assertRaises(ValueError):
            model_settings.save_model(str(folder), "auto", "auto")
        (folder / "mmproj.gguf").write_bytes(b"GGUFprojector")
        self.assertEqual(model_settings.installed(self.root), [folder.name])
        model_settings.save_model(str(folder), "Vulkan0", "cpu")
        self.assertEqual(model_settings.model_directory(), folder)
        self.assertEqual(model_settings.model_device(), "Vulkan0")
        self.assertEqual(model_settings.vision_provider(), "cpu")
        self.assertEqual(settings.load()["hunt_talk"], "Quiet")

    def test_default_and_invalid_choices(self):
        self.assertEqual(model_settings.model_directory(), model_settings.MODELS / "qwen3.5-9b")
        for values in (("", "", "auto"), ("model", "auto", "bogus"), ("missing", "auto", "cpu")):
            with self.assertRaises(ValueError):
                model_settings.save_model(*values)
        self.assertFalse(settings.FILE.exists())

    def test_install_pair_together_and_reuse_local_files(self):
        folder = self.root / model_settings.DEFAULT_MODEL
        self.enterContext(patch.object(setup_models, "MODELS", self.root))
        self.enterContext(patch.object(setup_models, "model_directory", return_value=folder))
        self.enterContext(patch.object(setup_models, "install_runtime"))
        self.enterContext(patch.object(setup_models, "install"))

        def download(target, source, progress):
            target.write_bytes(b"GGUF")
            if target.name == "mmproj.gguf":
                raise OSError("interrupted")

        with patch.object(setup_models, "download", side_effect=download):
            with self.assertRaises(OSError):
                setup_models.install_hunt()
        self.assertFalse(folder.exists())
        with patch.object(setup_models, "download", side_effect=lambda path, *_: path.write_bytes(b"GGUF")) as fetch:
            setup_models.install_hunt()
            setup_models.install_hunt()
            self.assertEqual(fetch.call_count, 2)
            (folder / "model.gguf").write_bytes(b"private")
            with self.assertRaises(ValueError):
                setup_models.install_hunt()
            self.assertEqual((folder / "model.gguf").read_bytes(), b"private")

    def test_runtime_extraction_only_installs_server_and_dependencies(self):
        import zipfile

        archive = self.root / "package.zip"
        with zipfile.ZipFile(archive, "w") as package:
            for name in ("llama-server.exe", "ggml.dll", "LICENSE-foo", "other.exe"):
                package.writestr("build/" + name, b"synthetic")
        stage = self.root / "stage"
        stage.mkdir()
        setup_models.unpack_runtime(archive, stage, "llama-server.exe")
        self.assertEqual({p.name for p in stage.iterdir()}, {"llama-server.exe", "ggml.dll", "LICENSE-foo"})

    def test_cuda_detection_checks_driver_and_gpu(self):
        for report, expected in ((b"621.47, 12.0", True), (b"580.1, 7.5", True),
                                 (b"580.1, 6.1", False), (b"575, 9.0", False), (b"N/A", False)):
            with self.subTest(report=report), patch.object(setup_models.subprocess, "run",
                                                          return_value=Mock(stdout=report)):
                self.assertEqual(setup_models.supports_cuda(), expected)
        with patch.object(setup_models.subprocess, "run", side_effect=FileNotFoundError):
            self.assertFalse(setup_models.supports_cuda())

    def test_auto_installs_cuda_only_for_compatible_hardware(self):
        for device, supported, expected in (("auto", True, 2), ("auto", False, 1),
                                            ("Vulkan0", True, 1), ("cpu", True, 1), ("CUDA0", False, 2)):
            with (
                self.subTest(device=device, supported=supported),
                patch.object(setup_models, "model_device", return_value=device),
                patch.object(setup_models, "supports_cuda", return_value=supported),
                patch.object(setup_models, "install_packages") as install,
            ):
                setup_models.install_runtime()
                self.assertEqual(install.call_count, expected)
                self.assertEqual(install.call_args_list[0].args[0], model_settings.RUNTIME)
                if expected == 2:
                    self.assertEqual(install.call_args.args[0], model_settings.CUDA_RUNTIME)
                    self.assertEqual(len(install.call_args.args[1]), 2)

    def test_failed_cuda_download_leaves_no_partial_runtime(self):
        import zipfile

        def download(target, source, progress):
            if target.name.endswith("-cudart"):
                raise setup_models.ModelInstallError("Synthetic checksum failure")
            with zipfile.ZipFile(target, "w") as archive:
                archive.writestr(model_settings.RUNTIME.name, b"synthetic")

        runtime = self.root / "cuda" / model_settings.RUNTIME.name
        self.enterContext(patch.object(setup_models, "MODELS", self.root))
        self.enterContext(patch.object(setup_models, "RUNTIME", self.root / "vulkan" / runtime.name))
        self.enterContext(patch.object(setup_models, "CUDA_RUNTIME", runtime))
        self.enterContext(patch.object(setup_models, "download", side_effect=download))
        self.enterContext(patch.object(setup_models, "supports_cuda", return_value=True))
        self.assertIn("Using Vulkan", setup_models.install_runtime())
        self.assertFalse(runtime.parent.exists())
        self.assertTrue(setup_models.RUNTIME.is_file())
        with patch.object(setup_models, "model_device", return_value="CUDA0"):
            with self.assertRaises(setup_models.ModelInstallError):
                setup_models.install_runtime()

    def test_bad_source_cannot_request_or_write(self):
        data = downloads.sources()
        data["models"][downloads.DEPTH]["url"] = "file:///example"
        (self.root / "downloads.json").write_text(json.dumps(data))
        with patch.object(downloads, "ROOT", self.root), patch.object(setup_models.requests, "get") as get:
            with self.assertRaises(ValueError):
                setup_models.install(self.root)
            get.assert_not_called()
        self.assertFalse(list(self.root.glob("*.onnx")))

    def test_model_download_checks_each_file_and_preserves_existing_files(self):
        data = downloads.sources()
        downloaded = b"synthetic model data"
        digest = hashlib.sha256(downloaded).hexdigest()
        for model in data["models"].values():
            model["sha256"] = digest
        with patch.object(setup_models, "sources", return_value=data), patch.object(setup_models.requests, "get") as get:
            response = get.return_value.__enter__.return_value
            response.url = "https://example.invalid/model"
            response.headers = {"Content-Length": str(len(downloaded))}
            response.iter_content.return_value = [b"unexpected"]
            with self.assertRaises(ValueError):
                setup_models.install(self.root)
            self.assertFalse(list(self.root.iterdir()))
            response.iter_content.return_value = [downloaded]
            events = []
            setup_models.install(self.root, events.append)
            self.assertEqual(len(events), 4)
            self.assertTrue(events[-1].startswith("Checking"))
            self.assertEqual(len(list(self.root.glob("*.onnx"))), 2)
            get.reset_mock()
            setup_models.install(self.root)
            get.assert_not_called()
            local = self.root / downloads.DEPTH
            local.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                setup_models.install(self.root)
            self.assertEqual(local.read_bytes(), b"keep")
            get.assert_not_called()
