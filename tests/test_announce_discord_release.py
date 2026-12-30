import os
import unittest
from io import StringIO
from unittest.mock import patch

from scripts.announce_discord_release import main, notice

WEBHOOK = "https://discord.com/api/webhooks/123/fake-token"
ENV = {
    "DISCORD_RELEASE_WEBHOOK_URL": WEBHOOK,
    "PACKAGE_NAME": "hookstride-cli",
    "PACKAGE_VERSION": "1.2.3",
    "PACKAGE_REGISTRY": "pypi",
    "INSTALL_COMMAND": "pip install hookstride-cli==1.2.3",
    "RELEASE_URL": "https://pypi.org/project/hookstride-cli/1.2.3/",
    "RELEASE_TAG": "cli-v1.2.3",
    "GITHUB_API_URL": "https://api.github.com",
    "GITHUB_REPOSITORY": "owner/project",
    "GITHUB_SHA": "a" * 40,
    "GH_TOKEN": "test",
}


class FakeServices:
    def __init__(self):
        self.refs = set()
        self.posts = []
        self.calls = []
        self.discord_status = 200
        self.release = {"tag_name": ENV["RELEASE_TAG"], "body": "Faster release @everyone",
                        "draft": False, "published_at": "2026-01-01T00:00:00Z"}

    def __call__(self, method, url, headers=None, data=None, *, read_json=False):
        self.calls.append((method, url))
        if "/releases/tags/" in url and read_json:
            return 200, self.release
        if url.endswith("/git/refs") and method == "POST":
            if data["ref"] in self.refs:
                return 422, None
            self.refs.add(data["ref"])
            return 201, None
        if "/git/ref/" in url and method == "GET":
            ref = "refs/" + url.split("/git/ref/", 1)[1]
            return (200 if ref in self.refs else 404), None
        if url == WEBHOOK + "?wait=true" and headers is None and method == "POST":
            self.posts.append(data)
            if self.discord_status is None:
                raise TimeoutError(WEBHOOK)
            return self.discord_status, None
        raise AssertionError("unexpected request")


class AnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeServices()

    def test_embed_and_durable_duplicate_guard(self):
        self.assertIn("posted", notice(ENV, self.fake))
        self.assertIn("already claimed", notice(ENV, self.fake))
        self.assertEqual(len(self.fake.posts), 1)
        message = self.fake.posts[0]
        self.assertEqual(message["allowed_mentions"], {"parse": []})
        embed = message["embeds"][0]
        self.assertEqual(embed["title"], "hookstride-cli 1.2.3")
        self.assertEqual(embed["url"], ENV["RELEASE_URL"])
        self.assertIn(ENV["INSTALL_COMMAND"], embed["fields"][0]["value"])
        self.assertIn("Faster release", embed["description"])

    def test_different_sdk_publication_is_not_a_duplicate(self):
        notice(ENV, self.fake)
        notice(dict(ENV, PACKAGE_NAME="hookstride-sdk"), self.fake)
        self.assertEqual(len(self.fake.posts), 2)

    def test_missing_or_invalid_webhook_never_sends(self):
        self.assertIn("not configured", notice({}, self.fake))
        with self.assertRaisesRegex(ValueError, "invalid Discord webhook"):
            notice(dict(ENV, DISCORD_RELEASE_WEBHOOK_URL=WEBHOOK + "?thread_id=456"), self.fake)
        self.assertEqual(self.fake.calls, [])

    def test_unpublished_notes_never_claim_or_send(self):
        self.fake.release["draft"] = True
        with self.assertRaisesRegex(RuntimeError, "metadata unavailable"):
            notice(ENV, self.fake)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.fake.refs, set())

    def test_timeout_retains_claim_and_never_double_posts(self):
        self.fake.discord_status = None
        with self.assertRaises(TimeoutError):
            notice(ENV, self.fake)
        self.assertIn("already claimed", notice(ENV, self.fake))
        self.assertEqual(len(self.fake.posts), 1)

    def test_discord_rejection_is_nonretryable_after_claim(self):
        self.fake.discord_status = 429
        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            notice(ENV, self.fake)
        self.assertIn("already claimed", notice(ENV, self.fake))

    def test_long_unicode_notes_fit_embed(self):
        self.fake.release["body"] = "🚀" * 8000
        notice(ENV, self.fake)
        desc = self.fake.posts[0]["embeds"][0]["description"]
        self.assertLessEqual(len(desc.encode("utf-16-le")) // 2, 3600)
        self.assertTrue(desc.endswith("…"))

    def test_unexpected_error_does_not_leak_webhook(self):
        with patch.dict(os.environ, ENV), patch(
            "scripts.announce_discord_release.notice", side_effect=TimeoutError(WEBHOOK)
        ), patch("sys.stdout", new_callable=StringIO) as output:
            self.assertEqual(main(), 1)
        self.assertNotIn(WEBHOOK, output.getvalue())
