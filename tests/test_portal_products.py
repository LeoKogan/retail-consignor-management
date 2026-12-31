"""Offline tests for consignor product list filters, sorting and ownership."""

import importlib
import json
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from test_offline import D, OfflineTest
from test_portal_dropoff_flow import render

ROOT = Path(__file__).resolve().parents[1]


class Links(HTMLParser):
	def __init__(self, html):
		super().__init__()
		self.elements = []
		self.feed(html)

	def handle_starttag(self, tag, attrs):
		self.elements.append((tag, dict(attrs)))


class ProductListTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.wh = self.consignment(rate=50, stock=3)
		self.s.find("Store Consignor", "artist@example.com")[0].portal_user = "artist@example.com"
		self.s.add("Store Consignor", name="other@example.com", portal_user="other@example.com", consignor_rate=70)
		self.f.session.user = "artist@example.com"
		self.f.user_roles = ["Consignor"]
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		first = self.s.find("Consignor Product", "SKU-1")[0]
		first.update(product_name="Zulu Bowl", product_image="/files/bowl.png")
		self.add("A-2", product_name="alpha Cup", product_sku="CUP_20", product_sell_price=0, consignor_rate=60,
		         approval_status="Rejected", qty_on_hand=0)
		self.add("B-3", product_name="Middle Vase", product_sku="VASE-3", product_sell_price=100, consignor_rate=40,
		         approval_status="", qty_on_hand=8)
		self.add("OTHER", email_id="other@example.com", product_name="Other alpha Cup", product_sku="CUP_20",
		         product_sell_price=10, approval_status="Approved", qty_on_hand=9)
		self.page = importlib.import_module("retail_consignor_management.www.consignor_products")
		self.listing = importlib.import_module("retail_consignor_management.product_listing")
		data = json.loads((ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_product/consignor_product.json").read_text())
		self.fields = {f["fieldname"]: D(f) for f in data["fields"]}
		for target, name, value in (
			(self.f, "get_meta", lambda dt: D(get_field=self.fields.get)),
			(self.page, "get_option_list", lambda: []),
		):
			patcher = mock.patch.object(target, name, value, create=True)
			patcher.start()
			self.addCleanup(patcher.stop)

	def add(self, name, **values):
		data = dict(product_name=name, product_sku=name, email_id="artist@example.com", product_sell_price=20,
		            consignor_rate=0, approval_status="Approved", qty_on_hand=1, has_variants=0)
		data.update(values)
		return self.s.add("Consignor Product", name=name, **data)

	def load(self, **params):
		self.f.form_dict = D(params)
		context = D()
		self.page.get_context(context)
		return context

	def names(self, **params):
		return [p.name for p in self.load(**params).products]

	def test_default_list_and_text_filters_are_case_insensitive_and_literal(self):
		self.assertEqual(self.names(), ["SKU-1", "A-2", "B-3"])
		self.assertEqual(self.names(product_name="ALPHA"), ["A-2"])
		self.assertEqual(self.names(sku="cup_"), ["A-2"])
		self.assertEqual(self.names(sku="%"), [])
		self.assertEqual(self.names(sku="' OR 1=1 --"), [])
		self.assertEqual(self.names(product_name="alpha", sku="VASE"), [])

	def test_price_range_is_inclusive_and_supports_zero(self):
		self.assertEqual(self.names(price_min="0", price_max="0"), ["A-2"])
		self.assertEqual(self.names(price_min="40", price_max="100"), ["SKU-1", "B-3"])
		self.assertEqual(self.names(price_min="41"), ["B-3"])
		self.assertEqual(self.names(price_max="40"), ["SKU-1", "A-2"])
		row = self.s.find("Consignor Product", "B-3")[0]
		row.update(product_sell_price=None, sale_price=12.5)
		self.assertEqual(self.names(price_min="12.50", price_max="12.50"), ["B-3"])

	def test_status_options_come_from_doctype_and_filter(self):
		context = self.load(holding_status="Pending Manager Approval")
		self.assertEqual([o.value for o in context.status_options],
		                 ["Pending Manager Approval", "Approved", "Rejected"])
		self.assertEqual([p.name for p in context.products], ["B-3"])
		self.assertEqual(self.names(holding_status="Approved"), ["SKU-1"])
		self.assertEqual(self.names(holding_status="Rejected"), ["A-2"])
		self.assertEqual(self.names(holding="in_stock"), ["SKU-1", "B-3"])
		self.assertEqual(self.names(holding="no_stock"), ["A-2"])

	def test_sorts_every_column_in_both_directions(self):
		expected = {
			"product_name": ["A-2", "B-3", "SKU-1"],
			"sku": ["A-2", "SKU-1", "B-3"],
			"price": ["A-2", "SKU-1", "B-3"],
			"rate": ["B-3", "SKU-1", "A-2"],
			"holding": ["A-2", "SKU-1", "B-3"],
			"status": ["SKU-1", "B-3", "A-2"],
		}
		for column, ascending in expected.items():
			with self.subTest(column=column):
				self.assertEqual(self.names(sort=column, direction="asc"), ascending)
				self.assertEqual(self.names(sort=column, direction="desc"), list(reversed(ascending)))
		self.assertEqual(self.names(sort="photo", direction="asc")[0], "SKU-1")
		self.assertEqual(self.names(sort="photo", direction="desc")[-1], "SKU-1")

	def test_unlisted_sort_fields_and_directions_are_not_used(self):
		original = self.f.get_all
		calls = []

		def record(doctype, **kwargs):
			calls.append((doctype, kwargs))
			return original(doctype, **kwargs)

		with mock.patch.object(self.f, "get_all", record):
			for bad in ("email_id", "name desc; drop table x", "__dict__", ["price"]):
				with self.subTest(bad=bad):
					context = self.load(sort=bad, direction="desc")
					self.assertEqual(context.sorted_by, "")
					self.assertEqual(context.sort_direction, "")
					self.assertEqual([p.name for p in context.products], ["SKU-1", "A-2", "B-3"])
			context = self.load(sort="product_name", direction="desc; drop table x")
			self.assertEqual(context.sort_direction, "asc")
			self.assertEqual([p.name for p in context.products], ["A-2", "B-3", "SKU-1"])
		for doctype, kwargs in calls:
			order = kwargs.get("order_by") or ""
			self.assertNotIn("drop", order.lower())
			if doctype == "Consignor Product" and "email_id" in (kwargs.get("filters") or {}):
				self.assertEqual(kwargs["filters"]["email_id"], "artist@example.com")

	def test_invalid_filters_show_an_error_without_other_products(self):
		for params in (
			{"price_min": "NaN"}, {"price_max": "Infinity"}, {"price_min": "abc"},
			{"price_min": "50", "price_max": "10"},
			{"holding_status": "unknown"}, {"holding": "unknown"},
		):
			with self.subTest(params=params):
				context = self.load(**params)
				self.assertTrue(context.filter_errors)
				self.assertEqual(context.products, [])
				self.assertEqual(context.total, 0)
		self.assertEqual(self.names(product_name=["unexpected"]), ["SKU-1", "A-2", "B-3"])

	def test_all_filters_remain_restricted_to_logged_in_consignor(self):
		context = self.load(product_name="cup", sku="cup", price_min="0", price_max="200",
		                    consignor="other@example.com", email_id="other@example.com", sort="price")
		self.assertEqual([p.name for p in context.products], ["A-2"])
		self.assertEqual(self.names(holding="in_stock", holding_status="Approved", consignor="other@example.com"),
		                 ["SKU-1"])
		self.f.session.user = "other@example.com"
		self.assertEqual(self.names(sku="cup", sort="product_name"), ["OTHER"])

	def test_variants_and_warehouse_stock_use_displayed_values(self):
		self.add("MAIN", product_name="Shirt", has_variants=1, product_sell_price=500, qty_on_hand=99)
		self.add("MAIN-S", variant_of="MAIN", product_name="Shirt - Small", product_sku="SMALL-S",
		         product_sell_price=15, qty_on_hand=1, item="ITEM-S", consignor_rate=55)
		self.add("MAIN-L", variant_of="MAIN", product_name="Shirt - Large", product_sku="LARGE-L",
		         product_sell_price=25, qty_on_hand=2, item="ITEM-L", consignor_rate=65)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 1
		self.s.move_stock("ITEM-S", self.wh, 30)
		self.assertEqual(self.names(product_name="large"), ["MAIN"])
		self.assertEqual(self.names(sku="small-s"), ["MAIN"])
		self.assertEqual(self.names(price_min="20", price_max="26", sort="price"), ["MAIN"])
		self.assertEqual(self.names(price_min="400"), [])
		context = self.load(sort="holding", direction="desc")
		self.assertEqual(context.products[0].name, "MAIN")
		self.assertEqual(context.products[0].qty_on_hand, 30)
		self.assertEqual(context.products[0].lowest, 15)
		self.assertIn("MAIN", self.names(holding="in_stock"))
		self.assertEqual(self.names(sort="rate", direction="desc")[1], "MAIN")

	def test_filtering_and_sorting_happen_before_pagination(self):
		for i in range(105):
			self.add("MANY-%03d" % i, product_name="Many %03d" % i, product_sell_price=200 + i)
		with mock.patch.object(self.page, "PAGE_LENGTH", 100):
			first = self.load(product_name="many", sort="price", direction="desc")
			second = self.load(product_name="many", sort="price", direction="desc", page="2")
			self.assertEqual(first.total, 105)
			self.assertEqual(len(first.products), 100)
			self.assertEqual(first.products[0].name, "MANY-104")
			self.assertEqual([p.name for p in second.products],
			                 ["MANY-004", "MANY-003", "MANY-002", "MANY-001", "MANY-000"])
			query = parse_qs(urlsplit(first.next_page_url).query)
			self.assertEqual(query, {"product_name": ["many"], "sort": ["price"], "direction": ["desc"], "page": ["2"]})
			self.assertEqual(parse_qs(urlsplit(second.previous_page_url).query)["page"], ["1"])
			toggle = parse_qs(urlsplit(second.sort_links["price"]).query)
			self.assertEqual(toggle, {"product_name": ["many"], "sort": ["price"], "direction": ["asc"]})

	def test_staff_links_preserve_selected_consignor_code(self):
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		context = self.load(consignor="other@example.com", sort="sku")
		self.assertEqual([p.name for p in context.products], ["OTHER"])
		for url in (context.clear_filters_url, context.sort_links["price"]):
			self.assertTrue(parse_qs(urlsplit(url).query)["consignor"][0].startswith("ref-"))
			self.assertNotIn("other@example.com", url)
			self.assertNotIn("other%40example.com", url)

	def test_template_keeps_filters_and_sorting_in_url(self):
		try:
			import jinja2  # noqa: F401
		except ImportError:
			self.skipTest("needs jinja2")
		context = self.load(product_name='"><script>alert(1)</script>', price_min="0",
		                    holding_status="Approved", sort="price", direction="asc")
		html = render("www/consignor_products.html", **context)
		self.assertNotIn("<script>alert(1)</script>", html)
		elements = Links(html).elements
		inputs = {attrs.get("name"): attrs for tag, attrs in elements if tag == "input"}
		self.assertEqual(inputs["product_name"]["value"], '"><script>alert(1)</script>')
		self.assertEqual(inputs["price_min"]["value"], "0")
		self.assertEqual(inputs["sort"]["value"], "price")
		self.assertEqual(inputs["direction"]["value"], "asc")
		self.assertNotIn("name", inputs)
		self.assertIn(("button", {"class": "cx-btn cx-btn-secondary", "type": "submit", "form": "clear-product-filters"}), elements)
		self.assertEqual(len([1 for tag, a in elements if tag == "a" and a.get("class") == "cx-sort"]), 7)
		self.assertEqual(len([1 for tag, a in elements if tag == "th" and a.get("aria-sort") == "ascending"]), 1)
		self.assertIn(("option", {"value": "Approved", "selected": None}), elements)
		self.assertEqual(context.clear_filters_url, "/consignor-products")




import csv
import io
import types
from urllib.parse import parse_qs, urlsplit

# Export tests reuse the same fixture.


class ProductExportTests(ProductListTests):
	def test_export_contains_all_filtered_products_in_sorted_order(self):
		for i in range(105):
			self.add(f"EXP-{i:03d}", product_name=f"Export cup {i:03d}", product_sell_price=i + 1,
			         product_image="/files/cup.png" if i == 0 else None)
		self.add("EXP-OTHER", email_id="other@example.com", product_name="Export cup other")
		self.f.local = types.SimpleNamespace(response=D())
		lists = importlib.import_module("retail_consignor_management.portal_lists")
		self.f.form_dict = D(product_name="export cup", price_min="2", sort="price", direction="desc",
		                     page="2", consignor="other@example.com")
		context = D()
		self.page.get_context(context)
		query = parse_qs(urlsplit(context.product_export_url).query)
		self.assertEqual(query["product_name"], ["export cup"])
		self.assertNotIn("page", query)
		lists.export_products()
		response = self.f.local.response
		self.assertTrue(response.filecontent.startswith(b"\xef\xbb\xbf"))
		self.assertEqual(response.content_type, "text/csv")
		self.assertRegex(response.filename, r"^consignor-products-\d{4}-\d{2}-\d{2}\.csv$")
		rows = list(csv.reader(io.StringIO(response.filecontent.decode("utf-8-sig"))))
		self.assertEqual(rows[0], ["Photo", "SKU", "Name", "Retail price", "Rate", "Holding", "Status"])
		self.assertEqual(len(rows), 105)
		self.assertEqual(rows[1][1], "EXP-104")
		self.assertEqual(rows[-1][1], "EXP-001")
		self.assertNotIn("EXP-OTHER", str(rows))
		html = render("www/consignor_products.html", **context)
		self.assertIn("Export CSV", html)

	def test_default_and_variant_products_export_with_legacy_search(self):
		self.add("MAIN", product_name="Shirt", has_variants=1)
		self.add("MAIN-S", variant_of="MAIN", product_name="Shirt S", product_sell_price=10, qty_on_hand=2)
		self.add("MAIN-L", variant_of="MAIN", product_name="Shirt L", product_sell_price=20, qty_on_hand=3)
		self.f.local = types.SimpleNamespace(response=D())
		lists = importlib.import_module("retail_consignor_management.portal_lists")

		def download(**params):
			self.f.form_dict = D(params)
			lists.export_products()
			return list(csv.reader(io.StringIO(self.f.local.response.filecontent.decode("utf-8-sig"))))

		self.assertEqual(len(download()), 5)
		self.patch = mock.patch.object(self.page, "find_products", return_value=["MAIN"])
		with self.patch:
			rows = download(search="Shirt")
		self.assertEqual(len(rows), 2)
		self.assertEqual(rows[0 + 1][1], "MAIN")
		self.assertEqual(rows[1][3], chr(36) + "10.00 – " + chr(36) + "20.00")
		self.assertEqual(rows[1][5], "5")


for _name in list(vars(ProductListTests)):
	if _name.startswith("test_") and _name not in vars(ProductExportTests):
		setattr(ProductExportTests, _name, None)


if __name__ == "__main__":
	unittest.main()
