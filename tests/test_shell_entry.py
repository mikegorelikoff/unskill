from pathlib import Path
import subprocess
import tempfile
import unittest

from skill_sdk import cli, workflow


class ShellEntryTest(unittest.TestCase):
    def test_scaffold_and_check_use_local_shell(self):
        with tempfile.TemporaryDirectory() as temp:
            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project",temp,*args]))
            sdk("init","--name","test","--artifacts","docs","--model","local")
            skill = Path(sdk("create","vacancy")["source"])
            entry = skill / "scripts/test-vacancy.sh"
            subprocess.run(["/bin/sh","-n",entry],check=True)
            self.assertTrue(entry.stat().st_mode & 0o111)
            instructions = skill / "SKILL.md"
            self.assertIn("./scripts/test-vacancy.sh activate",instructions.read_text())
            self.assertFalse((skill/"scripts/test-vacancy.py").exists())
            workflow.load(skill,authoring=True)
            instructions.write_text("Run .skill-sdk/bin/sdk activate")
            with self.assertRaisesRegex(ValueError,"skill-local"):
                workflow.load(skill,authoring=True)
