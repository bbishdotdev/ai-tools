import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_pr import pr
from routes import Method, Planner, Routes


class WritePolicyTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.project = Path(root.name)
        self.settings = self.project / ".bstack/config.json"
        self.settings.parent.mkdir()

    def capabilities(self, *options):
        with patch("builtins.print") as output, patch("subprocess.run", side_effect=AssertionError("Unexpected CLI probe")):
            self.assertEqual(pr.main(["capabilities", "--project", str(self.project), "--repo", "team/project", *options]), 0)
        operations = json.loads(output.call_args.args[0])["value"]["operations"]
        return {entry["operation"]: [route["method"] for route in entry["candidates"]] for entry in operations}

    @patch.dict("os.environ", {"GH_TOKEN": "fixture"})
    @patch("routes.shutil.which", return_value="gh")
    def test_current_policy_beats_cached_success_and_pins_without_restricting_reads(self, _):
        planner = Planner(self.project, "github.com", "team/project", Routes.from_settings())
        planner.remember("create", Method("cli"))
        self.settings.write_text(json.dumps({"github_write_methods": {
            "create": ["mcp"], "body": ["rest", "graphql"], "ready": ["gh-graphql"], "attach": [], "artifact": []}}))
        routes = self.capabilities()
        self.assertEqual(routes["metadata"][0], "cli")
        self.assertEqual(routes["create"], ["mcp"])
        self.assertEqual(routes["body"], ["rest", "graphql"])
        self.assertEqual(routes["ready"], ["gh-graphql"])
        self.assertEqual(routes["attach"], [])
        self.assertEqual(routes["artifact"], [])
        forced = self.capabilities("--route", "create=cli", "--allow-method", "cli", "--exclude-method", "rest")
        self.assertEqual(forced["create"], [])
        self.assertEqual(forced["body"], ["graphql"])
        self.settings.write_text('{"github_writes":"off"}')
        disabled = self.capabilities("--transport", "cli", "--route", "review=mcp")
        self.assertEqual(disabled["metadata"], ["cli"])
        for name in ("create", "body", "draft", "ready", "comment", "reply", "review", "reaction", "attach", "artifact"):
            self.assertEqual(disabled[name], [], name)
