import unittest

from production_candidate import build_go_receipt, build_receipt


class ProductionReceiptTest(unittest.TestCase):
    sha = "a" * 40
    digest = "sha256:" + "b" * 64
    repo = "quarj0/webhook-reliability-api"
    env = {
        "GITHUB_REPOSITORY": repo,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": sha,
        "GITHUB_RUN_ID": "17",
        "GITHUB_RUN_ATTEMPT": "2",
    }
    result = f"ci-{sha}-17-2: digest: {digest} size: 123\n"

    def test_receipt_binds_registry_digest_to_revision_and_attempt(self):
        receipt = build_receipt(self.env, self.sha, "layers already exist\n" + self.result)
        self.assertEqual(
            receipt["image"], "ghcr.io/quarj0/hookstride-production-django@" + self.digest
        )
        self.assertEqual(
            (receipt["revision"], receipt["run_id"], receipt["run_attempt"]), (self.sha, 17, 2)
        )

    def test_rejects_stale_checkout_forks_and_non_main_events(self):
        for key, value in [
            ("GITHUB_REPOSITORY", "other/webhook-reliability-api"),
            ("GITHUB_REF", "refs/heads/backend-dev"),
            ("GITHUB_EVENT_NAME", "pull_request"),
            ("GITHUB_RUN_ATTEMPT", "0"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_receipt({**self.env, key: value}, self.sha, self.result)
        with self.assertRaises(ValueError):
            build_receipt(self.env, "c" * 40, self.result)

    def test_rejects_missing_duplicated_or_wrong_attempt_digest(self):
        for push_output in ("", self.result * 2, self.result.replace("-17-2:", "-17-1:")):
            with self.subTest(push_output=push_output), self.assertRaises(ValueError):
                build_receipt(self.env, self.sha, push_output)

    def test_go_receipt_binds_both_images_to_the_same_exact_attempt(self):
        go = f"ci-{self.sha}-17-2-go: digest: {self.digest} size: 123\n"
        egress_digest = "sha256:" + "d" * 64
        egress = f"ci-{self.sha}-17-2-go_egress: digest: {egress_digest} size: 456\n"
        receipt = build_go_receipt(self.env, self.sha, {"go": go, "go_egress": egress})
        self.assertEqual(receipt["kind"], "go-runtime-image-set")
        self.assertEqual(
            receipt["images"],
            {
                "go": "ghcr.io/quarj0/hookstride-production-go@" + self.digest,
                "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@" + egress_digest,
            },
        )
        self.assertEqual(
            (receipt["revision"], receipt["run_id"], receipt["run_attempt"]), (self.sha, 17, 2)
        )
        for outputs in (
            {"go": go},
            {"go": go, "go_egress": go},
            {"go": go * 2, "go_egress": egress},
            {"go": go, "go_egress": egress.replace("-17-2-", "-17-1-")},
            {"go": go, "go_egress": egress, "other": go},
        ):
            with self.subTest(outputs=outputs), self.assertRaises(ValueError):
                build_go_receipt(self.env, self.sha, outputs)
        with self.assertRaises(ValueError):
            build_go_receipt(
                {**self.env, "GITHUB_REF": "refs/heads/backend-dev"},
                self.sha,
                {"go": go, "go_egress": egress},
            )
