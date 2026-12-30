"""Packaging contracts; fake build/sign/open boundaries never launch an app."""
import json
import os
import plistlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class NativeBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native bundle ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = self.root / "MortimerHost"
        (self.package / "scripts").mkdir(parents=True)
        original = Path(__file__).resolve().parents[2] / "macos/MortimerHost/scripts/bundle.sh"
        self.script = self.package / "scripts/bundle.sh"
        self.script.write_bytes(original.read_bytes())
        self.products = self.package / ".build/debug"
        self.products.mkdir(parents=True)
        (self.products / "MortimerHost").write_bytes(b"synthetic executable")
        resource = self.products / "JarvisKit_JarvisKit.bundle"
        resource.mkdir()
        (resource / "fixture.json").write_text('{"synthetic":true}')
        self.framework = self.products / "WebRTC.framework"
        version = self.framework / "Versions/A"
        version.mkdir(parents=True)
        (version / "WebRTC").write_bytes(b"synthetic pinned framework")
        (self.framework / "Versions/Current").symlink_to("A")
        (self.framework / "WebRTC").symlink_to("Versions/Current/WebRTC")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.jsonl"
        # `security` is faked too (2026-09-30): bundle.sh asks the keychain
        # for the local signing identity, and on a Mac that has one the real
        # tool made these contracts depend on the developer's keychain. The
        # fake reports no identity unless BUNDLE_TEST_IDENTITY names one, and
        # is not logged, so the command lists below stay the build/sign/open
        # boundary.
        boundary = '''import json,os,pathlib,sys
name=pathlib.Path(sys.argv[0]).name
if name=='security':
    identity=os.environ.get('BUNDLE_TEST_IDENTITY','')
    if identity: print('  1) AE46E6C82B42551214374D186D53B5D7B35A4195 "'+identity+'"')
    sys.exit(0)
with open(os.environ['BUNDLE_TEST_LOG'],'a') as log:
    log.write(json.dumps([name,*sys.argv[1:]])+'\\n')
failure=os.environ.get('BUNDLE_TEST_FAILURE')
if failure=='build' and name=='swift': sys.exit(61)
if name=='codesign':
    if failure=='verify' and '--verify' in sys.argv: sys.exit(62)
    if '--sign' in sys.argv:
        if failure=='framework-sign' and sys.argv[-1].endswith('.framework'): sys.exit(63)
        if failure=='app-sign' and sys.argv[-1].endswith('.app'): sys.exit(64)
'''
        for name in ["swift", "codesign", "open", "security"]:
            path = self.bin / name
            path.write_text("#!" + sys.executable + "\n" + boundary)
            path.chmod(0o755)
        self.app = self.package / ".build/MortimerHost.app"
        # The new app is signed and verified here, then swapped into place.
        self.staged = self.package / ".build/bundling/MortimerHost.app"

    def run_bundle(self, failure="", configuration="debug", **overrides):
        env = {**os.environ, "PATH": str(self.bin) + ":/usr/bin:/bin",
               "BUNDLE_TEST_LOG": str(self.log), "BUNDLE_TEST_FAILURE": failure,
               "BUNDLE_TEST_IDENTITY": "",
               "MORTIMER_SOURCE_REVISION": "unknown", "MORTIMER_CANDIDATE_FINGERPRINT": "unknown", "MORTIMER_BUNDLE_LAUNCH": "1"}
        env.update(overrides)
        result = subprocess.run(["/bin/bash", str(self.script), configuration], env=env,
                                capture_output=True, text=True, timeout=20)
        commands = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, commands

    def test_runtime_and_resources_are_embedded_and_signed_before_launch(self):
        result, commands = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        embedded = self.app / "Contents/MacOS/WebRTC.framework"
        self.assertEqual((embedded / "WebRTC").read_bytes(), b"synthetic pinned framework")
        self.assertTrue((embedded / "Versions/Current").is_symlink())
        self.assertTrue((embedded / "WebRTC").resolve().is_relative_to(self.app.resolve()))
        self.assertTrue((self.app / "Contents/MacOS/JarvisKit_JarvisKit.bundle/fixture.json").is_file())
        self.assertEqual(commands, [
            ["swift", "build", "-c", "debug"],
            ["codesign", "--force", "--sign", "-", str(self.staged / "Contents/MacOS/WebRTC.framework")],
            ["codesign", "--force", "--sign", "-", str(self.staged)],
            ["codesign", "--verify", "--deep", "--strict", str(self.staged)],
            ["open", str(self.app)],
        ])

    def test_local_signing_identity_is_used_when_the_keychain_has_one(self):
        result, commands = self.run_bundle(BUNDLE_TEST_IDENTITY="Mortimer Local Code Signing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["codesign", "--force", "--sign", "Mortimer Local Code Signing", str(self.staged / "Contents/MacOS/WebRTC.framework")], commands)
        self.assertIn(["codesign", "--force", "--sign", "Mortimer Local Code Signing", str(self.staged)], commands)
        self.assertNotIn("signing ad hoc", result.stderr)

    def test_without_an_identity_signing_falls_back_to_ad_hoc_with_a_note(self):
        result, commands = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["codesign", "--force", "--sign", "-", str(self.staged)], commands)
        self.assertIn("setup_signing_identity.sh", result.stderr)

    def test_release_provenance_is_embedded_without_launching_the_app(self):
        revision = "a" * 40
        result, commands = self.run_bundle(MORTIMER_SOURCE_REVISION=revision, MORTIMER_CANDIDATE_FINGERPRINT="b" * 64, MORTIMER_BUNDLE_LAUNCH="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertEqual(info["MortimerSourceRevision"], revision)
        self.assertEqual(info["MortimerCandidateFingerprint"], "b" * 64)
        self.assertEqual(info["MortimerBuildConfiguration"], "debug")
        self.assertNotIn("open", [command[0] for command in commands])
        self.assertIn(["codesign", "--verify", "--deep", "--strict", str(self.staged)], commands)

    def test_build_sandbox_disablement_is_opt_in_and_explicit(self):
        result, commands = self.run_bundle(MORTIMER_SWIFT_BUILD_DISABLE_SANDBOX="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands[0], [
            "swift", "build", "-c", "debug", "--disable-sandbox",
        ])

    def test_release_bundle_build_disables_dsym_generation(self):
        release_products = self.package / ".build/release"
        release_products.mkdir()
        (release_products / "MortimerHost").write_bytes(b"release executable")
        framework = release_products / "WebRTC.framework"
        framework.mkdir()
        (framework / "WebRTC").write_bytes(b"release framework")

        result, commands = self.run_bundle(
            configuration="release", MORTIMER_BUNDLE_LAUNCH="0",
            MORTIMER_SWIFT_BUILD_DISABLE_SANDBOX="1",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands[0], [
            "swift", "build", "-c", "release", "-debug-info-format", "none",
            "--disable-sandbox",
        ])
        self.assertTrue((self.app / "Contents/MacOS/MortimerHost").is_file())
        self.assertNotIn("open", [command[0] for command in commands])

    def test_location_usage_is_declared(self):
        # Phase 2 D4 (MORTIMER_VOICE_WORKFLOWS_PLAN.md D-L6): CoreLocation
        # refuses an app whose Info.plist has no location usage string.
        result, _ = self.run_bundle(MORTIMER_BUNDLE_LAUNCH="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertIn("where you are", info["NSLocationWhenInUseUsageDescription"])
        self.assertEqual(info["NSLocationUsageDescription"], info["NSLocationWhenInUseUsageDescription"])

    def test_invalid_source_identity_is_rejected_before_building(self):
        result, commands = self.run_bundle(MORTIMER_SOURCE_REVISION="<not-a-revision>")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(commands, [])
        self.assertFalse(self.app.exists())

    def test_missing_runtime_prevents_signing_and_launch(self):
        (self.framework / "Versions/A/WebRTC").unlink()
        result, commands = self.run_bundle()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing bundled WebRTC runtime", result.stderr)
        self.assertEqual([command[0] for command in commands], ["swift"])

    def test_build_failure_prevents_launch(self):
        result, commands = self.run_bundle("build")
        self.assertEqual(result.returncode, 61)
        self.assertEqual([command[0] for command in commands], ["swift"])

    def test_framework_or_app_signing_failure_prevents_launch(self):
        for failure, status in [("framework-sign", 63), ("app-sign", 64)]:
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                result, commands = self.run_bundle(failure)
                self.assertEqual(result.returncode, status)
                self.assertNotIn("open", [command[0] for command in commands])

    def test_signature_verification_failure_prevents_launch(self):
        result, commands = self.run_bundle("verify")
        self.assertEqual(result.returncode, 62)
        self.assertNotIn("open", [command[0] for command in commands])

    def install_current_app(self):
        self.app.mkdir(parents=True)
        (self.app / "current").write_text("the app in use")

    def test_a_failed_bundle_leaves_the_current_app(self):
        self.install_current_app()
        for failure in ["build", "framework-sign", "app-sign", "verify"]:
            with self.subTest(failure=failure):
                result, _ = self.run_bundle(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual([p.name for p in self.app.iterdir()], ["current"])

    def test_a_bundle_killed_while_signing_leaves_the_current_app(self):
        self.install_current_app()
        fake = self.bin / "codesign"
        fake.write_text("#!/bin/sh\nkill -9 $PPID\n")
        result, _ = self.run_bundle()
        self.assertEqual(result.returncode, -9)
        self.assertEqual([p.name for p in self.app.iterdir()], ["current"])
        fake.write_text("#!/bin/sh\n")   # and what it left behind does not stop the next one
        result, _ = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.app / "Contents/MacOS/MortimerHost").is_file())

    def test_the_new_app_replaces_the_current_one_in_one_step_or_not_at_all(self):
        original = self.script.read_text()
        for one_step in [True, False]:
            with self.subTest(one_step=one_step):
                self.script.write_text(original if one_step else original.replace("/usr/bin/python3", "false"))
                subprocess.run(["rm", "-rf", str(self.app)], check=True)
                self.install_current_app()
                self.log.unlink(missing_ok=True)
                result, commands = self.run_bundle()
                self.assertEqual(result.returncode == 0, one_step, result.stderr)
                self.assertEqual([p.name for p in self.app.iterdir()], ["Contents"] if one_step else ["current"])
                self.assertEqual("open" in [c[0] for c in commands], one_step)
                self.assertEqual(self.staged.exists(), not one_step)   # nothing lost either way

    def test_a_bundle_killed_right_after_the_swap_leaves_the_new_app_and_retries(self):
        self.install_current_app()
        original = self.script.read_text()
        self.script.write_text(original.replace('rm -rf "$HERE/.build/bundling"\nAPP=', 'kill -9 $$\nAPP='))
        self.assertEqual(self.run_bundle()[0].returncode, -9)
        self.assertTrue((self.app / "Contents/MacOS/MortimerHost").is_file())
        self.script.write_text(original)
        self.assertNotEqual(self.run_bundle("verify")[0].returncode, 0)
        self.assertTrue((self.app / "Contents/MacOS/MortimerHost").is_file())


if __name__ == "__main__":
    unittest.main()
