import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_sdk import cli


class ChatReviewTest(unittest.TestCase):
    def test_revision_and_unfreeze_require_fresh_chat_decisions(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "SKILL_SDK_RUN_SOCKET": "", "SKILL_SDK_REVIEW_SOCKET": ""
        }):
            root = Path(temp)

            def sdk(*args):
                parser = cli.command_parser(None)
                return cli.dispatch(parser.parse_args(["--project", temp, *args]))

            sdk("init", "--name", "team", "--artifacts", "docs", "--model", "local")
            doc = ("team-demo", "section:purpose")
            body = root / "input.md"
            body.write_text("First draft")
            draft = ("author", "draft", *doc, "--title", "Purpose", "--file", str(body))
            first = sdk(*draft)
            body.write_text("Second draft")
            second = sdk(*draft)

            def reply(view):
                return sdk(*view["after_explicit_reply"][:-1], "I approve")

            with self.assertRaises(ValueError):
                reply(first)
            self.assertIn("?", second["question"])
            accepted = reply(second)
            self.assertEqual(accepted["status"], "frozen")
            self.assertIn("next", accepted)
            self.assertNotIn("after_explicit_reply", accepted)
            self.assertEqual(reply(second)["status"], "frozen")
            with self.assertRaises(ValueError):
                sdk(*draft)
            reply(sdk("author", "unfreeze", *doc))
            with self.assertRaises(ValueError):
                reply(second)
