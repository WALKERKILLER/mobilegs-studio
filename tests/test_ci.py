import runpy
import unittest
from pathlib import Path

scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/ci-scope.py"))


class ScopeTests(unittest.TestCase):
    def test_lanes(self):
        lanes = scope["lanes"]
        all_lanes = scope["LANES"]
        self.assertEqual(lanes(["docs/roadmap.md"]), set())
        self.assertEqual(lanes(["admin/src/main.tsx"]), {"admin"})
        self.assertEqual(
            lanes(["mobile/pubspec.lock", "worker/pipeline.py"]), {"backend", "mobile"}
        )
        self.assertEqual(lanes(["worker/viewer-tools.js"]), {"backend", "mobile"})
        self.assertEqual(lanes(["scripts/bootstrap-worker.sh"]), {"backend"})
        self.assertEqual(lanes(["server/api.py"]), all_lanes)
        self.assertEqual(lanes([], full=True), all_lanes)

    def test_delivery(self):
        delivery = scope["delivery"]
        self.assertFalse(delivery(["mobile/lib/capture.dart", "admin/src/main.tsx"]))
        self.assertFalse(delivery([".github/workflows/ci.yml"]))
        self.assertTrue(delivery(["mobile/android/app/build.gradle.kts"]))
        self.assertTrue(delivery(["mobile/pubspec.lock"]))
        self.assertTrue(delivery(["worker/package-lock.json"]))
        self.assertTrue(delivery(["scripts/package-services.sh"]))
        self.assertTrue(delivery(["scripts/android-build-tools.sh"]))
        self.assertTrue(delivery([".github/workflows/release-candidate.yml"]))
        self.assertTrue(delivery([], full=True))

    def test_promotion(self):
        allow = scope["promotion_allowed"]
        repo = "example/mobilegs"

        def source(branch, owner):
            return {
                "base": {"ref": "main"},
                "head": {"ref": branch, "repo": {"full_name": owner}},
            }

        self.assertTrue(allow(source("dev", repo), repo))
        self.assertFalse(allow(source("dev", "fork/mobilegs"), repo))
        self.assertFalse(allow(source("feature/capture", repo), repo))
        self.assertTrue(allow(None, repo))
