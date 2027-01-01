"""Discount rule for Consignor shares. Offline: see test_offline.

Store discounts keep the Consignor's full share (rate x list price). A discount the Consignor
sets on their own product is shared on the discounted price. A discount of unknown source
follows the Consignor Settings default.
"""

import importlib
import unittest

from test_offline import D, Doc, OfflineTest


class SaleDiscountTests(OfflineTest):
	def setUp(self):
		self.f.reset()
		self.s = self.f.store
		self.pos = importlib.import_module("retail_consignor_management.pos_integration")
		self.consignment()
		self.item = self.s.find("Consignor Product", "SKU-1")[0]
		self.item.update(original_price=40, product_sell_price=40, consignor_price=40)

	def sell(self, name, qty=1, sold=40, price_list_rate=40, **line):
		invoice = Doc(self.s, doctype="POS Invoice", name=name, docstatus=1, posting_date="2027-02-01",
		              items=[D(item_code="SKU-1", qty=qty, amount=qty * sold, net_amount=qty * sold,
		                       price_list_rate=price_list_rate, **line)])
		self.pos.on_pos_invoice_submit(invoice)
		return self.s.find("Consignor Ledger Entry")[-1]

	def consignor_discount(self, percent=25):
		self.item.update(product_sell_price=40 * (1 - percent / 100), consignor_price=40 * (1 - percent / 100),
		                 discount_percent=percent, discount_tier_applied="Manual", discount_offered_by="Consignor")

	def test_store_till_discount_keeps_the_full_share(self):
		entry = self.sell("POS-1", sold=30, price_list_rate=40)
		self.assertEqual(entry.amount, 20)
		self.assertEqual((entry.list_price, entry.discount_amount, entry.discount_source), (40, 10, "Store"))
		self.assertEqual(entry.remarks, "Sale of SKU-1 x 1.0")

	def test_store_product_discount_keeps_the_full_share(self):
		self.item.update(product_sell_price=30, discount_percent=25, discount_tier_applied="Manual",
		                 discount_offered_by="Store", consignor_price=40)
		entry = self.sell("POS-2", sold=30, price_list_rate=30)
		self.assertEqual(entry.amount, 20)
		self.assertEqual((entry.list_price, entry.discount_source), (40, "Store"))

	def test_consignor_discount_is_shared_on_the_discounted_price_with_a_note(self):
		self.consignor_discount(25)
		entry = self.sell("POS-3", sold=30, price_list_rate=30)
		self.assertEqual(entry.amount, 15)
		self.assertEqual((entry.list_price, entry.discount_amount, entry.discount_source), (40, 10, "Consignor"))
		self.assertEqual(
			entry.remarks,
			"Sale of SKU-1 x 1.0 | Consignor discount: list $40.00, sold $30.00 (25% off, manual discount), "
			"share on discounted price",
		)

	def test_return_of_a_store_discounted_sale_takes_back_the_full_share(self):
		self.sell("POS-4", sold=30, price_list_rate=40)
		back = Doc(self.s, doctype="POS Invoice", name="POS-5", docstatus=1, posting_date="2027-02-02",
		           is_return=1, return_against="POS-4",
		           items=[D(item_code="SKU-1", qty=-1, amount=-30, net_amount=-30, price_list_rate=40)])
		self.pos.on_pos_invoice_submit(back)
		entry = self.s.find("Consignor Ledger Entry")[-1]
		self.assertEqual((entry.entry_type, entry.amount), ("Sale Return", -20))
		self.assertEqual((entry.discount_amount, entry.discount_source), (-10, "Store"))

	def test_return_of_a_consignor_discounted_sale_mirrors_the_note(self):
		self.consignor_discount(25)
		self.sell("POS-6", sold=30, price_list_rate=30)
		back = Doc(self.s, doctype="POS Invoice", name="POS-7", docstatus=1, posting_date="2027-02-02",
		           is_return=1, return_against="POS-6",
		           items=[D(item_code="SKU-1", qty=-1, amount=-30, net_amount=-30, price_list_rate=30)])
		self.pos.on_pos_invoice_submit(back)
		entry = self.s.find("Consignor Ledger Entry")[-1]
		self.assertEqual((entry.entry_type, entry.amount), ("Sale Return", -15))
		self.assertEqual(entry.discount_source, "Consignor")
		self.assertIn("Sale return of SKU-1 x 1.0 | Consignor discount: list $40.00, sold $30.00", entry.remarks)

	def test_unknown_discount_follows_the_setting(self):
		# A past External POS sale sold below list: the import doesn't say who gave the discount.
		sd = importlib.import_module("retail_consignor_management.sale_discount")
		sale = D(quantity=1, unit_price=30, store_discount=10)
		info = sd.imported_sale_discount(sale)
		self.assertEqual((info.list_price, info.discount, info.discount_source, info.paid_amount), (40, 10, "Unknown", 40))
		self.s.singles[("Consignor Settings", "unknown_discount_paid_on")] = "Discounted price (as a Consignor discount)"
		info = sd.imported_sale_discount(sale)
		self.assertEqual(info.paid_amount, 30)
		# An invoice line below its price with no price list rate and no product discount.
		self.s.singles.pop(("Consignor Settings", "unknown_discount_paid_on"))
		self.item.update(consignor_price=40, original_price=40, product_sell_price=40)
		entry = self.sell("POS-8", sold=30, price_list_rate=0)
		self.assertEqual(entry.amount, 20)

	def test_sale_without_discount_is_unchanged(self):
		entry = self.sell("POS-10", sold=40, price_list_rate=40)
		self.assertEqual(entry.amount, 20)
		self.assertFalse(entry.discount_source)

	def test_monthly_report_line_shows_the_consignor_discount_note(self):
		self.consignor_discount(25)
		self.sell("POS-11", sold=30, price_list_rate=30)
		ledger_sales = importlib.import_module("retail_consignor_management.ledger_sales")
		sales, _problems = ledger_sales.get_ledger_sales("2027-02-01", "2027-02-28", "artist@example.com")
		line = sales["artist@example.com"][0]
		self.assertEqual(line.consignor_share, 15)
		self.assertIn("Consignor discount: list $40.00", line.discount_note)


if __name__ == "__main__":
	unittest.main()
