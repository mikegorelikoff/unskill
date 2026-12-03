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

    def test_one_reply_covers_only_the_exact_included_sections(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "SKILL_SDK_RUN_SOCKET": "", "SKILL_SDK_REVIEW_SOCKET": ""
        }):
            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project",temp,*args]))
            sdk("init","--name","team","--artifacts","docs","--model","local")
            def author(op,*args):
                return sdk("author",op,"team-demo",*args)
            def draft(key,text):
                body = Path(temp)/"input.md"
                body.write_text(text)
                return author("draft",key,"--title",key,"--file",str(body))
            def approve(view):
                return sdk(*view["after_explicit_reply"][:-1],"I approve the displayed text.")
            included = ["section:salary","section:platform","section:language"]
            def assemble():
                return author("assemble","brief","--title","Brief",
                              *[arg for key in included for arg in ("--basis",key)])
            salary = draft(included[0],"Ask about salary.")
            approve(salary)
            draft(included[1],"Ask about platform.")
            draft(included[2],"Ask about language.")
            draft("section:later","Save for later.")
            first = assemble()
            self.assertEqual(first["sha256"],assemble()["sha256"])
            draft(included[2],"Ask about language first.")
            with self.assertRaisesRegex(ValueError,"changed"):
                approve(first)
            self.assertEqual(author("show",included[1])["status"],"pending")
            current = assemble()
            approve(current)
            approve(current)
            self.assertEqual(assemble()["status"],"frozen")
            self.assertEqual(author("show","section:later")["status"],"pending")
            for key in included:
                self.assertEqual(author("show",key)["status"],"frozen")
            self.assertEqual(draft("ux","Use the approved brief.")["status"],"pending")
