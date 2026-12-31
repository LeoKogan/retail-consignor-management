"""Offline tests for the consignor product health checks."""

import importlib
import sys
import types
import unittest
from unittest import mock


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

	def test_recipients(self):
		self.assertEqual(self.ch.parse_recipients("shop@example.com; x"), ["shop@example.com"])
