"""Offline tests for shared consignor portal lists and CSV exports."""

import copy
import csv
import importlib
import io
import json
import types
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from test_offline import D, OfflineTest, PermissionError_, ValidationError
from test_portal_dropoff_flow import render
from test_portal_products import Links

ROOT = Path(__file__).resolve().parents[1]
ME = "artist@example.com"
OTHER = "other@example.com"

PAGES = {
	"ledger": ("consignor_ledger", "entries"),
	"payouts": ("consignor_payout", "payouts"),
	"fees": ("consignor_fees", "fees"),
	"monthly_reports": ("consignor_monthly_report", "reports"),
	"sales": ("consignor_sales", "rows"),
}


class PortalListsTests(OfflineTest):
	def patch(self, target, name, value):
		patcher = mock.patch.object(target, name, value, create=True)
		patcher.start()
		self.addCleanup(patcher.stop)

	def setUp(self):
		super().setUp()
		self.wh = self.consignment(stock=0)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		self.s.find("Store Consignor", ME)[0].update(portal_user=ME, prefix="ME")
		self.s.add("Store Consignor", name=OTHER, portal_user=OTHER, prefix="OTHER", consignor_rate=50)
		self.s.add("DocType", name="Consignor Ledger Entry")
		self.f.session.user = ME
		self.f.user_roles = ["Consignor"]
		self.f.local = types.SimpleNamespace(response=D(), flags=D())

		metadata = {}
		for path in (ROOT / "retail_consignor_management/retail_consignor_management/doctype").glob("*/*.json"):
			data = json.loads(path.read_text())
			if isinstance(data, dict) and "fields" in data and data.get("doctype") == "DocType":
				metadata[data["name"]] = {f["fieldname"]: D(f) for f in data["fields"]}
		self.patch(self.f, "get_meta", lambda dt: D(get_field=lambda name: metadata.get(dt, {}).get(name),
		                                           has_field=lambda name: name in metadata.get(dt, {})))
		self.patch(self.f, "get_single", lambda dt: D(charge_rent=0))

		self.sales = []
		for i in range(25):
			self.add(i, ME)
		self.add(0, OTHER, other=True)

		self.lists = importlib.import_module("retail_consignor_management.portal_lists")
		self.modules = {
			kind: importlib.import_module("retail_consignor_management.www." + page)
			for kind, (page, _) in PAGES.items()
		}
		sales = self.modules["sales"]

		def execute(filters):
			filters = dict(filters)
			rows = []
			for row in self.sales:
				if filters.get("consignor") and row.consignor != filters["consignor"]:
					continue
				if filters.get("invoice"):
					if row.sale_record != filters["invoice"]:
						continue
				elif not (filters["from_date"] <= row.sale_date <= filters["to_date"]):
					continue
				if filters.get("outlet") and row.outlet != filters["outlet"]:
					continue
				rows.append(copy.copy(row))
			return [], rows, None, {"data": {"labels": [], "datasets": []}, "type": "line"}, []

		self.patch(sales, "execute", execute)
		self.patch(sales, "today", lambda: "2026-12-31")
		self.patch(sales, "get_first_day", lambda value: "2026-12-01")

	def add(self, i, owner, other=False):
		prefix = "OTHER-" if other else "OWN-"
		name = prefix + f"{i:03d}"
		day = f"2026-12-{i + 1:02d}"
		cancelled = i == 24
		self.s.add(
			"Consignor Ledger Entry", name="L-" + name, consignor=owner, posting_date=day,
			posting_time="10:00:00", creation=day + " 10:00:00",
			entry_type="Payout" if i % 2 else "Sale", qty=-1 if not i % 2 else 0,
			qty_holding=100 - i, amount=float(i + 1), reference_doctype="POS Invoice",
			reference_name=name, invoice_number=f"INV-{i:03d}", remarks=f"SKU-{i:03d} Ceramic cup",
			outlet=self.wh,
		)
		self.s.add(
			"Consignor Payout", name="P-" + name, consignor=owner, docstatus=2 if cancelled else 1,
			payout_date=day, payout_amount=float(i + 10), status="Paid" if i % 2 else "Pending",
			payment_method="Cheque" if i % 2 else "e-Transfer", cheque_number=f"CHQ-{i:03d}",
			bank_account="PRIVATE-BANK-NUMBER",
		)
		line = D(parent="F-" + name, parenttype="Consignor Fee", description=f"Shelf {i:03d}",
		         outlet=None, qty=1, rate=5, amount=5)
		self.s.add(
			"Consignor Fee", name="F-" + name, consignor=owner, docstatus=2 if cancelled else 1,
			posting_date=day, fee_type="Rent" if i % 2 else "Other", total_amount=float(i + 5),
			items=[dict(line)],
		)
		self.s.add("Consignor Fee Item", **dict(line))
		month = f"{2024 + i // 12}-{i % 12 + 1:02d}"
		self.s.add(
			"Consignor Sales Report", name="R-" + name, email_id=owner, month_of_sales=month,
			report_date=day, total_month_sales=float(i + 100), total_gst=1,
			total_payment_to_consignor=float(i + 50), closing_balance=float(i),
			report_status="Sent" if i % 2 else "New",
		)
		self.sales.append(D(
			sale_date=day, consignor=owner, sku=f"SKU-{i:03d}", product_name=f"Ceramic cup {i:03d}",
			quantity=-1 if i == 3 else 1, invoice_number=f"INV-{i:03d}", sale_record=name,
			outlet=self.wh, outlet_name="Stores", retail_amount=float(2 * (i + 1)),
			consignor_share=float(i + 1), store_share=float(i + 1), product=None,
		))

	def load(self, kind, **params):
		self.f.form_dict = D(params)
		context = D()
		self.modules[kind].get_context(context)
		return context

	def rows(self, kind, **params):
		return self.load(kind, **params)[PAGES[kind][1]]

	def export(self, kind, **params):
		self.f.form_dict = D(params)
		self.f.local.response = D()
		getattr(self.lists, "export_" + kind)(**params)
		response = self.f.local.response
		self.assertTrue(response.filecontent.startswith(b"\xef\xbb\xbf"))
		self.assertEqual(response.type, "download")
		self.assertEqual(response.content_type, "text/csv")
		self.assertEqual(response.display_content_as, "attachment")
		self.assertRegex(response.filename, r"^consignor-[a-z-]+-\d{4}-\d{2}-\d{2}\.csv$")
		return list(csv.reader(io.StringIO(response.filecontent.decode("utf-8-sig"))))

	def test_default_pagination_and_page_sizes_on_every_page(self):
		for kind in PAGES:
			with self.subTest(kind=kind):
				first = self.load(kind)
				info = first.portal_list
				self.assertEqual((info["total"], info["first"], info["last"], info["size"]), (25, 1, 20, 20))
				self.assertEqual(len(first[PAGES[kind][1]]), 20)
				second = self.load(kind, page="2")
				self.assertEqual((second.portal_list["first"], second.portal_list["last"]), (21, 25))
				self.assertEqual(len(second[PAGES[kind][1]]), 5)
				for size, count in (("20", 20), ("50", 25), ("100", 25), ("9999", 20), ("bad", 20)):
					self.assertEqual(len(self.rows(kind, per_page=size)), count)
				self.assertEqual(self.load(kind, page="100").portal_list["page"], 2)

	def test_every_column_sorts_and_exports_all_matching_rows(self):
		for kind in PAGES:
			initial = self.load(kind)
			headers = initial.portal_list["headers"]
			for index, header in enumerate(headers):
				for direction in ("asc", "desc"):
					with self.subTest(kind=kind, column=header["key"], direction=direction):
						context = self.load(kind, sort=header["key"], direction=direction, page="2")
						self.assertEqual(context.portal_list["sort"], header["key"])
						exported = self.export(kind, sort=header["key"], direction=direction, page="2", per_page="20")
						self.assertEqual(exported[0], [h["label"] for h in headers])
						self.assertEqual(len(exported), 26)
						self.assertNotIn("OTHER-", str(exported))
						self.assertNotIn("PRIVATE-BANK-NUMBER", str(exported))
						offset = 20
						export_context = D(_portal_export=True)
						self.f.form_dict = D(sort=header["key"], direction=direction)
						self.modules[kind].get_context(export_context)
						# The second page is exactly the corresponding part of the full export.
						visible = list(context[PAGES[kind][1]])
						self.assertEqual(len(visible), len(export_context._portal_csv[1 + offset:]))

	def test_ledger_filters_default_order_and_historical_balances(self):
		context = self.load("ledger")
		self.assertEqual(context.entries[0].name, "L-OWN-024")
		self.assertIn("Total Stock Holding", [h["label"] for h in context.portal_list["headers"]])

		context = self.load(
			"ledger", date_from="2026-12-03", date_to="2026-12-09", entry_type="Sale",
			outlet=self.wh, reference="ceramic", sort="date", direction="asc",
		)
		self.assertEqual([e.name for e in context.entries], ["L-OWN-002", "L-OWN-004", "L-OWN-006", "L-OWN-008"])
		self.assertEqual([e.qty_holding for e in context.entries], [98, 96, 94, 92])
		self.assertEqual(context.totals["movement_qty"], -4)
		self.assertEqual(context.totals["amount"], 24)
		self.assertEqual([e.name for e in self.rows("ledger", reference="inv-004")], ["L-OWN-004"])
		self.assertEqual(self.rows("ledger", reference="%"), [])

		exported = self.export("ledger", entry_type="Sale", date_from="2026-12-03", date_to="2026-12-09",
		                       sort="amount", direction="desc", page=2)
		self.assertEqual([row[5] for row in exported[1:]], ["9.0", "7.0", "5.0", "3.0"])
		self.assertEqual(exported[0][4], "Total Stock Holding")

	def test_ledger_includes_entries_beyond_previous_500_limit(self):
		for i in range(510):
			self.s.add("Consignor Ledger Entry", name=f"OLD-{i}", consignor=ME, posting_date="2020-01-01",
			           entry_type="Sale", qty=0, qty_holding=0, amount=1, reference_name=f"OLD-REF-{i}")
		context = self.load("ledger", reference="OLD-REF-509")
		self.assertEqual([e.name for e in context.entries], ["OLD-509"])
		self.assertEqual(self.load("ledger").portal_list["total"], 535)

	def test_payout_fee_report_and_sales_filters(self):
		cases = [
			("payouts", dict(date_from="2026-12-02", date_to="2026-12-04", status="Paid",
			                 payment_method="Cheque", reference="chq-003"), "P-OWN-003"),
			("payouts", dict(status="Cancelled"), "P-OWN-024"),
			("fees", dict(fee_type="Rent", status="Charged", reference="shelf 005",
			              date_from="2026-12-06", date_to="2026-12-06"), "F-OWN-005"),
			("sales", dict(from_date="2026-12-03", to_date="2026-12-03", reference="ceramic",
			               outlet=self.wh, sale_type="sale"), "OWN-002"),
			("sales", dict(sale_type="return"), "OWN-003"),
		]
		cases.append(("monthly_reports", dict(month="2024-02", status="Sent", reference="own-001"), "R-OWN-001"))
		for kind, params, expected in cases:
			with self.subTest(kind=kind, params=params):
				rows = self.rows(kind, **params)
				key = "sale_record" if kind == "sales" else "name"
				self.assertEqual([r[key] for r in rows], [expected])
				self.assertEqual(len(self.export(kind, **params)), 2)

		self.assertEqual(len(self.rows("monthly_reports", date_from="2026-12-24", date_to="2026-12-25")), 2)
		sales = self.load("sales", reference="ceramic cup 002")
		self.assertEqual(sales.totals["retail_amount"], 6)
		self.assertEqual(self.load("payouts").payout_total, sum(i + 10 for i in range(24)))
		self.assertEqual(self.load("fees").fees_total, sum(i + 5 for i in range(24)))

	def test_links_preserve_filters_sorting_and_page_size(self):
		for kind in PAGES:
			with self.subTest(kind=kind):
				context = self.load(kind, reference="OWN", sort="date" if kind != "monthly_reports" else "month",
				                    direction="asc", per_page="20")
				# Sales references are invoice, SKU or product, so use a matching search there.
				if kind == "sales":
					context = self.load(kind, reference="ceramic", sort="date", direction="asc", per_page="20")
				info = context.portal_list
				next_query = parse_qs(urlsplit(info["next_url"]).query)
				self.assertEqual(next_query["page"], ["2"])
				self.assertEqual(next_query["direction"], ["asc"])
				self.assertIn("reference", next_query)
				key = "month" if kind == "monthly_reports" else "date"
				header = next(h for h in info["headers"] if h["key"] == key)
				self.assertEqual(parse_qs(urlsplit(header["url"]).query)["direction"], ["desc"])
				export_query = parse_qs(urlsplit(info["export_url"]).query)
				self.assertNotIn("page", export_query)
				self.assertEqual(export_query["reference"], next_query["reference"])

	def test_invalid_filters_and_sorting(self):
		for kind in PAGES:
			with self.subTest(kind=kind):
				default = [self.identity(r) for r in self.rows(kind)]
				bad = self.load(kind, sort="bank_account", direction="desc; drop table x")
				self.assertEqual(bad.portal_list["sort"], "")
				self.assertEqual([self.identity(r) for r in bad[PAGES[kind][1]]], default)
				params = {"from_date": "2026-02-30"} if kind == "sales" else {"date_from": "2026-02-30"}
				context = self.load(kind, **params)
				self.assertTrue(context.portal_list["errors"])
				self.assertEqual(context[PAGES[kind][1]], [])
				with self.assertRaises(ValidationError):
					self.export(kind, **params)

	@staticmethod
	def identity(row):
		return row.get("name") or row.get("sale_record")

	def test_other_consignors_and_unauthorized_users_cannot_read_or_export(self):
		for kind in PAGES:
			with self.subTest(kind=kind):
				context = self.load(kind, consignor=OTHER, per_page="100")
				self.assertEqual(context.portal_list["total"], 25)
				self.assertNotIn("OTHER-", str(context[PAGES[kind][1]]))
				exported = self.export(kind, consignor=OTHER)
				self.assertEqual(len(exported), 26)
				self.assertNotIn("OTHER-", str(exported))

		self.assertEqual(self.rows("payouts", name="P-OTHER-000"), [])
		self.assertEqual(self.rows("fees", name="F-OTHER-000"), [])
		self.assertEqual(self.rows("sales", invoice="OTHER-000"), [])
		with self.assertRaises(PermissionError_):
			self.load("monthly_reports", name="R-OTHER-000")

		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Sales Associate"]
		for kind in ("ledger", "payouts", "fees"):
			with self.subTest(kind=kind), self.assertRaises(PermissionError_):
				self.export(kind, consignor="ME")

		self.f.session.user = "stranger@example.com"
		self.f.user_roles = []
		for kind in [*PAGES, "products"]:
			with self.subTest(kind=kind), self.assertRaises(PermissionError_):
				self.export(kind)

	def test_staff_selection_is_preserved_without_email_in_links(self):
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		for kind in PAGES:
			with self.subTest(kind=kind):
				context = self.load(kind, consignor="OTHER")
				self.assertEqual(context.portal_list["total"], 1)
				for key in ("export_url", "clear_url"):
					url = context.portal_list[key]
					self.assertEqual(parse_qs(urlsplit(url).query).get("consignor"), ["OTHER"])
					self.assertNotIn("other%40", url)

	def test_csv_escapes_formula_text_and_preserves_numbers(self):
		entry = self.s.find("Consignor Ledger Entry", "L-OWN-000")[0]
		entry.reference_doctype = None
		entry.remarks = '=HYPERLINK("https://example.com") Café'
		exported = self.export("ledger", reference="HYPERLINK")
		self.assertEqual(exported[1][-1], "'=HYPERLINK(\"https://example.com\") Café")
		self.assertEqual(exported[1][3], "-1")
		for value in ("=1", "+1", "-1", "@SUM(A1)", "  =1", "\t=1", "\r=1"):
			self.assertEqual(self.lists.cell(value), "'" + value)
		self.assertEqual(self.lists.cell(-2), -2)
		self.assertEqual(self.lists.cell("Café"), "Café")

	def test_pages_open_for_staff_before_a_consignor_is_picked(self):
		fake = D(utils=D(formatdate=lambda value, fmt=None: str(value)),
		         format=lambda value, options=None: str(value))
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		for kind in ("ledger", "payouts", "fees", "monthly_reports"):
			with self.subTest(kind=kind):
				context = self.load(kind)
				self.assertFalse(context.consignor_name)
				html = render("www/" + PAGES[kind][0] + ".html", **context, frappe=fake)
				self.assertIn("Pick a consignor above to see their", html)
				self.assertNotIn("cx-table", html)

	def test_templates_render_controls_and_escape_filters(self):
		fake = D(utils=D(formatdate=lambda value, fmt=None: str(value)),
		         format=lambda value, options=None: str(value))
		for kind, (page, _) in PAGES.items():
			with self.subTest(kind=kind):
				context = self.load(kind)
				html = render("www/" + page + ".html", **context, frappe=fake)
				elements = Links(html).elements
				self.assertIn("Showing 1–20 of 25", html)
				self.assertIn("Export CSV", html)
				self.assertTrue(any(tag == "button" and a.get("form") == "clear-portal-list" for tag, a in elements))
				sorts = [a for tag, a in elements if tag == "a" and "cx-sort" in (a.get("class") or "")]
				if kind == "fees":
					self.assertIn("Sort by", html)
				else:
					self.assertEqual(len(sorts), len(context.portal_list["headers"]))
				context = self.load(kind, reference='"><script>alert(1)</script>')
				html = render("www/" + page + ".html", **context, frappe=fake)
				self.assertNotIn("<script>alert(1)</script>", html)

		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		context = self.load("sales", consignor="", invoice="")
		html = render("www/consignor_sales.html", **context, frappe=fake)
		self.assertIn("All consignors", html)
		self.assertIn("consignor=", context.portal_list["next_url"])
		context = self.load("sales", consignor="ME", invoice="OWN-001")
		html = render("www/consignor_sales.html", **context, frappe=fake)
		self.assertIn("Viewing sale", html)
		self.assertIn(("input", {"type": "hidden", "name": "invoice", "value": "OWN-001"}), Links(html).elements)
		self.assertEqual(len(self.export("sales", consignor="ME", invoice="OWN-001")), 2)
