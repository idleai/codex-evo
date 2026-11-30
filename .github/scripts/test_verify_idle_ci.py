import unittest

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
