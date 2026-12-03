from pathlib import Path
import subprocess
import tempfile
import unittest

from skill_sdk import cli, workflow


class PythonEntryTest(unittest.TestCase):
    def test_scaffold_and_check_use_local_python(self):
        with tempfile.TemporaryDirectory() as temp:
            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project",temp,*args]))
            sdk("init","--name","test","--artifacts","docs","--model","local")
            skill = Path(sdk("create","vacancy")["source"])
            entry = skill / "scripts/test-vacancy.py"
            subprocess.run(["python3",entry,"--help"],check=True,capture_output=True)
            self.assertNotIn("importlib", entry.read_text())
            self.assertTrue(entry.stat().st_mode & 0o111)
            instructions = skill / "SKILL.md"
            self.assertIn("python3 scripts/test-vacancy.py activate",instructions.read_text())
            self.assertFalse((skill/"scripts/test-vacancy.sh").exists())
            workflow.load(skill,authoring=True)
            instructions.write_text("Run .skill-sdk/bin/sdk activate")
            with self.assertRaisesRegex(ValueError,"skill-local"):
                workflow.load(skill,authoring=True)

    def test_detached_skill_has_its_own_workflow(self):
        import json
        import os
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            author = root / "author"
            author.mkdir()
            def sdk(*args):
                return cli.dispatch(cli.command_parser(None).parse_args(["--project", str(author), *args]))
            sdk("init", "--name", "team", "--artifacts", "docs", "--model", "local")
            source = Path(sdk("create", "demo", "--recipient", "agent")["source"])
            client = root / "clean client"
            pack = client / "standalone"
            shutil.copytree(source, pack)
            shutil.rmtree(author)
            entry = pack / "scripts/team-demo.py"
            def run(*args):
                return subprocess.check_output(["python3",entry, *args], cwd=client, text=True,
                                               env={"PATH": os.environ["PATH"]})
            view = json.loads(run("activate", "--task", "Write a post"))
            rid = view["run_id"]
            self.assertIn("question", view)
            run("answer", rid, "A")
            (client/"data.json").write_text(json.dumps({"title":"Hiring","sections":[{"heading":"Tasks","points":["Build"]}]}))
            run("submit", rid, "draft", "--data", "data.json")
            run("review", rid, "draft", "1", "accept")
            self.assertEqual(run("final", rid), "# Hiring\n\n## Tasks\n\n- Build\n")
            self.assertFalse((client/".skill-sdk").exists())
            wrapper = pack/"scripts/obsolete.py"
            wrapper.write_text("from skill_sdk.cli import main")
            with self.assertRaisesRegex(ValueError, "depends on the author SDK"):
                workflow.load(pack, authoring=True)
            wrapper.unlink()
            step = pack/"steps/draft.md"
            step.write_text("Проверь описание и передай результат следующему шагу.")
            with self.assertRaisesRegex(ValueError, "English"):
                workflow.load(pack, authoring=True)
            step.write_text("Read the description.")
            with (pack/"SKILL.md").open("a") as out:
                out.write("\n## Step 1\nDo the work here.")
            with self.assertRaisesRegex(ValueError, "compact SKILL.md"):
                workflow.load(pack, authoring=True)
