"""Offline tests for the consignor product health checks."""

import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_offline import D, OfflineTest  # noqa: E402

APP = ROOT / "retail_consignor_management"
SETTINGS_JSON = (
	APP / "retail_consignor_management" / "doctype" / "consignor_settings" / "consignor_settings.json"
)
REPORT_JS = APP / "retail_consignor_management" / "report" / "consignor_product_health" / "consignor_product_health.js"
REPORT_PY = "retail_consignor_management.retail_consignor_management.report.consignor_product_health.consignor_product_health"
PATCH = "retail_consignor_management.patches.consignor_settings_defaults"
HEALTH_DEFAULTS = {
	"consignor_health_weekday": "Monday",
	"consignor_health_hour": 6,
	"consignor_check_rate": 1,
	"consignor_check_brand": 1,
	"consignor_check_disabled": 1,
	"consignor_check_sku": 1,
}
SEND_SWITCHES = (
	"discount_notification",
	"auto_send_reports",
	"terms_email_enabled",
	"consignor_health_email_enabled",
)


class ConsignorHealthTest(unittest.TestCase):
	def setUp(self):
		utils = types.ModuleType("frappe.utils")
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.cint = lambda v: int(float(v or 0))
		frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_consignor_management.consignor_health", None)
		self.addCleanup(sys.modules.pop, "retail_consignor_management.consignor_health", None)
		self.ch = importlib.import_module("retail_consignor_management.consignor_health")

	def test_sku(self):
		p = self.ch.sku_problem
		self.assertIsNone(p("FS-RING-0001", "FS"))
		self.assertIsNone(p("FS-RING01", "fs"))
		self.assertEqual(p("FS-ring01", "FS"), "SKU is not in capital letters")
		self.assertIn("prefix AB", p("FS-RING01", "AB"))
		self.assertIsNotNone(p("FSRING01", "FS"))

	def test_checks_default_on_when_unset(self):
		self.assertEqual(self.ch.enabled_checks({}), {"rate", "brand", "disabled", "sku"})
		self.assertEqual(self.ch.enabled_checks({"consignor_check_sku": 0, "consignor_check_rate": 1}), {"rate", "brand", "disabled"})

	def test_all_checks_off_returns_an_empty_set(self):
		settings = {
			"consignor_check_rate": 0,
			"consignor_check_brand": 0,
			"consignor_check_disabled": 0,
			"consignor_check_sku": 0,
		}
		self.assertEqual(self.ch.enabled_checks(settings), set())

	def test_recipients(self):
		self.assertEqual(self.ch.parse_recipients("shop@example.com; x"), ["shop@example.com"])


class ConsignorHealthOfflineTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.ch = importlib.import_module("retail_consignor_management.consignor_health")
		self.patch = importlib.import_module(PATCH)
		self.report = importlib.import_module(REPORT_PY)
		self.f.get_cached_doc = lambda doctype, name=None: self.settings_doc()

	def settings_doc(self):
		return D({field: value for (dt, field), value in self.s.singles.items() if dt == "Consignor Settings"})

	def add_issue_product(self):
		self.s.add(
			"Store Consignor",
			name="artist@example.com",
			brand_name="Artist",
			prefix="FS",
			consignor_rate=50,
			enabled=1,
		)
		self.s.add(
			"Consignor Product",
			name="badsku",
			product_name="Bad SKU",
			product_sku="badsku",
			email_id="artist@example.com",
			brand="Other",
			consignor_rate=40,
			product_sell_price=10,
			approval_status="Approved",
			active=1,
			qty_on_hand=1,
			has_variants=0,
		)

	def test_empty_checks_run_none_and_none_still_runs_all(self):
		self.add_issue_product()
		self.assertEqual(self.ch.find_issues(set()), [])
		self.assertEqual(self.ch.find_issues([]), [])
		all_issues = self.ch.find_issues()
		self.assertTrue(all_issues)
		self.assertIn("SKU format (warning)", {row.check for row in all_issues})
		self.assertEqual(self.ch.find_issues({"sku"}), [row for row in all_issues if row.check == "SKU format (warning)"])

	def test_turning_every_check_off_hides_report_rows(self):
		self.add_issue_product()
		for field in (
			"consignor_check_rate",
			"consignor_check_brand",
			"consignor_check_disabled",
			"consignor_check_sku",
		):
			self.s.singles[("Consignor Settings", field)] = 0
		columns, rows = self.report.execute()
		self.assertTrue(columns)
		self.assertEqual(rows, [])

	def test_report_filter_still_runs_the_chosen_check(self):
		self.add_issue_product()
		for field in (
			"consignor_check_rate",
			"consignor_check_brand",
			"consignor_check_disabled",
			"consignor_check_sku",
		):
			self.s.singles[("Consignor Settings", field)] = 0
		_columns, rows = self.report.execute({"check": "sku"})
		self.assertTrue(rows)
		self.assertEqual({row.check for row in rows}, {"SKU format (warning)"})

	def test_patch_writes_health_defaults_only_where_unset(self):
		self.s.singles[("Consignor Settings", "company")] = "Example Ltd"
		self.patch.execute()
		get = lambda field: self.s.singles.get(("Consignor Settings", field))
		for field, value in HEALTH_DEFAULTS.items():
			self.assertEqual(get(field), value, field)
		for field in SEND_SWITCHES:
			self.assertNotEqual(get(field), 1, field)
		self.assertFalse(get("consignor_health_email_enabled"))

		self.s.singles[("Consignor Settings", "consignor_health_weekday")] = "Tuesday"
		self.s.singles[("Consignor Settings", "consignor_health_hour")] = 9
		self.s.singles[("Consignor Settings", "consignor_check_sku")] = 0
		self.s.singles[("Consignor Settings", "consignor_health_email_enabled")] = 0
		self.patch.execute()
		self.assertEqual(get("consignor_health_weekday"), "Tuesday")
		self.assertEqual(get("consignor_health_hour"), 9)
		self.assertEqual(get("consignor_check_sku"), 0)
		self.assertEqual(get("consignor_check_rate"), 1)
		self.assertEqual(get("consignor_health_email_enabled"), 0)

	def test_patch_leaves_an_unsaved_single_alone(self):
		self.assertEqual(self.s.singles, {})
		self.patch.execute()
		self.assertEqual(self.s.singles, {})

	def test_patch_treats_blank_weekday_as_unset_and_keeps_hour_zero(self):
		self.s.singles[("Consignor Settings", "company")] = "Example Ltd"
		self.s.singles[("Consignor Settings", "consignor_health_weekday")] = ""
		self.s.singles[("Consignor Settings", "consignor_health_hour")] = 0
		self.patch.execute()
		self.assertEqual(self.s.singles[("Consignor Settings", "consignor_health_weekday")], "Monday")
		self.assertEqual(self.s.singles[("Consignor Settings", "consignor_health_hour")], 0)

	def test_patch_defaults_match_the_doctype_and_live_in_post_model_sync(self):
		fields = {f["fieldname"]: f for f in json.loads(SETTINGS_JSON.read_text())["fields"]}
		self.assertEqual(fields["consignor_health_weekday"]["default"], "Monday")
		self.assertEqual(fields["consignor_health_hour"]["default"], "6")
		for field in ("consignor_check_rate", "consignor_check_brand", "consignor_check_disabled", "consignor_check_sku"):
			self.assertEqual(fields[field]["default"], "1")
		self.assertEqual(fields["consignor_health_email_enabled"]["default"], "0")
		patches = (APP / "patches.txt").read_text()
		self.assertIn(PATCH, patches.split("[post_model_sync]")[1])
		self.assertNotIn(PATCH, patches.split("[post_model_sync]")[0])

	def test_report_script_hides_inline_filters_and_shows_check_labels(self):
		js = REPORT_JS.read_text(encoding="utf-8")
		self.assertIn("inlineFilters = false", js)
		self.assertIn("Consignor Rate Checks", js)
		self.assertIn("Brand Differs from Consignor Brand", js)
		self.assertIn("Products of Consignors Not Enabled for Reports", js)
		self.assertIn("SKU Format and Prefix Warning", js)
		self.assertNotIn('["", "rate", "brand", "disabled", "sku"]', js)
