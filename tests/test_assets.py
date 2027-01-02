import ast
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = "retail_consignor_management"


class TestAssets(unittest.TestCase):
	def setUp(self):
		temp = tempfile.TemporaryDirectory()
		self.addCleanup(temp.cleanup)
		self.public = Path(temp.name) / "public"
		for folder, name in (("css", "consignor_portal.css"), ("js", "consignor_portal.js"), ("css", "consignor_contract_sign.css")):
			(self.public / folder).mkdir(parents=True, exist_ok=True)
			(self.public / folder / name).write_text("original " + name)
		f = types.ModuleType("frappe")
		f.get_app_path = lambda app, *parts: str(Path(temp.name).joinpath(*parts))
		p = mock.patch.dict(sys.modules, {"frappe": f})
		p.start()
		self.addCleanup(p.stop)
		spec = importlib.util.spec_from_file_location("consignor_assets_under_test", ROOT / APP / "assets.py")
		self.assets = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.assets)

	def test_content_changes_the_version(self):
		for path in ("css/consignor_portal.css", "js/consignor_portal.js", "css/consignor_contract_sign.css"):
			first = self.assets.consignor_asset(path)
			self.assertRegex(first, r"\?v=[0-9a-f]{16}$")
			self.assertEqual(first, self.assets.consignor_asset(first))
			(self.public / path).write_text("updated content")
			self.assertNotEqual(first, self.assets.consignor_asset(path))

	def test_website_context_versions_only_this_apps_assets(self):
		tree = ast.parse((ROOT / APP / "hooks.py").read_text())
		hooks = {}
		for node in tree.body:
			targets = node.targets if isinstance(node, ast.Assign) else []
			for target in targets:
				if isinstance(target, ast.Name) and target.id in ("web_include_css", "web_include_js", "update_website_context", "jinja"):
					hooks[target.id] = ast.literal_eval(node.value)
		self.assertEqual(hooks["update_website_context"], [
			APP + ".portal.update_website_context", APP + ".branding.update_website_context", APP + ".assets.update_website_context"
		])
		self.assertIn(APP + ".assets.consignor_asset", hooks["jinja"]["methods"])
		other = "/assets/other_app/js/app.js"
		context = {
			"web_include_css": hooks["web_include_css"] + [other],
			"web_include_js": list(hooks["web_include_js"]),
		}
		result = self.assets.update_website_context(context)
		self.assertEqual(result["web_include_css"][0], self.assets.consignor_asset("css/consignor_portal.css"))
		self.assertEqual(result["web_include_css"][1], other)
		self.assertEqual(result["web_include_js"][0], self.assets.consignor_asset("js/consignor_portal.js"))
		self.assertEqual(context["web_include_css"][0], hooks["web_include_css"][0])

	def test_contract_template_renders_versioned_css(self):
		try:
			import jinja2
		except ImportError:
			self.skipTest("needs jinja2")
		source = (ROOT / APP / "www/consignor_contract_sign.html").read_text().splitlines()[5]
		context = {}

		class Context(dict):
			__setattr__ = dict.__setitem__

		context = Context()
		self.assets.set_asset_context(context)
		html = jinja2.Environment().from_string(source).render(context)
		self.assertIn(self.assets.consignor_asset("css/consignor_contract_sign.css"), html)
