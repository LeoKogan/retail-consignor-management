"""Moving consignor applicants through their steps on /consignor-applicants, on a real site.

bench --site <site> run-tests --module retail_consignor_management.tests.test_applicants_site

Emails are caught before they reach the queue, and everything is rolled back.
"""

import io
from unittest import mock

import frappe
from frappe.permissions import setup_custom_perms
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response_content
from pypdf import PdfWriter

from retail_consignor_management import applicants, portal_lists
from retail_consignor_management.menu import get_menu_items
from retail_consignor_management.patches import grant_store_manager_applicant_access
from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant import consignor_applicant
from retail_consignor_management.www import consignor_applicants as page

EMAIL = "applicant-flow@example.com"
USERS = {
	"applicants-manager@example.com": "Consignor Manager",
	"applicants-store@example.com": "Store Manager",
	"applicants-associate@example.com": "Store Associate",
	"applicants-consignor@example.com": "Consignor",
}
MANAGER, STORE, ASSOCIATE, CONSIGNOR = USERS


class TestApplicants(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, role in USERS.items():
			frappe.get_doc(
				doctype="User", email=email, first_name=role, send_welcome_email=0, roles=[{"role": role}]
			).insert(ignore_permissions=True)
		company = frappe.db.get_value("Company", {}, "name")
		group = frappe.get_doc(
			doctype="Warehouse", warehouse_name="Applicant Test Stores", company=company, is_group=1
		).insert().name
		cls.store = frappe.get_doc(
			doctype="Warehouse", warehouse_name="Applicant Test Store", company=company, parent_warehouse=group
		).insert().name
		frappe.db.set_single_value(
			"Consignor Settings", {"company": company, "outlet_warehouse_group": group, "terms_email_enabled": 0}
		)

	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.savepoint("applicant_test")
		self.addCleanup(frappe.db.rollback, save_point="applicant_test")
		self.sent = []
		for target, name, value in (
			(consignor_applicant, "has_outgoing_email", lambda: True),
			(applicants, "has_outgoing_email", lambda: True),
			(consignor_applicant, "make_contract_pdf", lambda doc: b"%PDF-1.4 contract"),
			(frappe, "sendmail", lambda *a, **k: self.sent.append(k) or True),
		):
			patcher = mock.patch.object(target, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.doc = frappe.get_doc(
			doctype="Consignor Applicant", first_name="Ana", last_name="Potter", phone_number="403-555-1234",
			email_id=EMAIL, brand_name="Flow Test Pottery", brand_description="Mugs", address="1 Main St",
			city="Calgary", province="Alberta", postal_code="T2P 1J9", company_name="Flow Test", gst="no",
			payment_method="Cash", location_choices="A closed store",
		).insert()
		self.sent.clear()
		frappe.set_user(MANAGER)

	def status(self):
		return frappe.db.get_value("Consignor Applicant", EMAIL, "application_status")

	def move(self, to, seen=None):
		return applicants.move(EMAIL, to, seen or self.status())

	def save_details(self, **values):
		args = {"locations": frappe.as_json([self.store]), "consignor_rate": "60", "consignor_prefix": "FLOWT"}
		return applicants.save_terms(EMAIL, self.status(), **{**args, **values})

	def render(self, **args):
		context = frappe._dict()
		with mock.patch.object(frappe.local, "form_dict", frappe._dict(args)):
			page.get_context(context)
		return context

	def read_page(self, **args):
		"""The whole page, as the website sends it."""
		self.request(path="/consignor-applicants", query_string=args)
		frappe.local.form_dict = frappe._dict(args)
		return get_response_content("consignor-applicants")

	def request(self, **args):
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		set_request(**args)

	def test_who_can_open_and_change(self):
		for user, allowed in ((MANAGER, True), (STORE, True), (ASSOCIATE, False), (CONSIGNOR, False)):
			frappe.set_user(user)
			routes = {item["route"] for item in get_menu_items()}
			self.assertEqual("/consignor-applicants" in routes, allowed, user)
			if not allowed:
				self.assertRaises(frappe.PermissionError, self.render)
				self.assertRaises(frappe.PermissionError, self.render, applicant=EMAIL)
				self.assertRaises(frappe.PermissionError, applicants.move, EMAIL, "Accepted", "Received")
				self.assertRaises(frappe.PermissionError, applicants.add_note, EMAIL, "Hi")
				self.assertRaises(frappe.PermissionError, portal_lists.export_applicants)
		frappe.set_user("Guest")
		self.assertRaises(frappe.Redirect, self.render)

	def test_whole_way_to_a_consignor(self):
		self.whole_way()

	def test_store_manager_does_the_whole_way(self):
		frappe.set_user(STORE)
		self.whole_way()

	def test_store_manager_keeps_bank_numbers(self):
		"""They don't see the numbers in Desk, but the contract and the new consignor have them."""
		frappe.set_user("Administrator")
		numbers = {"bank_institution_number": "001", "bank_transit_number": "12345", "bank_account_number": "7654321"}
		self.doc.update({"payment_method": "EFT", **numbers}).save()
		frappe.set_user(STORE)
		self.save_details()
		self.move("Accepted")
		self.request(method="GET", path="/")
		contract = consignor_applicant.print_contract(frappe.get_doc("Consignor Applicant", EMAIL))
		self.assertIn("7654321", contract)
		self.upload("contract.pdf")
		saved = frappe.db.get_value("Store Consignor", {"email_id": EMAIL}, list(numbers), as_dict=True)
		self.assertEqual(saved, numbers)

	def test_site_with_its_own_permissions(self):
		frappe.set_user("Administrator")
		setup_custom_perms("Consignor Applicant")
		frappe.db.delete("Custom DocPerm", {"parent": "Consignor Applicant", "role": "Store Manager"})
		frappe.clear_cache(doctype="Consignor Applicant")
		self.addCleanup(frappe.clear_cache, doctype="Consignor Applicant")
		self.assertFalse(frappe.has_permission("Consignor Applicant", "read", user=STORE))
		grant_store_manager_applicant_access.execute()
		for ptype in ("read", "write", "export"):
			self.assertTrue(frappe.has_permission("Consignor Applicant", ptype, user=STORE), ptype)
		self.assertFalse(frappe.has_permission("Consignor Applicant", "delete", user=STORE))

	def whole_way(self):
		self.assertEqual(self.move("Terms Shared")["status"], "Terms Shared")
		self.move("Accepted")
		self.assertEqual(self.sent, [])
		# The contract needs the locations and the share.
		self.assertRaises(frappe.ValidationError, self.move, "Contract Sent")
		self.save_details()
		self.move("Contract Sent")
		self.assertEqual([mail["recipients"] for mail in self.sent], [[EMAIL]])
		# Nothing that is in the contract changes while the applicant can sign it.
		self.assertRaises(frappe.ValidationError, self.save_details)
		result = self.upload("contract.pdf")
		self.assertEqual(result["status"], "Consignor Created")
		consignor = frappe.get_doc("Store Consignor", {"email_id": EMAIL})
		self.assertEqual((consignor.consignor_rate, consignor.prefix), (60, "FLOWT"))
		self.assertEqual([row.location for row in consignor.locations], [self.store])
		self.assertEqual(self.render(applicant=EMAIL).actions, [])
		self.assertIn("Open the consignor", self.read_page(applicant=EMAIL))

	def upload(self, name, content=None):
		if content is None:
			writer, pdf = PdfWriter(), io.BytesIO()
			writer.add_blank_page(200, 200)
			writer.write(pdf)
			content = pdf.getvalue()
		self.request(method="POST", path="/", data={"file": (io.BytesIO(content), name)})
		return applicants.upload_contract(EMAIL, self.status())

	def test_upload_checks_the_file(self):
		self.save_details()
		self.move("Accepted")
		self.assertRaises(frappe.ValidationError, self.upload, "contract.html")
		self.assertRaises(frappe.ValidationError, self.upload, "contract.pdf", b"")
		self.assertRaises(frappe.ValidationError, self.upload, "contract.pdf", b"%PDF-1.4 cut off")
		self.assertEqual(self.status(), "Accepted")

	def test_old_page_and_wrong_steps_change_nothing(self):
		self.move("Accepted")
		self.assertRaises(frappe.ValidationError, self.move, "Rejected", "Received")
		self.assertRaises(frappe.ValidationError, self.move, "Consignor Created")
		self.assertEqual(self.status(), "Accepted")

	def test_buttons_say_what_is_emailed(self):
		def find(to):
			return next(a for a in applicants.get_actions(self.doc) if a.to == to)

		self.assertFalse(find("Terms Shared").emails)
		self.assertIn("No email", find("Terms Shared").effect)
		frappe.db.set_single_value("Consignor Settings", "terms_email_enabled", 1)
		self.assertTrue(find("Terms Shared").confirm)
		self.assertIn(EMAIL, find("Terms Shared").effect)
		self.assertTrue(find("Contract Sent").blocked)
		self.assertTrue(find("Rejected").confirm)
		self.assertTrue(applicants.get_actions(self.doc)[0].main)

	def test_list_and_notes(self):
		applicants.add_note(EMAIL, "Call <b>Monday</b>")
		self.assertEqual(self.render(applicant=EMAIL).notes[0].text, "Call <b>Monday</b>")
		self.assertIn("Call &lt;b&gt;Monday&lt;/b&gt;", self.read_page(applicant=EMAIL))
		self.assertEqual([row.name for row in self.render(search="flow test").rows], [EMAIL])
		self.assertIn("Flow Test Pottery", self.read_page(search="flow test"))
		self.move("Rejected")
		self.assertEqual(self.render(search="flow test").rows, [])
		self.assertEqual(len(self.render(search="flow test", status="").rows), 1)
		self.assertEqual(len(self.render(search="flow test", status="Rejected").rows), 1)
