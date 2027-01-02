"""Monthly Consignor reports built from the consignor ledger. Offline: see test_offline."""

import importlib
import unittest

from test_offline import D, Doc, OfflineTest


class LedgerReportTests(OfflineTest):
	def setUp(self):
		self.f.reset()
		self.s = self.f.store
		self.ledger_sales = importlib.import_module("retail_consignor_management.ledger_sales")
		self.monthly = importlib.import_module("retail_consignor_management.monthly_reports")
		self.s.add("Store Consignor", name="artist@example.com", brand_name="Artist", consignor_rate=60,
		           payment_method="e-transfer", gst="no")
		self.s.add("Consignor Product", name="ART-0001", product_sku="ART-0001", product_name="Mug",
		           email_id="artist@example.com", item="ART-0001")

	def ledger(self, **values):
		values.setdefault("consignor", "artist@example.com")
		values.setdefault("entry_type", "Sale")
		values.setdefault("posting_time", "10:00:00")
		return self.s.add("Consignor Ledger Entry", **values)

	def imported(self, name, qty=1, price=40, date="2026-12-10", **values):
		return self.s.add("Consignor Product Sale", **{
			"name": name, "sale_date": date, "consignor_external_id": "artist@example.com",
			"external_product_id": "ART-0001", "sku": "ART-0001", "product_name": "Mug",
			"quantity": qty, "unit_price": price, "sale_receipt_number": "R-" + name, **values})

	def lines(self, month="2026-12"):
		return self.monthly.get_month_sales(month, "artist@example.com").get("artist@example.com", [])

	def test_imported_sale_uses_the_rate_recorded_in_the_ledger(self):
		# The consignor is now at 60%, but the sale was credited at 50%.
		self.imported("LS-1", qty=2, price=40)
		self.ledger(name="CLE-1", posting_date="2026-12-10", qty=-2, amount=40, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-1", remarks="Sale of ART-0001 x 2.0")
		rows = self.lines()
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual((row.quantity, row.unit_price, row.retail_amount), (2, 40, 80))
		self.assertEqual((row.consignor_share, row.consignor_rate), (40, 50))
		self.assertEqual((row.sku, row.product_name, row.invoice_number), ("ART-0001", "Mug", "R-LS-1"))

	def test_imported_return_is_a_negative_line(self):
		self.imported("LS-2", qty=-1, price=12)
		self.ledger(name="CLE-2", posting_date="2026-12-23", qty=1, amount=-6, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-2", remarks="Sale of ART-0001 x -1.0")
		row = self.lines()[0]
		self.assertEqual((row.quantity, row.retail_amount, row.consignor_share), (-1, -12, -6))

	def test_invoice_lines_match_their_ledger_entries(self):
		self.s.add("POS Invoice", name="POS-1", docstatus=1, posting_date="2026-12-05")
		self.s.add("POS Invoice Item", name="PII-1", parent="POS-1", parenttype="POS Invoice", idx=1,
		           item_code="ART-0001", qty=1, rate=40, net_rate=30, warehouse="Store")
		self.s.add("POS Invoice Item", name="PII-2", parent="POS-1", parenttype="POS Invoice", idx=2,
		           item_code="ART-0001", qty=2, rate=40, net_rate=40, warehouse="Store")
		self.ledger(name="CLE-3", posting_date="2026-12-05", qty=-1, amount=20, consignor_rate=50,
		            reference_doctype="POS Invoice", reference_name="POS-1", remarks="Sale of ART-0001 x 1.0")
		# An entry that points to the invoice line itself
		self.ledger(name="CLE-4", posting_date="2026-12-05", qty=-2, amount=48, consignor_rate=60,
		            reference_doctype="POS Invoice Item", reference_name="PII-2", remarks="Sale of ART-0001 x 2.0")
		rows = self.lines()
		self.assertEqual(sorted((r.quantity, r.unit_price, r.retail_amount, r.consignor_share) for r in rows),
		                 [(1, 30, 30, 20), (2, 40, 80, 48)])
		self.assertEqual({r.sale_doctype for r in rows}, {"POS Invoice"})

	def test_cancelled_sale_and_its_reversal_both_count(self):
		self.s.add("Sales Invoice", name="SINV-1", docstatus=2, posting_date="2026-12-06")
		self.s.add("Sales Invoice Item", name="SII-1", parent="SINV-1", parenttype="Sales Invoice", idx=1,
		           item_code="ART-0001", qty=1, rate=40, net_rate=40)
		self.ledger(name="CLE-5", posting_date="2026-12-06", qty=-1, amount=20, consignor_rate=50,
		            reference_doctype="Sales Invoice", reference_name="SINV-1", remarks="Sale of ART-0001 x 1.0")
		self.ledger(name="CLE-6", posting_date="2026-12-07", qty=1, amount=-20, consignor_rate=50,
		            reference_doctype="Sales Invoice", reference_name="SINV-1", remarks="Cancelled: Sale of ART-0001 x 1.0")
		rows = self.lines()
		self.assertEqual(sorted((r.quantity, r.retail_amount, r.consignor_share) for r in rows),
		                 [(-1, -40, -20), (1, 40, 20)])
		self.assertEqual(sum(r.consignor_share for r in rows), 0)

	def test_ledger_entry_without_its_sale_is_kept(self):
		self.ledger(name="CLE-7", posting_date="2026-12-08", qty=-1, amount=15, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-GONE", remarks="Sale of ART-0009 x 1.0")
		rows = self.lines()
		self.assertEqual(len(rows), 1)
		self.assertTrue(rows[0].missing_source)
		self.assertEqual((rows[0].consignor_share, rows[0].sku), (15, "ART-0009"))

	def test_sale_without_ledger_entry_is_kept_with_no_share(self):
		self.imported("LS-3", qty=1, price=40)
		rows = self.lines()
		self.assertEqual(len(rows), 1)
		self.assertTrue(rows[0].missing_ledger)
		self.assertEqual((rows[0].retail_amount, rows[0].consignor_share), (40, 0))

	def test_other_months_and_other_entry_types_are_left_out(self):
		self.imported("LS-4", date="2026-11-30")
		self.ledger(name="CLE-8", posting_date="2026-11-30", qty=-1, amount=20, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-4")
		self.ledger(name="CLE-9", posting_date="2026-12-02", entry_type="Fee", qty=0, amount=-25)
		self.assertEqual(self.lines(), [])

	def test_report_totals_equal_the_ledger(self):
		self.imported("LS-5", qty=2, price=40)
		self.ledger(name="CLE-10", posting_date="2026-12-10", qty=-2, amount=40, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-5", remarks="Sale of ART-0001 x 2.0")
		self.imported("LS-6", qty=-1, price=12, date="2026-12-23")
		self.ledger(name="CLE-11", posting_date="2026-12-23", qty=1, amount=-6, consignor_rate=50,
		            reference_doctype="Consignor Product Sale", reference_name="LS-6", remarks="Sale of ART-0001 x -1.0")
		saved = []

		def save(doc, ignore_permissions=False):
			if not doc.get("name"):
				doc.name = "CSR-TEST"
				self.s.rows.setdefault("Consignor Sales Report", []).append(doc)
			saved.append(doc)
			return doc

		original_new = self.f.new_doc
		self.f.new_doc = lambda doctype: Doc(self.s, doctype=doctype)
		try:
			doc = self.f.new_doc("Consignor Sales Report")
			doc.save = lambda ignore_permissions=False: save(doc)
			self.f.new_doc = lambda doctype: (doc if doctype == "Consignor Sales Report" else original_new(doctype))
			name = self.monthly.generate_monthly_report("artist@example.com", "2026-12")
		finally:
			self.f.new_doc = original_new
		report = self.s.find("Consignor Sales Report", name)[0]
		ledger_sum = sum(e.amount for e in self.s.find("Consignor Ledger Entry")
		                 if e.entry_type in ("Sale", "Sale Return"))
		self.assertEqual(report.total_payment_to_consignor, ledger_sum)
		self.assertEqual(report.total_payment_to_consignor, 34)
		self.assertEqual(sum(r.consignor_share for r in report.summary_of_consignor_sales), 34)
		self.assertEqual(report.total_after_fees, 34)
		self.assertEqual(report.total_month_sales, 68)


if __name__ == "__main__":
	unittest.main()
