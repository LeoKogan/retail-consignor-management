"""Offline tests for the consignor drop-off flow, portal header, menu and profile."""

import copy
import datetime
import importlib
import json
import types
import unittest
from pathlib import Path
from unittest import mock

from test_offline import D, Doc, OfflineTest, PermissionError_, ValidationError

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"


def render(template, **context):
	from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

	loader = ChoiceLoader([
		DictLoader({"templates/web.html": "{% block page_content %}{% endblock %}"}),
		FileSystemLoader(str(APP)),
	])
	env = Environment(loader=loader, autoescape=True)
	env.filters["json"] = json.dumps
	return env.get_template(template).render(**context)


class DropoffFlowTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.wh = self.consignment()
		self.s.find("Store Consignor", "artist@example.com")[0].portal_user = "artist@example.com"
		self.s.find("Store Consignor", "artist@example.com")[0].update(first_name="Carolina", brand_name="Alijuna")
		self.s.add("Store Consignor", name="other@example.com", portal_user="other@example.com")
		self.s.add("DocType", name="Consignor Dropoff")
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.cls = self.dropoffs.ConsignorDropoff
		self.drop.ensure_workflows()
		self.as_consignor()

		test = self
		original_insert = Doc.insert

		def insert(doc, ignore_permissions=False):
			if doc.doctype != "Consignor Dropoff":
				return original_insert(doc, ignore_permissions)
			cls = test.cls
			doc.is_new = lambda: not doc.get("_saved")
			doc.custom_target_warehouse = doc.custom_target_warehouse or test.wh
			cls.validate(doc)
			original_insert(doc, ignore_permissions)
			cls.before_save(doc)
			test.remember(doc)
			return doc

		def save(doc, ignore_permissions=False):
			if doc.doctype != "Consignor Dropoff":
				return doc
			cls = test.cls
			if doc.docstatus == 1:
				cls.validate(doc)
				cls.before_submit(doc)
				test.remember(doc)
				cls.on_submit(doc)
				test.drop.post_dropoff_stock(doc)
			elif doc.docstatus == 2:
				cls.before_cancel(doc)
				cls.on_cancel(doc)
			else:
				cls.validate(doc)
				cls.before_save(doc)
			test.remember(doc)
			return doc

		def submit(doc):
			if doc.doctype != "Consignor Dropoff":
				return original_submit(doc)
			doc.docstatus = 1
			try:
				return save(doc)
			except Exception:
				doc.docstatus = 0
				raise

		original_submit = Doc.submit
		for name, fn in (("insert", insert), ("save", save), ("submit", submit)):
			patcher = mock.patch.object(Doc, name, fn, create=True)
			patcher.start()
			self.addCleanup(patcher.stop)

		original_get_doc = self.f.get_doc

		def get_doc(doctype, *args, **kwargs):
			if isinstance(doctype, dict) and doctype.get("doctype") == "Consignor Dropoff":
				return test.cls(self.s, **doctype)
			return original_get_doc(doctype, *args, **kwargs)

		patcher = mock.patch.object(self.f, "get_doc", get_doc)
		patcher.start()
		self.addCleanup(patcher.stop)

	def remember(self, doc):
		doc._saved = True
		before = D({k: copy.deepcopy(v) for k, v in dict.items(doc) if k not in ("_before", "is_new")})
		before.is_new = lambda: False
		doc._before = before

	def as_consignor(self, user="artist@example.com"):
		self.f.session.user = user
		self.f.user_roles = ["Consignor"]

	def as_manager(self):
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]

	def create(self, **kwargs):
		kwargs.setdefault("delivery_date", "2027-02-05")
		name = self.portal.create_dropoff([{"product": "SKU-1", "quantity": 2}], **kwargs)["name"]
		return self.s.find("Consignor Dropoff", name)[0]

	def quantity(self):
		return self.s.find("Consignor Product", "SKU-1")[0].qty_on_hand

	def test_fields_have_the_required_date_and_exact_statuses(self):
		meta = json.loads((APP / "retail_consignor_management/doctype/consignor_dropoff/consignor_dropoff.json").read_text())
		fields = {f["fieldname"]: f for f in meta["fields"]}
		self.assertEqual(fields["status"]["options"].split("\n"),
		                 ["Created", "Sent", "Received", "Received Adjusted", "On Hold", "Rejected"])
		self.assertEqual(fields["status"]["default"], "Created")
		self.assertEqual(fields["delivery_date"]["fieldtype"], "Date")
		self.assertEqual(fields["delivery_date"]["reqd"], 1)
		self.assertFalse(fields["delivery_date"].get("default"))
		html = (APP / "www/consignor_dropoff.html").read_text()
		self.assertRegex(html, r'name="delivery_date" required')

	def test_portal_create_requires_a_valid_delivery_date(self):
		for value in (None, "", "   ", "not a date", "2027-02-30"):
			with self.subTest(value=value), self.assertRaises(ValidationError):
				self.create(delivery_date=value)
		self.assertEqual(self.s.find("Consignor Dropoff"), [])
		doc = self.create()
		self.assertEqual((doc.status, doc.workflow_state), ("Created", "Created"))
		self.assertEqual(doc.delivery_date, datetime.date(2027, 2, 5))
		self.assertEqual(self.quantity(), 0)

	def test_direct_document_also_requires_delivery_date(self):
		doc = self.cls(self.s, doctype="Consignor Dropoff", consignor="artist@example.com",
		               items_section=[D(product="SKU-1", quantity=1)])
		with self.assertRaisesRegex(ValidationError, "date"):
			doc.insert()

	def test_edit_send_and_lock(self):
		doc = self.create()
		self.portal.update_dropoff(doc.name, delivery_date="2027-02-06", notes="Side door", quantities=[3])
		self.assertEqual(str(doc.delivery_date), "2027-02-06")
		self.assertEqual(doc.items_section[0].quantity, 3)
		self.portal.send_dropoff(doc.name)
		self.assertEqual((doc.status, doc.workflow_state), ("Sent", "Sent"))
		with self.assertRaises(PermissionError_):
			self.portal.update_dropoff(doc.name, delivery_date="2027-02-07")
		with self.assertRaises(PermissionError_):
			self.portal.send_dropoff(doc.name)
		doc.notes = "Changed through the API"
		with self.assertRaises(PermissionError_):
			doc.save()
		with self.assertRaises(PermissionError_):
			self.cls.on_trash(doc)

	def test_consignor_cannot_choose_review_statuses(self):
		for status in ("Sent", "Received", "Received Adjusted", "On Hold", "Rejected"):
			with self.subTest(new=status):
				doc = self.cls(self.s, doctype="Consignor Dropoff", consignor="artist@example.com",
				               status=status, delivery_date="2027-02-05",
				               items_section=[D(product="SKU-1", quantity=1)])
				with self.assertRaises(PermissionError_):
					doc.insert()
		doc = self.create()
		self.portal.send_dropoff(doc.name)
		for status in ("Received", "Received Adjusted", "On Hold", "Rejected"):
			with self.subTest(review=status):
				with self.assertRaises(PermissionError_):
					self.portal.approve_dropoff(doc.name, status=status)
				doc.status = status
				doc.workflow_state = status
				with self.assertRaises(PermissionError_):
					doc.save()
				doc.status = doc.workflow_state = "Sent"
		self.assertEqual(self.quantity(), 0)

	def test_workflow_state_cannot_be_used_to_bypass_status_checks(self):
		doc = self.create()
		doc.workflow_state = "Received"
		with self.assertRaises(PermissionError_):
			doc.save()

	def test_consignor_cannot_send_another_consignors_dropoff(self):
		doc = self.create()
		self.as_consignor("other@example.com")
		with self.assertRaises(PermissionError_):
			self.portal.send_dropoff(doc.name)

	def test_staff_review_received_and_adjusted_adds_stock_once(self):
		for index, status in enumerate(("Received", "Received Adjusted"), 1):
			with self.subTest(status=status):
				self.as_consignor()
				doc = self.create()
				self.as_manager()
				with self.assertRaises(ValidationError):
					self.portal.approve_dropoff(doc.name, status=status)
				self.as_consignor()
				self.portal.send_dropoff(doc.name)
				self.as_manager()
				self.portal.approve_dropoff(doc.name, status="On Hold")
				self.assertEqual(doc.status, "On Hold")
				self.assertEqual(doc.docstatus, 0)
				self.portal.approve_dropoff(doc.name, status=status)
				self.assertEqual((doc.status, doc.workflow_state, doc.docstatus), (status, status, 1))
				self.assertEqual(self.quantity(), 2 * index)
				self.portal.approve_dropoff(doc.name, status=status)
				self.assertEqual(self.quantity(), 2 * index)

	def test_desk_workflow_actions_set_the_status(self):
		doc = self.create()
		self.portal.send_dropoff(doc.name)
		self.as_manager()
		# Desk applies the workflow state; also support a direct change of the status field.
		doc.workflow_state = "On Hold"
		doc.save()
		self.assertEqual(doc.status, "On Hold")
		doc.workflow_state = doc.status = "Received Adjusted"
		doc.submit()
		self.assertEqual(doc.status, "Received Adjusted")
		self.assertEqual(doc.received_by, "staff@example.com")

	def test_reject_and_cancel_do_not_keep_stock(self):
		doc = self.create()
		self.portal.send_dropoff(doc.name)
		self.as_manager()
		self.portal.approve_dropoff(doc.name, status="Rejected")
		self.assertEqual(doc.status, "Rejected")
		self.assertEqual(self.quantity(), 0)

		self.as_consignor()
		other = self.create()
		self.portal.send_dropoff(other.name)
		self.as_manager()
		self.portal.approve_dropoff(other.name)
		self.assertEqual(self.quantity(), 2)
		other.docstatus = 2
		other.save()
		self.assertEqual(other.status, "Rejected")
		self.assertEqual(self.quantity(), 0)

	def test_associate_can_hold_but_cannot_receive_stock(self):
		doc = self.create()
		self.portal.send_dropoff(doc.name)
		self.f.session.user = "associate@example.com"
		self.f.user_roles = ["Store Associate"]
		self.portal.approve_dropoff(doc.name, status="On Hold")
		self.assertEqual(doc.status, "On Hold")
		with self.assertRaises(PermissionError_):
			self.portal.approve_dropoff(doc.name, status="Received")

	def test_list_and_detail_show_status_and_delivery_date(self):
		doc = self.create()
		page = importlib.import_module("retail_consignor_management.www.consignor_dropoff")
		self.f.as_json = json.dumps
		for detail in (False, True):
			with self.subTest(detail=detail):
				self.f.form_dict = D(name=doc.name) if detail else D()
				context = D()
				with mock.patch.object(page, "add_outlets", lambda context: None):
					page.get_context(context)
				html = render("www/consignor_dropoff.html", frappe=self.f, **context)
				self.assertIn("2027-02-05", html)
				self.assertIn("Created", html)
				self.assertIn('data-dropoff-send=', html)

		self.portal.send_dropoff(doc.name)
		self.f.form_dict = D(name=doc.name)
		context = D()
		with mock.patch.object(page, "add_outlets", lambda context: None):
			page.get_context(context)
		html = render("www/consignor_dropoff.html", frappe=self.f, **context)
		self.assertIn(">Sent</span>", html)
		self.assertNotIn("data-dropoff-send=", html)
		self.assertNotIn('<form class="cx-dropoff-edit-form"', html)

	def test_patch_migrates_old_statuses_and_workflow(self):
		patch = importlib.import_module("retail_consignor_management.patches.dropoff_review_statuses")
		workflow = self.s.find("Workflow", "Consignor Dropoff Workflow")[0]
		workflow.states = [D(state="Received", doc_status="0", allow_edit="Consignor Manager")]
		cases = [
			(0, "Pending", None, "Created", "Created"),
			(0, None, None, "Created", "Created"),
			(0, "Received", "Received", "Sent", "Sent"),
			(0, "Processing", "Processing", "On Hold", "On Hold"),
			(1, "Approved", "Approved", "Received", "Received"),
			(1, "Accepted", None, "Received", "Received"),
			(1, "Completed", None, "Received", "Received"),
			(1, "Rejected", "Rejected", "Rejected", "Rejected"),
			(2, "Cancelled", "Cancelled", "Rejected", "Cancelled"),
		]
		docs = []
		for status_index, (docstatus, old, old_wf, new, new_wf) in enumerate(cases):
			docs.append(self.s.add("Consignor Dropoff", docstatus=docstatus, status=old, workflow_state=old_wf,
			                       dropoff_date="2027-01-20 10:00:00"))
		self.f.clear_cache = lambda **kwargs: None
		patch.execute()
		for doc, case in zip(docs, cases):
			self.assertEqual((doc.status, doc.workflow_state), case[3:], case)
			self.assertEqual(str(doc.delivery_date), "2027-01-20")
		self.assertEqual(workflow.states[0]["state"], "Created")
		patch.execute()
		for doc, case in zip(docs, cases):
			self.assertEqual((doc.status, doc.workflow_state), case[3:], case)
		self.assertIn("retail_consignor_management.patches.dropoff_review_statuses", (APP / "patches.txt").read_text())
		self.assertEqual(self.quantity(), 0)


