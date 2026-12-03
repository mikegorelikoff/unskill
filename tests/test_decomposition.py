import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skill_sdk import cli
from skill_sdk.project import entry_document


class DecompositionTest(unittest.TestCase):
    def test_authoring_and_build_share_the_approved_plan(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"SKILL_SDK_RUN_SOCKET": "", "SKILL_SDK_REVIEW_SOCKET": ""}):
            root = Path(temp)
            name = "studio-post"

            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project", temp, *args]))

            def author(op, *args):
                return sdk("author", op, name, *args)

            def approve(view):
                return sdk(*view["after_explicit_reply"][:-1], "I approve this version.")

            def draft(key, body, *basis):
                path = root / "input.md"
                path.write_text(body)
                return author("draft", key, "--title", key, "--file", str(path),
                              *[arg for ref in basis for arg in ("--basis", ref)])

            sdk("init", "--name", "studio", "--artifacts", "docs", "--model", "local")
            skill = Path(sdk("create", "post", "--recipient", "agent")["source"])
            with self.assertRaisesRegex(ValueError, "brief"):
                sdk("build", str(skill))
            draft("section:purpose", "Return one document.")
            approve(author("assemble", "brief", "--title", "Brief", "--basis", "section:purpose"))
            for key in ("ux", "architecture", "story:create", "story:revise"):
                approve(draft(key, "Create or revise the requested document."))
            approve(draft("source", "Prepare the requested document.", "story:create", "story:revise"))
            with self.assertRaisesRegex(ValueError, "personalization"):
                draft("map", "Choose then draft.")
            approve(draft("personalization", "Keep this source passage literal."))
            approve(draft("map", "Choose then draft."))
            self.assertEqual(author("status")["next_stage"], "decomposition")
            with self.assertRaisesRegex(ValueError, "decomposition"):
                draft("step:draft", "Prepare the answer.")
            plan = """```kdl
step "choose" "story:create" result="Audience" recipient="agent"
step "draft" "story:create" "story:revise" result="Document" recipient="agent" template="templates/result.md"
binding "steps/draft.md" "audience" source="User selection"
binding "templates/result.md" "title" source="User title"
binding "templates/result.md" "sections[]" source="Confirmed facts"
binding "templates/result.md" "sections[].heading" source="Section name"
binding "templates/result.md" "sections[].points[]" source="Section facts"
```"""
            with self.assertRaisesRegex(ValueError, "story:revise"):
                draft("decomposition", plan.replace(' "story:revise"', ''))
            approve(draft("decomposition", plan))
            with self.assertRaisesRegex(ValueError, "Step order differs"):
                sdk("build", str(skill))
            with self.assertRaisesRegex(ValueError, "step:choose"):
                draft("final", "Return the document.")
            config = skill / "config.kdl"
            config.write_text(config.read_text().replace('step "draft"', 'step "choose" recipient="agent" instructions="steps/choose.md"\nstep "draft"'))
            (skill / "steps/choose.md").write_text("Select the audience the user named.")
            (skill / "SKILL.md").write_text(entry_document(name, "Prepare a post.", ["choose", "draft"]))
            for key in ("step:choose", "step:draft", "final"):
                approve(draft(key, "Pass the checked output to the agent."))
            template = skill / "templates/result.md"
            layout = template.read_text()
            template.write_text(layout + "{{unapproved}}")
            with self.assertRaisesRegex(ValueError, "unapproved"):
                sdk("build", str(skill))
            template.write_text(layout)
            approve(author("handoff"))
            self.assertEqual(author("status")["next_stage"], "build")
            self.assertIn("package", author("handoff"))
