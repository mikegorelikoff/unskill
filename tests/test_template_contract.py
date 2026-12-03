import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skill_sdk import cli, workflow
from skill_sdk.runtime import Runtime


class TemplateContract(unittest.TestCase):
    def test_scaffold_and_routed_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"SKILL_SDK_RUN_SOCKET": ""}):
            root = Path(temp)
            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project",temp,*args]))
            sdk("init","--name","sample","--artifacts","docs","--model","local")
            sdk("create","post","--recipient","agent")
            skill = root/"skills/sample-post"
            template = skill/"templates/result.md"
            layout = template.read_text()
            payload = {"title":"Hiring","sections":[{"heading":"Tasks","points":["Build","Review"]}]}
            self.assertEqual(workflow.render(layout,payload),"# Hiring\n\n## Tasks\n\n- Build\n- Review\n")
            template.rename(skill/"templates/clients.md")
            config = skill/"config.kdl"
            with self.assertRaisesRegex(ValueError,"Missing workflow material"):
                sdk("check",str(skill))
            config.write_text(config.read_text().replace('templates/result.md','templates/{{audience}}.md'))
            other = skill/"templates/investors.md"
            other.write_text("Please write a post.")
            with self.assertRaisesRegex(ValueError,"placeholders"):
                sdk("check",str(skill))
            other.write_text("Investor update: {{title}}")
            rogue = skill/"templates/unused.md"
            rogue.write_text("{{title}}")
            with self.assertRaisesRegex(ValueError,"Unconnected"):
                sdk("check",str(skill))
            rogue.unlink()
            sdk("check",str(skill))
            runtime = Runtime(root)
            with patch.object(runtime,"pack",return_value=(skill,workflow.load(skill))):
                for audience, expected in [("clients","# Hiring"),("investors","Investor update: Hiring")]:
                    run = runtime.start("sample-post","announce",initial={"audience":audience})
                    self.assertEqual(runtime.context(run)["output_template"]["path"],f"templates/{audience}.md")
                    with self.assertRaisesRegex(ValueError,"--data"):
                        runtime.submit(run,"draft",text="unstructured")
                    result = runtime.submit(run,"draft",data={**payload,"audience":"other"})
                    self.assertTrue(result["candidate"]["text"].startswith(expected))