class PortalLayoutTests(OfflineTest):
	def setUp(self):
		super().setUp()
		from branding_helpers import ensure_seeded

		ensure_seeded(self)
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.s.add("Store Consignor", name="C1", portal_user="c@example.com", first_name="Carolina", brand_name="Alijuna")
		self.f.session.user = "c@example.com"
		self.f.user_roles = ["Consignor"]

	def website(self, path, **values):
		self.f.request = types.SimpleNamespace(path=path)
		context = D(values)
		self.portal.update_website_context(context)
		return context

	def test_header_is_on_every_consignor_portal_route(self):
		import ast

		tree = ast.parse((APP / "hooks.py").read_text())
		routes = ["/consignor", "/consignor/home"]
		for node in tree.body:
			if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "website_route_rules" for t in node.targets):
				routes += [rule["from_route"] for rule in ast.literal_eval(node.value)]
		for route in routes:
			with self.subTest(route=route):
				context = self.website(route, banner_html="<p>Existing banner</p>")
				self.assertEqual(str(context.banner_html).count("CRAFTED CONSIGNOR PORTAL"), 1)
				self.assertIn("Existing banner", str(context.banner_html))
				self.assertIn("cx-consignor-user", context.body_class)
				self.assertEqual(context.no_cache, 1)

	def test_apply_to_consign_is_linked_from_login_and_the_website(self):
		login = self.website("/login")
		self.assertTrue(any((item.get("url") if isinstance(item, dict) else getattr(item, "url", None)) == "/consignor-applicant" for item in login.top_bar_items))
		self.assertTrue(any((item.get("url") if isinstance(item, dict) else getattr(item, "url", None)) == "/consignor-applicant" for item in login.footer_items))
		js = (ROOT / "retail_consignor_management/public/js/consignor_portal.js").read_text(encoding="utf-8")
		self.assertIn("Apply to consign", js)
		self.assertIn("/consignor-applicant", js)
		self.assertIn('path === "/"', js)
		root = self.website("/")
		self.assertTrue(any((item.get("url") if isinstance(item, dict) else getattr(item, "url", None)) == "/consignor-applicant" for item in root.top_bar_items))

	def test_header_leaves_staff_guests_and_other_pages_alone(self):
		self.assertFalse(self.website("/register").get("banner_html"))
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		self.assertFalse(self.website("/consignor/home").get("banner_html"))
		self.f.session.user = "Guest"
		self.f.user_roles = ["Guest"]
		self.assertFalse(self.website("/consignor-contract-sign").get("banner_html"))

	def test_consignor_menu_is_flat_and_includes_details(self):
		menu = importlib.import_module("retail_consignor_management.menu")
		items = menu.get_menu_items()
		self.assertEqual({i["section"] for i in items}, {""})
		self.assertEqual([i["title"] for i in items].count("Details"), 1)
		self.assertIn("/consignor-details", [i["route"] for i in items])
		self.f.session.user = "staff@example.com"
		self.f.user_roles = ["Consignor Manager"]
		self.assertEqual({i["section"] for i in menu.get_menu_items()}, {"Consignment"})

	def test_home_greeting_uses_first_name_then_brand(self):
		page = importlib.import_module("retail_consignor_management.www.consignor.home")

		class GreetingLoaded(Exception):
			pass

		class Context(D):
			def __setattr__(self, key, value):
				super().__setattr__(key, value)
				if key == "consignor_greeting":
					raise GreetingLoaded()

		def greeting():
			context = Context()
			with self.assertRaises(GreetingLoaded):
				page.get_context(context)
			return context.consignor_greeting

		self.assertEqual(greeting(), "Carolina")
		for empty in ("", "   ", None):
			self.s.find("Store Consignor", "C1")[0].first_name = empty
			self.assertEqual(greeting(), "Alijuna")
		html = (APP / "www/consignor/home.html").read_text()
		self.assertIn("Welcome, <strong>{{ (consignor_greeting or consignor_label) | e }}</strong>", html)

	def test_details_page_keeps_fields_and_full_description(self):
		description = "A long description of the brand. " * 20
		doc = D(first_name="Carolina", last_name="Montero", email_id="c@example.com", phone_number="555",
		        brand_name="Alijuna", prefix="AL", address="1 Main Street", city="Calgary", province="AB",
		        locations=[], contract="/private/files/c.pdf", payment_method="E-transfer",
		        website="https://example.com", instagram="@alijuna", brand_description=description,
		        account_balance=0)
		html = render("www/consignor_details.html", consignor_name="C1", doc=doc, rate=50,
		              link_code="AL", consignor_status_display=D(name="Doing Business"),
		              website_url="https://example.com", stock_qty=1, stock_value=2, frappe=self.f)
		for value in ("Personal information", "Brand", "Address", "Contract and rate", "Payment", "Online",
		              "Download contract", "cx-details-grid", "Show more", description.strip()):
			self.assertIn(value, html)
