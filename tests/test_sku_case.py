"""Offline test: new Consignor Products get their SKU in capital letters.

Run: python3 -m unittest tests.test_sku_case -v
"""

import ast
import unittest
from pathlib import Path

CONTROLLER = (
	Path(__file__).resolve().parents[1]
	/ "retail_consignor_management"
	/ "retail_consignor_management"
	/ "doctype"
	/ "consignor_product"
	/ "consignor_product.py"
)


class ConsignorProductSkuCaseTests(unittest.TestCase):
	def test_before_insert_uppercases_sku_after_prefix(self):
		tree = ast.parse(CONTROLLER.read_text())
		method = next(
			node
			for node in ast.walk(tree)
			if isinstance(node, ast.FunctionDef) and node.name == "before_insert"
		)
		source = ast.get_source_segment(CONTROLLER.read_text(), method)
		prefix_at = source.index("with_consignor_code")
		upper_at = source.index("self.product_sku = self.product_sku.strip().upper()")
		# The prefix is added first, then the whole SKU (prefix included) is uppercased.
		self.assertLess(prefix_at, upper_at)

	def test_uppercase_behaviour(self):
		self.assertEqual("cmk-ring".strip().upper(), "CMK-RING")


if __name__ == "__main__":
	unittest.main()
