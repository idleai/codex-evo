import unittest

from verify_idle_ci import reviewed_dalek_build
from verify_idle_ci import ubuntu_runner_fields


class LinuxRoutingTests(unittest.TestCase):
    def test_literal_and_fallback_runner_labels_are_rejected(self):
        for field in (
            "    runs-on: ubuntu-latest",
            "    runs-on: [ubuntu-24.04]",
            "    runs-on: &linux >-\n      ${{ vars.IDLE_LINUX_RUNNER || 'ubuntu-24.04' }}",
        ):
            with self.subTest(field=field):
                self.assertEqual(ubuntu_runner_fields(field), [field.strip()])

    def test_machine_selector_is_distinct_from_the_job_container_or_step(self):
        text = "    runs-on: ${{ vars.IDLE_HOSTED_LINUX_RUNNER }}\n    steps:\n      - run: echo ubuntu-latest\n"
        self.assertEqual(ubuntu_runner_fields(text), [])


class DalekBuildTests(unittest.TestCase):
    versions = {"4.1.3", "5.1.0"}
    module = """nightly_rust.toolchain(
    versions = ["nightly/2026-08-20"],
)
toolchains.toolchain(
    version = "1.95.0",
)
"""

    def test_only_the_default_product_toolchains_must_be_stable(self):
        self.assertTrue(reviewed_dalek_build(self.versions, "1.95.0", self.module))
        self.assertFalse(reviewed_dalek_build(self.versions, "nightly", self.module))
        nightly_module = self.module.replace("1.95.0", "nightly")
        self.assertFalse(reviewed_dalek_build(self.versions, "1.95.0", nightly_module))
        self.assertFalse(reviewed_dalek_build(self.versions, "1.95.0", ""))

    def test_downgrades_prereleases_and_stale_exceptions_require_review(self):
        for versions in ({"4.1.3", "5.0.0"}, {"4.1.3", "5.1.0-rc.1"}, {"5.1.0"}):
            with self.subTest(versions=versions):
                self.assertFalse(reviewed_dalek_build(versions, "1.95.0", self.module))
