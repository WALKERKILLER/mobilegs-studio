import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from scripts import release


class ReleaseTests(unittest.TestCase):
    def test_android_versions_increase_through_rc_and_patch_rollover(self):
        self.assertEqual(release.version("v0.1.0-rc.1"), ("0.1.0", 10001))
        self.assertLess(
            release.version("v0.1.0-rc.99")[1], release.version("v0.1.1-rc.1")[1]
        )
        for invalid in (
            "v0.1.0",
            "v0.1.0-rc.0",
            "v0.1.0-rc.100",
            "v0.01.0-rc.1",
            "v0.1.0-rc.1/other",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                release.version(invalid)

    def test_stable_requires_public_candidate(self):
        with (
            patch.object(
                release, "release", return_value={"isDraft": True, "isPrerelease": True}
            ),
            self.assertRaisesRegex(ValueError, "published RC"),
        ):
            release.checked_candidate("v0.1.0-rc.1", Path("."), stable=True)

    def test_tag_is_peeled_and_must_match_frozen_sha(self):
        sha = "a" * 40
        ref = "refs/tags/v0.1.0"
        with patch.object(
            release, "run", return_value=f"{'b' * 40}\t{ref}\n{sha}\t{ref}^{{}}"
        ):
            release.check_tag("v0.1.0", sha, published=True)
            with self.assertRaisesRegex(ValueError, "does not point"):
                release.check_tag("v0.1.0", "b" * 40)
        with (
            patch.object(release, "run", return_value=""),
            self.assertRaises(ValueError),
        ):
            release.check_tag("v0.1.0", sha, published=True)

    def test_interrupted_upload_resumes_only_matching_draft(self):
        sha = "a" * 40
        tag = "v0.1.0-rc.1"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for filename in release.asset_names(tag):
                (directory / filename).write_text(filename)
            assets = [
                {
                    "name": f,
                    "state": "uploaded",
                    "digest": "sha256:" + release.digest(directory / f),
                }
                for f in release.asset_names(tag)
            ]
            record = {
                "targetCommitish": sha,
                "isDraft": True,
                "isPrerelease": True,
                "assets": assets[:1],
            }

            def github(*args):
                self.assertEqual(
                    args,
                    (
                        "gh",
                        "release",
                        "upload",
                        tag,
                        *(directory / f for f in release.asset_names(tag)[1:]),
                    ),
                )
                record["assets"] = assets.copy()
                return ""

            with (
                patch.object(release, "check_tag"),
                patch.object(release, "release", return_value=record),
                patch.object(release, "run", side_effect=github),
            ):
                release.stage(tag, sha, directory, True, "test")
                release.stage(tag, sha, directory, True, "test")
                (directory / release.asset_names(tag)[0]).write_text("different binary")
                with self.assertRaisesRegex(ValueError, "conflicting assets"):
                    release.stage(tag, sha, directory, True, "test")

    def test_checksum_error_stops_before_android_tools(self):
        tag = "v0.1.0-rc.1"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for filename in release.asset_names(tag):
                (directory / filename).write_text("changed")
            with self.assertRaisesRegex(ValueError, "Invalid checksums"):
                release.verify(directory, "v0.1.0-rc.1")

    def test_abi_label_must_match_actual_flutter_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.apk"
            for variant in (*release.ABIS, "universal"):
                included = release.ABIS if variant == "universal" else [variant]
                with ZipFile(path, "w") as archive:
                    for abi in included:
                        for lib in ("libflutter.so", "libapp.so"):
                            archive.writestr(f"lib/{abi}/{lib}", b"fixture")
                release.check_abi(path, variant)
                with self.assertRaises(ValueError):
                    release.check_abi(
                        path, "arm64-v8a" if variant == "universal" else "universal"
                    )
            self.assertEqual(
                release.asset_names("v0.1.0"), release.asset_names("v0.1.0-rc.2")
            )
