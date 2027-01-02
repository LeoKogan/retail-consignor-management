"""Offline tests for consignor stock return, drop-off and transfer portal lists."""

import csv
import importlib
import io
import json
import types
from datetime import date, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from test_offline import D, OfflineTest, PermissionError_, ValidationError
from test_portal_dropoff_flow import render

ME = "artist@example.com"
OTHER = "other@example.com"
WEST = "West - CGS"
SOUTH = "South - CGS"
FOREIGN = "Foreign - CGS"


class StockMovementListsTests(OfflineTest):
	def patch(self, target, name, value):
		patcher = mock.patch.object(target, name, value, create=True)
		patcher.start()
		self.addCleanup(patcher.stop)

	def setUp(self):
		super().setUp()
		self.consignment(stock=0)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		self.s.find("Store Consignor", ME)[0].update(portal_user=ME, prefix="ME")
		self.s.add("Store Consignor", name=OTHER, portal_user=OTHER, prefix="OTHER")
		self.s.add("DocType", name="Consignor Ledger Entry")
		for warehouse, label in ((WEST, "CFM West"), (SOUTH, "CFM South"), (FOREIGN, "Foreign outlet")):
			self.s.add("Warehouse", name=warehouse, warehouse_name=label)
		for name, product, owner in (
			("ali-cup-001", "Ceramic Cup", ME),
			("ali-mug-002", "Blue Mug", ME),
			("other-secret-001", "Foreign Product", OTHER),
		):
			self.s.add("Consignor Product", name=name, product_sku=name, product_name=product,
			           email_id=owner, product_sell_price=12.5, approval_status="Approved", has_variants=0)
		self.f.session.user = ME
		self.f.user_roles = ["Consignor"]
		self.f.local = types.SimpleNamespace(response=D(), flags=D(), request=types.SimpleNamespace(path="/"))
		self.patch(self.f, "as_json", json.dumps)
		self.f._dict = D

		self.start = date(2026, 9, 1)
		for i in range(105):
			self.add_documents(i, ME, "OWN")
		self.add_documents(200, OTHER, "OTHER")
		# Approval of a return creates a linked adjustment, which must not appear twice.
		self.s.add("Consignor Adjustment", name="LINKED-ADJ", consignor=ME, consignor_return="OWN-RET-000",
		           status="Linked only", date="2026-12-29", modified="2026-12-29")
		self.s.add("Consignor Ledger Entry", name="NOT-TRANSFER", consignor=ME, posting_date="2026-12-29",
		           entry_type="Adjustment", qty=1, reference_doctype="Consignor Product",
		           reference_name="ali-cup-001", creation="2026-12-29")
		self.lists = importlib.import_module("retail_consignor_management.portal_lists")

	def day(self, i):
		return (self.start + timedelta(days=i % 100)).isoformat() if i < 200 else "2026-12-30"

	def add_documents(self, i, owner, prefix):
		day = self.day(i)
		outlet = FOREIGN if owner == OTHER else (SOUTH if i % 2 else WEST)
		first, second = ("other-secret-001", "other-secret-001") if owner == OTHER else ("ali-cup-001", "ali-mug-002")
		names = {first: "Foreign Product" if owner == OTHER else "Ceramic Cup",
		         second: "Foreign Product" if owner == OTHER else "Blue Mug"}
		if owner == ME:
			names = {"ali-cup-001": "Ceramic Cup", "ali-mug-002": "Blue Mug"}
		modified = f"2026-12-01 {i // 60:02d}:{i % 60:02d}:00"
		drop = f"{prefix}-DROP-{i:03d}"
		self.s.add("Consignor Dropoff", name=drop, consignor=owner, docstatus=0,
		           delivery_date=day, dropoff_date=day + " 09:00:00", modified=modified,
		           status="Sent" if i % 2 else "Received", custom_target_warehouse=outlet, total_items=2)
		lines = [first, second] if i == 3 or owner == OTHER else [first]
		for idx, product in enumerate(lines, 1):
			self.s.add("Consignor Dropoff Item", parent=drop, parenttype="Consignor Dropoff", idx=idx,
			           product=product, item_description=names[product], quantity=2 if idx == 1 else 1)
		if i % 2 == 0 or owner == OTHER:
			ret = f"{prefix}-RET-{i:03d}"
			self.s.add("Consignor Return", name=ret, consignor=owner, return_date=day, modified=modified,
			           status="Draft" if owner == OTHER else ("Pending Approval" if i % 4 == 0 else "Approved"),
			           return_warehouse=outlet, remarks="")
			for idx, product in enumerate(lines, 1):
				self.s.add("Consignor Return Item", parent=ret, parenttype="Consignor Return", idx=idx,
				           product=product, product_name=names[product], qty=1 if idx == 1 else 4,
				           reason="Unsold")
		else:
			adj = f"{prefix}-ADJ-{i:03d}"
			self.s.add("Consignor Adjustment", name=adj, consignor=owner, date=day, modified=modified,
			           status="Prepared" if i % 4 == 1 else "Approved", custom_source_warehouse=outlet,
			           consignor_return=None, comments="<p>Desk return</p>")
			for idx, product in enumerate(lines, 1):
				self.s.add("Consignor Dropoff Products", parent=adj, parenttype="Consignor Adjustment", idx=idx,
				           product_name=product, quantity=3, notes="")
		self.s.add(
			"Consignor Ledger Entry", name=f"{prefix}-TR-{i:03d}", consignor=owner, posting_date=day,
			entry_type="Transfer", qty=-1 if i == 4 else 2, amount=0, reference_doctype="Consignor Product",
			reference_name=second if i == 3 else first, outlet=outlet,
			# Imported history is created in reverse order; the transfer date still decides.
			creation=f"2027-01-01 00:00:{0:02d}", docstatus=0,
			remarks=("Cancelled: " if i == 4 or owner == OTHER else "") + "Moved between stores",
		)

	kinds = {
		"returns": ("consignor_return", "returns"),
		"dropoffs": ("consignor_dropoff", "dropoffs"),
		"transfers": ("consignor_adjustments", "recent_adjustments"),
	}

	def module(self, kind):
		return importlib.import_module("retail_consignor_management.www." + self.kinds[kind][0])

	def path(self, kind):
		return {"returns": "/consignor-return", "dropoffs": "/consignor-dropoff",
		        "transfers": "/consignor-transfer"}[kind]

	def load(self, kind, **params):
		self.f.form_dict = D(params)
		self.f.local.request = types.SimpleNamespace(path=self.path(kind))
		context = D()
		self.module(kind).get_context(context)
		return context

	def rows(self, kind, **params):
		return self.load(kind, **params)[self.kinds[kind][1]]

	def names(self, kind, **params):
		return [row.name for row in self.rows(kind, **params)]

	def export(self, kind, **params):
		self.f.form_dict = D(params)
		self.f.local.response = D()
		self.f.local.request = types.SimpleNamespace(path="/api/method/retail_consignor_management.portal_lists.export_" + kind)
		getattr(self.lists, "export_" + kind)(**params)
		response = self.f.local.response
		self.assertEqual(response.type, "download")
		return list(csv.reader(io.StringIO(response.filecontent.decode("utf-8-sig"))))

	def field(self, context, name):
		return next(f for f in context.portal_list["fields"] if f["name"] == name)

	def suffix(self, kind, i):
		if kind == "dropoffs":
			return f"OWN-DROP-{i:03d}"
		if kind == "transfers":
			return f"OWN-TR-{i:03d}"
		return f"OWN-RET-{i:03d}" if i % 2 == 0 else f"OWN-ADJ-{i:03d}"

	def html(self, kind, context):
		fake = D(utils=D(formatdate=lambda value, fmt=None: str(value)), format=lambda value, options=None: str(value))
		return render("www/" + self.kinds[kind][0] + ".html", **context, frappe=fake)

	def test_default_and_selectable_pages_include_older_documents(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				context = self.load(kind)
				info = context.portal_list
				self.assertEqual((info["total"], info["first"], info["last"], info["size"]), (105, 1, 10, 10))
				self.assertEqual(tuple(info["sizes"]), (10, 20, 50))
				self.assertEqual(info["path"], self.path(kind))
				self.assertEqual(
					[r.name for r in context[self.kinds[kind][1]]],
					[self.suffix(kind, i) for i in range(99, 89, -1)],
				)
				for size, expected in (("10", 10), ("20", 20), ("50", 50), ("100", 10), ("bad", 10)):
					self.assertEqual(len(self.rows(kind, per_page=size)), expected)
				seen = []
				for page in range(1, 12):
					seen += self.names(kind, page=str(page))
				self.assertEqual(len(seen), 105)
				self.assertEqual(len(set(seen)), 105)
				self.assertIn(self.suffix(kind, 0), seen)
				self.assertNotIn("LINKED-ADJ", seen)
				self.assertNotIn("NOT-TRANSFER", seen)
				self.assertFalse(any(name.startswith("OTHER") for name in seen))
				self.assertIsNone(self.load(kind, page="11").portal_list["next_url"])

	def test_combined_filters(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				day = self.day(2)
				status = {"returns": "Approved", "dropoffs": "Received", "transfers": "Completed"}[kind]
				names = self.names(kind, date_from=day, date_to=day, status=status, outlet=WEST, q="cErAmIc")
				self.assertEqual(names, [self.suffix(kind, 102), self.suffix(kind, 2)])
				self.assertEqual(self.names(kind, outlet=SOUTH, date_from=self.day(3), date_to=self.day(3)),
				                 [self.suffix(kind, 103), self.suffix(kind, 3)])

	def test_search_matches_sku_or_name_of_any_line(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				for term in ("ALI-MUG-002", "ali-mug", "blue MUG"):
					self.assertEqual(self.names(kind, q=term), [self.suffix(kind, 3)])
				self.assertEqual(self.names(kind, q="Foreign Product"), [])
				self.assertEqual(self.names(kind, q="other-secret-001"), [])
				# Searching is limited to products, not document numbers.
				self.assertEqual(self.names(kind, q=self.suffix(kind, 3)), [])

	def test_return_status_options_are_union_of_own_returns_and_adjustments(self):
		context = self.load("returns")
		self.assertEqual(
			[o["value"] for o in self.field(context, "status")["options"]],
			["Approved", "Pending Approval", "Prepared"],
		)
		for status in ("Approved", "Pending Approval", "Prepared"):
			with self.subTest(status=status):
				exported = self.export("returns", status=status)
				self.assertGreater(len(exported), 1)
				self.assertEqual({row[2] for row in exported[1:]}, {status})
		approved = {row[0] for row in self.export("returns", status="Approved")[1:]}
		self.assertTrue(any("-RET-" in name for name in approved))
		self.assertTrue(any("-ADJ-" in name for name in approved))
		self.assertEqual(self.load("transfers", status="Cancelled").portal_list["total"], 1)

	def test_sorting_by_date_and_status(self):
		dates = {
			"returns": lambda r: str(r.return_date),
			"dropoffs": lambda r: str(r.delivery_date or r.dropoff_date)[:10],
			"transfers": lambda r: str(r.posting_date),
		}
		for kind in self.kinds:
			with self.subTest(kind=kind):
				ascending = self.rows(kind, sort="date", direction="asc", per_page="50")
				days = [dates[kind](r) for r in ascending]
				self.assertEqual(days, sorted(days))
				self.assertEqual(days[0], self.day(0))
				self.assertEqual(
					self.names(kind, sort="date", direction="desc"),
					self.names(kind),
				)
				for direction in ("asc", "desc"):
					all_rows = []
					for page in ("1", "2", "3"):
						all_rows += self.rows(kind, sort="status", direction=direction, per_page="50", page=page)
					labels = self.lists_status_labels(kind)
					statuses = [labels.get(r.status, r.status).casefold() for r in all_rows]
					self.assertEqual(statuses, sorted(statuses, reverse=direction == "desc"))
				self.assertEqual(self.names(kind, sort="unknown", direction="asc"), self.names(kind))

	def lists_status_labels(self, kind):
		if kind == "returns":
			return importlib.import_module("retail_consignor_management.portal_stock_lists").RETURN_STATUS_LABELS
		return {}

	def test_dropoff_without_delivery_date_uses_dropoff_date_for_filtering(self):
		self.s.add("Consignor Dropoff", name="OLD-DROP", consignor=ME, docstatus=0, delivery_date=None,
		           dropoff_date="2026-01-05 10:00:00", status="Received", modified="2026-01-05",
		           custom_target_warehouse=WEST)
		self.assertEqual(self.names("dropoffs", date_from="2026-01-05", date_to="2026-01-05"), ["OLD-DROP"])
		self.assertEqual(self.names("dropoffs", page="11")[-1], "OLD-DROP")

	def test_url_state_clear_and_templates(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				params = dict(outlet=WEST, q="cup", sort="status", direction="asc", per_page="20")
				context = self.load(kind, **params)
				info = context.portal_list
				query = parse_qs(urlsplit(info["next_url"]).query)
				self.assertEqual(query, {**{k: [v] for k, v in params.items()}, "page": ["2"]})
				self.assertEqual(info["clear_url"], self.path(kind))
				export_query = parse_qs(urlsplit(info["export_url"]).query)
				self.assertEqual(export_query["outlet"], [WEST])
				self.assertEqual(export_query["q"], ["cup"])
				self.assertEqual(export_query["sort"], ["status"])
				html = self.html(kind, context)
				for text in ("Export CSV", ">Clear<", ">Next<", "Showing 1–20", 'name="date_from"',
				             'name="date_to"', 'name="status"', 'name="outlet"', 'name="q"'):
					self.assertIn(text, html)
				escaped = self.html(kind, self.load(kind, q='<script>alert(1)</script>'))
				self.assertNotIn("<script>alert(1)</script>", escaped)
				self.assertIn("match your filters.", escaped)

		self.assertIn('id="new-return"', self.html_as_manager("returns"))
		for row in self.s.find("Consignor Return", {"consignor": ME, "status": "Pending Approval"}):
			row.status = "Approved"
		self.assertIn('id="new-dropoff"', self.html("dropoffs", self.load("dropoffs")))
		self.assertIn('data-open-import', self.html("dropoffs", self.load("dropoffs")))

	def html_as_manager(self, kind):
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		try:
			return self.html(kind, self.load(kind, consignor="ME"))
		finally:
			self.f.session.user = ME
			self.f.user_roles = ["Consignor"]

	def test_csv_exports_every_line_of_filtered_documents(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				exported = self.export(kind, outlet=SOUTH, sort="date", direction="asc", page="2", per_page="10")
				extra = "Retail price" if kind == "dropoffs" else "Reason"
				places = ["From", "To"] if kind == "transfers" else ["Outlet"]
				self.assertEqual(exported[0], ["Document", "Date", "Status", *places, "SKU", "Product", "Qty", extra])
				expected = 52 + (0 if kind == "transfers" else 1)
				self.assertEqual(len(exported) - 1, expected)
				self.assertEqual({row[4 if kind == "transfers" else 3] for row in exported[1:]}, {"CFM South"})
				self.assertEqual([row[1] for row in exported[1:]], sorted(row[1] for row in exported[1:]))
				self.assertNotIn("OTHER", str(exported))
				self.assertNotIn("NOT-TRANSFER", str(exported))

		day = self.day(3)
		self.assertEqual(
			self.export("returns", date_from=day, date_to=day, q="mug"),
			[
				["Document", "Date", "Status", "Outlet", "SKU", "Product", "Qty", "Reason"],
				["OWN-ADJ-003", day, "Approved", "CFM South", "ALI-CUP-001", "Ceramic Cup", "3", "Desk return"],
				["OWN-ADJ-003", day, "Approved", "CFM South", "ALI-MUG-002", "Blue Mug", "3", "Desk return"],
			],
		)
		self.assertEqual(
			self.export("dropoffs", date_from=day, date_to=day, q="mug")[1:],
			[
				["OWN-DROP-003", day, "Sent", "CFM South", "ALI-CUP-001", "Ceramic Cup", "2", "12.5"],
				["OWN-DROP-003", day, "Sent", "CFM South", "ALI-MUG-002", "Blue Mug", "1", "12.5"],
			],
		)
		self.assertEqual(self.export("returns", date_from=self.day(0), date_to=self.day(0))[1][7], "Unsold")

	def test_other_consignors_and_guest_cannot_read_or_export(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				context = self.load(kind, consignor=OTHER, per_page="50")
				self.assertFalse(any(r.name.startswith("OTHER") for r in context[self.kinds[kind][1]]))
				self.assertEqual(
					{o["value"] for o in self.field(context, "outlet")["options"]}, {WEST, SOUTH}
				)
				self.assertNotIn("OTHER-", str(self.export(kind, consignor=OTHER)))
				foreign = self.load(kind, outlet=FOREIGN)
				self.assertTrue(foreign.portal_list["errors"])
				self.assertEqual(foreign[self.kinds[kind][1]], [])
				with self.assertRaises(ValidationError):
					self.export(kind, outlet=FOREIGN)

				detail = {"entry": "OTHER-TR-200"} if kind == "transfers" else {
					"name": "OTHER-RET-200" if kind == "returns" else "OTHER-DROP-200"}
				self.assertEqual(self.rows(kind, **detail), [])

		self.f.session.user = "Guest"
		self.f.user_roles = []
		for kind in self.kinds:
			with self.subTest(kind=kind, user="Guest"):
				with self.assertRaises(self.f.Redirect):
					self.export(kind)

	def test_staff_selection_is_kept_in_links(self):
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		for kind in self.kinds:
			with self.subTest(kind=kind):
				context = self.load(kind, consignor="OTHER")
				self.assertEqual([r.name for r in context[self.kinds[kind][1]]], [
					{"returns": "OTHER-RET-200", "dropoffs": "OTHER-DROP-200", "transfers": "OTHER-TR-200"}[kind]
				])
				self.assertEqual(context.portal_list["clear_url"], self.path(kind) + "?consignor=OTHER")
				self.assertIn("consignor=OTHER", context.portal_list["export_url"])
				self.f.form_dict = D(consignor="OTHER")

	def test_detail_views_ignore_list_filters(self):
		filters = dict(status="Rejected", q="nothing matches", page="5")
		for kind, params in (
			("returns", dict(name="OWN-RET-000")),
			("returns", dict(name="LINKED-ADJ")),
			("returns", dict(name="OWN-ADJ-001")),
			("dropoffs", dict(name="OWN-DROP-000")),
			("transfers", dict(entry="OWN-TR-000")),
		):
			with self.subTest(kind=kind, params=params):
				context = self.load(kind, **params, **filters)
				rows = context[self.kinds[kind][1]]
				expected = "OWN-RET-000" if params.get("name") == "LINKED-ADJ" else next(iter(params.values()))
				self.assertEqual([r.name for r in rows], [expected])
				self.assertFalse(context.portal_list)
				html = self.html(kind, context)
				self.assertNotIn("Export CSV", html)
				self.assertIn("1 product · ", html)

	def test_product_and_unit_counts(self):
		day = self.day(3)
		html = self.html("dropoffs", self.load("dropoffs", date_from=day, date_to=day, q="mug"))
		self.assertIn("2 products · 3 units", html)
		html = self.html("returns", self.load("returns", date_from=day, date_to=day, q="mug"))
		self.assertIn("2 products · 6 units", html)
		html = self.html("returns", self.load("returns", name="OWN-RET-000"))
		self.assertIn("1 product · 1 unit<", html)
		html = self.html("transfers", self.load("transfers", status="Cancelled"))
		self.assertIn("1 product · 1 unit<", html)
		html = self.html("transfers", self.load("transfers", date_from=day, date_to=day, q="mug"))
		self.assertIn("1 product · 2 units", html)

		empty = render("templates/includes/portal_order_count.html")
		self.assertEqual(empty.strip(), "")
		from jinja2 import Environment, FileSystemLoader
		from test_portal_dropoff_flow import APP
		env = Environment(loader=FileSystemLoader(str(APP)), autoescape=True)
		template = env.get_template("templates/includes/portal_order_count.html").module
		self.assertEqual(str(template.count([])), "0 products · 0 units")
		self.assertEqual(str(template.count([{"qty": None}, {"qty": 1}])), "2 products · 1 unit")

	def test_invalid_dates(self):
		for kind in self.kinds:
			with self.subTest(kind=kind):
				context = self.load(kind, date_from="2026-12-10", date_to="2026-01-01")
				self.assertIn("Start date cannot be after end date.", context.portal_list["errors"])
				self.assertEqual(context[self.kinds[kind][1]], [])

	def entry(self, name, qty, outlet, remarks, entry_type="Transfer", product="ali-cup-001", **values):
		self.s.add("Consignor Ledger Entry", **{**dict(
			name=name, consignor=ME, posting_date="2026-12-31", entry_type=entry_type, qty=qty, amount=0,
			reference_doctype="Consignor Product", reference_name=product, outlet=outlet, remarks=remarks,
			creation="2026-12-31 10:00:00", docstatus=0, owner="staff@example.com"), **values})

	def move(self, name, number, product="ali-cup-001", label="Ceramic Cup", qty=1, cancelled=False, **values):
		"""The two rows a transfer from West to South writes for each product."""
		remarks = ("Cancelled: " if cancelled else "") + f"{label}: CFM West to CFM South · {number}"
		for side, outlet, change in (("out", WEST, -qty), ("in", SOUTH, qty)):
			self.entry(f"{name}-{side}", change * (-1 if cancelled else 1), outlet, remarks, product=product, **values)

	IMPORTED = "external-pos-transfer:35830c4a | Trans QUE8 - Thu, Nov 26, 2026 | archived; current stock unchanged"

	def test_a_transfer_is_one_row_with_its_products(self):
		for number, title in ((self.IMPORTED, "Trans QUE8 - Thu, Nov 26, 2026"), ("MAT-STE-2026-00007", "MAT-STE-2026-00007")):
			with self.subTest(title=title):
				self.move(title + "-a", number, qty=2)
				self.move(title + "-b", number, product="ali-mug-002", label="Blue Mug · large: tall")
				found = [row for row in self.rows("transfers") if row.name == title]
				self.assertEqual(len(found), 1)
				row = found[0]
				self.assertEqual((row.origin, row.destination, row.status), ("CFM West", "CFM South", "Completed"))
				self.assertEqual([(line["product"], line["qty"]) for line in row.line_items],
				                 [("ali-mug-002", 1), ("ali-cup-001", 2)])
				for outlet in (WEST, SOUTH):  # found from both ends
					self.assertIn(title, self.names("transfers", outlet=outlet))
				context = self.load("transfers", entry=title + "-b-in")
				self.assertEqual([r.name for r in context.recent_adjustments], [title])
				html = self.html("transfers", context)
				for text in ("CFM West → CFM South", "2 products · 3 units", "ALI-CUP-001", "ALI-MUG-002", '<details class="cx-order" open>'):
					self.assertIn(text, html)
				self.assertNotIn("35830c4a", html)
				self.assertEqual([r[3:7] for r in self.export("transfers", q="mug", date_from="2026-12-31") if r[0] == title],
				                 [["CFM West", "CFM South", "ALI-MUG-002", "Blue Mug"], ["CFM West", "CFM South", "ALI-CUP-001", "Ceramic Cup"]])

	def test_a_cancelled_transfer_stays_one_row(self):
		self.move("T", "MAT-STE-1", qty=2)
		self.move("C", "MAT-STE-1", qty=2, cancelled=True, posting_date="2027-01-01")
		row = self.rows("transfers")[0]
		self.assertEqual((row.name, row.status, row.posting_date, row.origin, row.destination),
		                 ("MAT-STE-1", "Cancelled", "2026-12-31", "CFM West", "CFM South"))
		self.assertEqual([line["qty"] for line in row.line_items], [2])

	def test_a_transfer_between_several_stores_names_them_per_product(self):
		self.move("A", "MAT-STE-2")
		remarks = "Blue Mug: CFM South to another outlet · MAT-STE-2"
		self.entry("B-out", -1, SOUTH, remarks, product="ali-mug-002")
		self.entry("B-in", 1, None, remarks, product="ali-mug-002")
		row = self.rows("transfers")[0]
		self.assertTrue(row.several_routes)
		self.assertEqual([(line["origin"], line["destination"]) for line in row.line_items],
		                 [("CFM South", "another outlet"), ("CFM West", "CFM South")])

	def adjustments(self, **params):
		self.f.form_dict = D(params)
		self.f.local.request = types.SimpleNamespace(path="/consignor-adjustments")
		context = D()
		self.module("transfers").get_context(context)
		return context

	def test_adjustments_and_counts_are_one_row_each(self):
		for i, (product, label) in enumerate((("ali-cup-001", "Ceramic Cup"), ("ali-mug-002", "Blue Mug"))):
			self.entry(f"LOST-{i}", -2, WEST, f"Shelf · fell · {label} · paid by the store", "Lost", product,
			           amount=10, creation=f"2026-12-31 10:00:0{i}.5")
			self.entry(f"COUNT-{i}", -i, WEST, f"{label}: counted {5 - i}, expected 5"
			           + (" · missing, paid by the store" if i else "") + " · Year end", "Inventory Count", product,
			           amount=5 * i, creation=f"2026-12-31 11:00:0{i}")
		# The same note later the same day is another adjustment.
		self.entry("LOST-LATER", -1, WEST, "Shelf · fell · Blue Mug · paid by the store", "Lost", "ali-mug-002",
		           creation="2026-12-31 15:00:00")
		context = self.adjustments()
		self.assertFalse(context.transfer_page)
		rows = context.recent_adjustments
		self.assertEqual([(r.name, len(r.line_items), r.note, r.amount) for r in rows], [
			("LOST-LATER", 1, "Shelf · fell", 0), ("COUNT-0", 2, "Year end", 5), ("LOST-0", 2, "Shelf · fell", 20),
			("NOT-TRANSFER", 1, "", 0)])
		self.assertEqual([(l["expected"], l["counted"], l["qty"]) for l in rows[1].line_items], [(5, 5, 0), (5, 4, -1)])
		html = self.html("transfers", context)
		for text in ("2 products · 1 with a difference · &#36;5.00", "2 products · 4 units · &#36;20.00", "Export CSV", "Missing, paid by the store"):
			self.assertIn(text, html)
		self.assertEqual([r.name for r in self.adjustments(entry="LOST-1").recent_adjustments], ["LOST-0"])
		self.assertEqual([r.name for r in self.adjustments(status="Inventory count").recent_adjustments], ["COUNT-0"])
		self.assertEqual(self.adjustments(entry="OTHER-TR-200").recent_adjustments, [])
		# Older ledger links opened transfers on this page.
		old = self.adjustments(entry="OWN-TR-003")
		self.assertTrue(old.transfer_page)
		self.assertEqual([r.name for r in old.recent_adjustments], ["OWN-TR-003"])

		self.f.local.request = types.SimpleNamespace(path="/api/method/retail_consignor_management.portal_lists.export_adjustments")
		self.f.form_dict = D()
		self.f.local.response = D()
		self.lists.export_adjustments()
		exported = list(csv.reader(io.StringIO(self.f.local.response.filecontent.decode("utf-8-sig"))))
		self.assertEqual(exported[0], ["Document", "Date", "Type", "Outlet", "SKU", "Product", "Qty", "Reason"])
		self.assertEqual(len(exported), 7)
