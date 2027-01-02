"""Products and month-end stock on the monthly Consignor report. Offline: see test_offline."""

import importlib
import json
import re
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

import jinja2

from test_offline import D, OfflineTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"


class MonthlyReportStockTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.addCleanup(setattr, self.f, "get_print", self.f.get_print)
		self.m = importlib.import_module("retail_consignor_management.report_stock")
		self.s.add("Store Consignor", name="a@example.com", brand_name="A", consignor_rate=60, portal_user="user-a")
		self.s.add("Store Consignor", name="b@example.com", brand_name="B", consignor_rate=50, portal_user="user-b")
		self.s.add("Warehouse", name="W1 - TST", warehouse_name="North Outlet")
		self.s.add("Warehouse", name="W2 - TST", warehouse_name="South Outlet")
		self.s.add("Warehouse", name="W3 - TST", warehouse_name="Former Outlet")
		self.posted = True
		for name, value in (
			("posting_enabled", lambda: self.posted),
			("get_allowed_warehouses", lambda: ["W1 - TST", "W2 - TST"]),
		):
			p = mock.patch.object(self.m, name, value)
			p.start()
			self.addCleanup(p.stop)
		self.report = self.s.add(
			"Consignor Sales Report", name="CSR-A", email_id="a@example.com",
			consignor_name="A", month_of_sales="2026-12", summary_of_consignor_sales=[], fees=[],
		)
		self.sql_queries = []

		def sql(query, values=None, as_dict=False):
			self.sql_queries.append(query)
			db = sqlite3.connect(":memory:")
			try:
				db.row_factory = sqlite3.Row
				db.execute(
					'CREATE TABLE "tabStock Ledger Entry" (item_code, warehouse, qty_after_transaction, '
					"posting_date, posting_datetime, creation, is_cancelled)"
				)
				for r in self.s.find("Stock Ledger Entry"):
					db.execute(
						'INSERT INTO "tabStock Ledger Entry" VALUES (?,?,?,?,?,?,?)',
						(r.item_code, r.warehouse, r.qty_after_transaction, r.posting_date, r.posting_datetime,
						 r.creation, r.is_cancelled or 0),
					)
				params = {"end": values["end"]}
				names = []
				for i, item in enumerate(values["items"]):
					params[f"item{i}"] = item
					names.append(f":item{i}")
				query = query.replace("%(items)s", "(" + ",".join(names) + ")").replace("%(end)s", ":end")
				return [D(dict(r)) for r in db.execute(query, params)]
			finally:
				db.close()

		self.f.db.sql = sql

	def product(self, sku, name, **values):
		data = dict(
			name=sku, product_sku=sku, product_name=name, email_id="a@example.com", item=sku,
			approval_status="Approved", expiry_status="Active", has_variants=0, product_sell_price=20,
			qty_on_hand=0, creation="2026-01-01 10:00:00",
		)
		data.update(values)
		return self.s.add("Consignor Product", **data)

	def sle(self, sku, warehouse, qty, day, time="12:00:00", cancelled=0):
		return self.s.add(
			"Stock Ledger Entry", item_code=sku, warehouse=warehouse, qty_after_transaction=qty,
			posting_date=day, posting_datetime=f"{day} {time}", creation=f"{day} {time}", is_cancelled=cancelled,
		)

	def data(self):
		return self.m.get_report_stock(self.report)

	def test_stock_is_the_balance_at_the_end_of_the_report_month(self):
		self.product("A-2", "Zebra vase", product_sell_price=30)
		self.product("A-1", "apple bowl", product_sell_price=20, consignor_rate=50)
		self.sle("A-1", "W1 - TST", 10, "2026-11-30")
		self.sle("A-1", "W1 - TST", 7, "2026-12-31", "23:59:59")
		self.sle("A-1", "W1 - TST", 99, "2026-12-31", "23:59:59", cancelled=1)
		self.sle("A-1", "W1 - TST", 1, "2027-01-01", "00:00:00")
		self.sle("A-1", "W2 - TST", 3, "2026-12-15")
		self.sle("A-2", "W3 - TST", 2, "2026-12-20")
		self.sle("A-2", "W2 - TST", 5, "2027-01-02")
		d = self.data()
		self.assertEqual(d.as_of, "2026-12-31")
		self.assertEqual([o.label for o in d.outlets], ["Former Outlet", "North Outlet", "South Outlet"])
		self.assertEqual([r.product_name for r in d.rows], ["apple bowl", "Zebra vase"])
		a, z = d.rows
		self.assertEqual((a.quantities, a.total, a.consignor_share, a.retail_value), ([0, 7, 3], 10, 10, 200))
		self.assertEqual((z.quantities, z.total, z.consignor_share, z.retail_value), ([2, 0, 0], 2, 18, 60))
		self.assertEqual(d.outlet_totals, [2, 7, 3])
		self.assertEqual((d.total_units, d.total_retail_value), (12, 260))

		self.report.month_of_sales = "2026-11"
		d = self.data()
		self.assertEqual({r.sku: r.total for r in d.rows}, {"A-1": 10, "A-2": 0})

	def test_active_products_and_inactive_products_with_stock(self):
		self.product("A-1", "Active without stock")
		self.product("A-2", "Returned with stock", expiry_status="Returned")
		self.product("A-3", "Returned without stock", expiry_status="Returned")
		self.product("A-4", "Rejected", approval_status="Rejected")
		self.product("A-5", "Variant template", has_variants=1)
		self.product("A-6", "Created later", creation="2027-01-03 09:00:00")
		self.product("B-1", "Other consignor", email_id="b@example.com")
		for sku in ("A-2", "A-5", "B-1"):
			self.sle(sku, "W1 - TST", 2, "2026-12-01")
		self.sle("A-3", "W1 - TST", 2, "2026-12-01")
		self.sle("A-3", "W1 - TST", 0, "2026-12-30")
		d = self.data()
		self.assertEqual([(r.sku, r.active) for r in d.rows], [("A-1", True), ("A-2", False)])

	def test_till_sales_count_before_the_till_is_consolidated(self):
		self.product("A-1", "Mug")
		self.sle("A-1", "W1 - TST", 10, "2026-12-01")
		self.s.add("Sales Invoice", name="SI-DEC", posting_date="2026-12-30")
		self.s.add("Sales Invoice", name="SI-JAN", posting_date="2027-01-01")
		for name, day, consolidated in (
			("P1", "2026-12-10", None),
			("P2", "2026-12-29", "SI-DEC"),
			("P3", "2026-12-31", "SI-JAN"),
			("P4", "2027-01-01", None),
		):
			self.s.add("POS Invoice", name=name, docstatus=1, posting_date=day, consolidated_invoice=consolidated)
			self.s.add("POS Invoice Item", parent=name, parenttype="POS Invoice", item_code="A-1",
			           warehouse="W1 - TST", qty=1, stock_qty=1)
		self.assertEqual(self.data().rows[0].quantities, [8, 0])

	def test_queries_do_not_grow_with_the_number_of_products(self):
		def count():
			calls = []
			original = self.f.get_all

			def get_all(*args, **kwargs):
				calls.append(args[0])
				return original(*args, **kwargs)

			self.sql_queries.clear()
			with mock.patch.object(self.f, "get_all", get_all):
				self.data()
			return len(calls), len(self.sql_queries)

		self.product("A-0", "Product 0")
		first = count()
		for i in range(1, 25):
			self.product(f"A-{i}", f"Product {i}")
			self.sle(f"A-{i}", "W1 - TST", i, "2026-12-01")
		self.assertEqual(count(), first)
		self.assertEqual(first[1], 1)

	def test_without_stock_posting_later_ledger_movements_are_reversed(self):
		self.posted = False
		self.product("A-1", "Mug", qty_on_hand=8)
		self.product("A-2", "Bowl", qty_on_hand=2)
		self.product("B-1", "Other", email_id="b@example.com", qty_on_hand=50)
		self.s.add("Consignor Dropoff Item", parent="D-1", parenttype="Consignor Dropoff", product="A-1", quantity=5)
		self.s.add("Consignor Return Item", parent="R-1", parenttype="Consignor Return", product="A-2", qty=1)
		self.s.add("Sales Invoice", name="S-1", docstatus=1, posting_date="2027-01-05")
		self.s.add("Sales Invoice Item", parent="S-1", parenttype="Sales Invoice", item_code="A-1", qty=2,
		           rate=20, net_rate=20, warehouse=None, idx=1)
		ledger = [
			dict(posting_date="2026-12-31", entry_type="Adjustment", qty=100, reference_doctype="Consignor Product",
			     reference_name="A-2"),
			dict(posting_date="2027-01-02", entry_type="Drop-off", qty=5, reference_doctype="Consignor Dropoff",
			     reference_name="D-1"),
			dict(posting_date="2027-01-03", entry_type="Return", qty=-1, reference_doctype="Consignor Return",
			     reference_name="R-1"),
			dict(posting_date="2027-01-05", entry_type="Sale", qty=-2, reference_doctype="Sales Invoice",
			     reference_name="S-1", remarks="Sale of A-1 x 2"),
			dict(posting_date="2027-01-06", entry_type="Lost", qty=-1, reference_doctype="Consignor Product",
			     reference_name="A-2"),
			dict(posting_date="2027-01-06", entry_type="Transfer", qty=4, reference_doctype="Consignor Product",
			     reference_name="A-1"),
			dict(posting_date="2027-01-07", entry_type="Adjustment", qty=-20,
			     reference_doctype="Consignor Product", reference_name="B-1", consignor="b@example.com"),
		]
		for i, row in enumerate(ledger):
			self.s.add("Consignor Ledger Entry", **{"name": f"L-{i}", "consignor": "a@example.com", **row})
		d = self.data()
		self.assertEqual(d.outlets, [])
		# Bowl: 2 now, lost 1 later, returned 1 later -> 4 at month end.
		self.assertEqual({r.sku: r.total for r in d.rows}, {"A-1": 5, "A-2": 4})
		self.assertEqual(self.sql_queries, [])

	def as_user(self, user, roles):
		self.f.session.user = user
		self.f.user_roles = roles

	def test_consignor_sees_only_their_own_report_and_staff_see_any(self):
		self.product("A-1", "Own product")
		self.product("B-1", "Private other product", email_id="b@example.com")
		self.as_user("user-a", ["Consignor"])
		self.assertEqual([r.sku for r in self.m.consignor_report_stock(self.report).rows], ["A-1"])

		self.as_user("user-b", ["Consignor"])
		forged = D(name="CSR-A", email_id="b@example.com", month_of_sales="2026-12")
		calls = []
		self.f.get_print = lambda *args, **kwargs: calls.append(args) or b"%PDF"
		for call in (
			lambda: self.m.consignor_report_stock(self.report),
			lambda: self.m.consignor_report_stock(forged),
			lambda: self.m.consignor_report_print(forged),
			lambda: self.m.report_pdf(self.report),
		):
			with self.assertRaises(self.f.PermissionError):
				call()
		self.assertEqual(calls, [])
		page = importlib.import_module("retail_consignor_management.www.consignor_monthly_report")
		self.f.form_dict = D(report_number="CSR-A")
		with mock.patch.object(page, "require_consignor_user", lambda: "b@example.com"), mock.patch.object(
			page, "apply_portal_context", lambda *args: None
		):
			with self.assertRaises(self.f.PermissionError):
				page.get_context(D())

		for user in ("Guest", "nobody"):
			self.as_user(user, [])
			with self.assertRaises(self.f.PermissionError):
				self.m.consignor_report_stock(self.report)

		for role in ("Consignor Manager", "Store Manager", "Store Associate"):
			self.as_user("staff@example.com", [role])
			self.assertEqual([r.sku for r in self.m.consignor_report_stock(self.report).rows], ["A-1"])

	def env(self):
		env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(APP)))
		env.globals.update(
			consignor_report_stock=self.m.consignor_report_stock,
			consignor_report_print=self.m.consignor_report_print,
			consignor_report_money=self.m.consignor_report_money,
		)
		return env

	def test_portal_print_format_and_email_share_the_standard_print(self):
		self.product("A-1", "<Mug>")
		self.sle("A-1", "W1 - TST", 2, "2026-12-01")
		self.report.etransfer_code = "private-code"
		pf = json.loads(
			(APP / "retail_consignor_management/print_format/format_for_consignor_monthly_sales_report/"
			 "format_for_consignor_monthly_sales_report.json").read_text()
		)
		doctype = json.loads(
			(APP / "retail_consignor_management/doctype/consignor_sales_report/consignor_sales_report.json").read_text()
		)
		self.assertEqual((pf["standard"], pf["doc_type"], pf["pdf_generator"]), ("Yes", "Consignor Sales Report", ""))
		self.assertEqual(doctype["default_print_format"], pf["name"])
		self.assertEqual(pf["name"], self.m.PRINT_FORMAT)

		env = self.env()
		calls = []

		def get_print(doctype, name, print_format=None, as_pdf=False, **kwargs):
			calls.append((doctype, name, print_format, as_pdf))
			html = env.from_string(pf["html"]).render(doc=kwargs.get("doc") or self.report)
			return b"%PDF-standard" if as_pdf else f"<html><body>Print toolbar{html}</body></html>"

		def render(path, context, **kwargs):
			return env.get_template(path.split("/", 1)[1]).render(**context)

		self.f.get_print = get_print
		self.f.render_template = render
		page = importlib.import_module("retail_consignor_management.www.consignor_monthly_report")
		self.as_user("user-a", ["Consignor"])
		self.f.form_dict = D(report_number="CSR-A")
		context = D()
		with mock.patch.object(page, "require_consignor_user", lambda: "a@example.com"), mock.patch.object(
			page, "apply_portal_context", lambda *args: None
		):
			page.get_context(context)
		self.assertTrue(context.report_pdf_url.startswith("/api/method/frappe.utils.print_format.download_pdf?"))
		portal_source = (APP / "www/consignor_monthly_report.html").read_text()
		self.assertNotIn("window.print", portal_source)
		body = re.search(r"{% with doc=report %}.*?{% endwith %}", portal_source, re.S).group(0)
		portal_html = env.from_string(body).render(**context)

		emails = importlib.import_module("retail_consignor_management.report_emails")
		self.as_user("staff@example.com", ["Consignor Manager"])
		consignor = D(name="a@example.com", first_name="Ann", brand_name="A", portal_user="user-a")
		with mock.patch.object(emails, "get_store_name", lambda: "Store"), mock.patch.object(
			emails, "public_url", lambda path: "https://example.com" + path
		):
			_subject, email = emails.get_email(self.report, consignor)
		printed = get_print("Consignor Sales Report", "CSR-A", self.m.PRINT_FORMAT, doc=self.report)
		for html in (portal_html, email, printed):
			self.assertIn("Products and Stock", html)
			self.assertIn("&lt;Mug&gt;", html)
			self.assertIn("page-break-before:always", html)
			self.assertIn("North Outlet", html)
			self.assertNotIn("private-code", html)
		self.assertNotIn("Print toolbar", email)

		self.f.sendmail = lambda **kwargs: self.f.emails.append(kwargs) or D(sender="store@example.com")
		self.assertEqual(self.m.report_pdf(self.report), b"%PDF-standard")
		self.assertEqual(set(c[2] for c in calls), {self.m.PRINT_FORMAT})
		self.assertFalse(self.f.flags.get("ignore_print_permissions"))

	def test_email_attaches_the_standard_pdf_and_keeps_the_csv(self):
		emails = importlib.import_module("retail_consignor_management.report_emails")
		self.f.sendmail = lambda **kwargs: self.f.emails.append(kwargs) or D(sender="store@example.com")
		consignor = D(name="a@example.com", first_name="Ann", brand_name="A", portal_user=None)
		self.f.render_template = lambda path, context: context["content"]
		with mock.patch.object(emails, "get_store_name", lambda: "Store"):
			emails.queue_email(self.report, consignor, "a@example.com")
		attachments = self.f.emails[0]["attachments"]
		self.assertEqual([a["fname"] for a in attachments], ["CSR-A.pdf", "CSR-A.csv"])
		self.assertEqual(attachments[0]["fcontent"], b"%PDF-test")

	def test_month_end_handles_leap_years(self):
		self.assertEqual(self.m.month_end("2028-02"), "2028-02-29")
		self.assertEqual(self.m.month_end("2026-02"), "2026-02-28")
		with self.assertRaises(self.f.ValidationError):
			self.m.month_end("2026-13")


if __name__ == "__main__":
	unittest.main()
