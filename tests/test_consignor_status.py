"""Offline tests for Consignor Status, its migration and the details page."""

import importlib
import unittest
from pathlib import Path
from unittest import mock

from test_offline import D, OfflineTest, ValidationError

ROOT = Path(__file__).resolve().parents[1]


class ConsignorStatusTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.st = importlib.import_module("retail_consignor_management.statuses")
		self.controller = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.store_consignor.store_consignor"
		)
		# Give newly inserted status records the name Frappe would give them.
		create = self.st.create_status

		def named_create(name, historical=False):
			original = self.f.get_doc

			def get_doc(value, *args, **kwargs):
				if isinstance(value, dict) and value.get("doctype") == "Consignor Status":
					value = dict(value, name=value["status_name"])
				return original(value, *args, **kwargs)

			with mock.patch.object(self.f, "get_doc", get_doc):
				create(name, historical=historical)

		patch = mock.patch.object(self.st, "create_status", named_create)
		patch.start()
		self.addCleanup(patch.stop)

	def document(self, new=None, old=None, before=None):
		d = D(consignor_status=new, contract_status=old, flags=D())
		d.is_new = lambda: before is None
		d.get_doc_before_save = lambda: D(consignor_status=before[0], contract_status=before[1]) if before else None
		return d

	def assert_status(self, d, expected):
		self.st.sync_status(d)
		self.st.sync_status(d)  # Frappe calls synchronization twice during a save.
		self.assertEqual(d.consignor_status or None, expected)
		self.assertEqual(d.contract_status or None, expected)

	def test_patch_preserves_all_values_and_custom_descriptions(self):
		original = list(self.st.DEFAULT_STATUSES)
		for i, status in enumerate(original + ["Previous custom status"]):
			self.s.add("Store Consignor", name=f"C{i}", contract_status=status, consignor_status="New")
		self.s.add("Store Consignor", name="empty", contract_status=None, consignor_status=None)
		patch = importlib.import_module("retail_consignor_management.patches.consignor_statuses")
		patch.execute()
		for i, status in enumerate(original + ["Previous custom status"]):
			row = self.s.find("Store Consignor", f"C{i}")[0]
			self.assertEqual((row.consignor_status, row.contract_status), (status, status))
		self.assertIsNone(self.s.find("Store Consignor", "empty")[0].consignor_status)
		records = self.s.find("Consignor Status")
		self.assertEqual(len(records), 7)
		self.assertEqual(len({r.colour for r in records}), 7)
		self.assertEqual(self.s.find("Consignor Status", "Terminated")[0].colour, "#dc2626")

		self.s.find("Consignor Status", "Terminated")[0].description = "Edited by manager"
		self.s.find("Store Consignor", "C0")[0].update(consignor_status="On Hold", contract_status="On Hold")
		self.s.add("Store Consignor", name="imported", contract_status="Terminated")
		self.st.migrate_statuses()
		self.assertEqual(self.s.find("Consignor Status", "Terminated")[0].description, "Edited by manager")
		self.assertEqual(self.s.find("Store Consignor", "C0")[0].consignor_status, "On Hold")
		self.assertEqual(self.s.find("Store Consignor", "imported")[0].consignor_status, "Terminated")
		self.assertEqual(len(self.s.find("Consignor Status")), 7)

	def test_new_consignors_accept_either_field(self):
		self.assert_status(self.document(new="New"), "New")
		self.assert_status(self.document(), "New")
		self.assert_status(self.document(new="New", old="Terminated"), "Terminated")
		self.assert_status(self.document(new="Doing Business"), "Doing Business")
		self.assert_status(self.document(old="On Hold"), "On Hold")
		with self.assertRaises(ValidationError):
			self.st.sync_status(self.document(new="Doing Business", old="Terminated"))

	def test_existing_consignors_synchronize_both_directions(self):
		before = ("Doing Business", "Doing Business")
		self.assert_status(self.document("Terminated", "Doing Business", before), "Terminated")
		self.assert_status(self.document("Doing Business", "On Hold", before), "On Hold")
		self.assert_status(self.document(None, "Terminated", (None, "Terminated")), "Terminated")
		self.assert_status(self.document("Doing Business", "Doing Business", before), "Doing Business")
		with self.assertRaises(ValidationError):
			self.st.sync_status(self.document("Terminated", "On Hold", before))
		d = self.document(None, "Doing Business", before)
		self.st.sync_status(d)
		self.assertFalse(d.consignor_status)

	def test_only_automatic_status_fill_is_allowed_for_consignors(self):
		fields = [D(fieldname=f, fieldtype="Data", label=f) for f in ("consignor_status", "contract_status")]
		self.f.user_roles = ["Consignor"]

		def check(d, before):
			d.meta = D(fields=fields)
			d.has_value_changed = lambda f: d.get(f) != before.get(f)
			self.st.sync_status(d)
			self.controller.check_manager_fields(d)

		d = self.document(None, "Doing Business", (None, "Doing Business"))
		check(d, D(consignor_status=None, contract_status="Doing Business"))
		before = D(consignor_status="Doing Business", contract_status="Doing Business")
		for values in (("Terminated", "Doing Business"), ("Doing Business", "Terminated")):
			with self.assertRaisesRegex(Exception, "Only managers can change"):
				d = self.document(*values, ("Doing Business", "Doing Business"))
				check(d, before)

	def page(self, staff=True, selected=None, show=None):
		portal = importlib.import_module("retail_consignor_management.portal")
		page = importlib.import_module("retail_consignor_management.www.consignor_details")
		self.f.form_dict = D()
		if show is not None:
			self.f.form_dict["show_terminated"] = show

		def apply(context, consignor):
			context.consignor_name = consignor
			context.is_staff = staff

		# End context loading after the status and selector have been prepared.
		class Stop(Exception):
			pass

		context = D()
		original = self.f.get_doc

		def get_doc(*args, **kwargs):
			doc = original(*args, **kwargs)
			return doc

		def stop_emails(*args, **kwargs):
			raise Stop()

		with mock.patch.object(page, "require_consignor_user", lambda: selected), \
			mock.patch.object(page, "apply_portal_context", apply), \
			mock.patch.object(page, "is_staff", lambda: staff), \
			mock.patch.object(page, "is_manager", lambda: True), \
			mock.patch.object(page, "get_email_thread", stop_emails), \
			mock.patch.object(portal, "is_staff", lambda: staff):
			try:
				page.get_context(context)
			except Stop:
				pass
		return context

	def render(self, context):
		from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
		if context.get("doc"):
			context["doc"]["locations"] = context["doc"].get("locations") or []
			context["doc"]["account_balance"] = context["doc"].get("account_balance") or 0

		loader = ChoiceLoader([
			DictLoader({"templates/web.html": "{% block page_content %}{% endblock %}"}),
			FileSystemLoader(str(ROOT / "retail_consignor_management")),
		])
		return Environment(loader=loader, autoescape=True).get_template("www/consignor_details.html").render(dict(context, stock_value=0))

	def test_selector_and_status_banner(self):
		self.st.seed_statuses()
		self.s.add("Store Consignor", name="active", brand_name="Active Brand", prefix="A1", consignor_status="Doing Business", contract_status="Doing Business")
		self.s.add("Store Consignor", name="ended", brand_name="Ended Brand", prefix="E1", consignor_status="Terminated", contract_status="Terminated")
		self.s.add("Store Consignor", name="ended2", brand_name="Other Ended Brand", prefix="E2", contract_status="Terminated")

		c = self.page()
		self.assertEqual([r.name for r in c.consignor_list], ["active"])
		html = self.render(c)
		self.assertIn("Show terminated", html)
		self.assertNotIn("Ended Brand", html)

		c = self.page(show="1")
		self.assertEqual([r.name for r in c.consignor_list], ["active", "ended", "ended2"])
		self.assertIn('value="1" checked', self.render(c))

		c = self.page(selected="ended")
		self.assertEqual([r.name for r in c.consignor_list], ["active", "ended"])
		self.assertEqual(c.consignor_status_display.colour, "#dc2626")
		# Complete the remaining context needed to render this consignor.
		c.update(can_see_emails=False, rate=50, link_code="E1")
		html = self.render(c)
		self.assertIn("--cx-status-color: #dc2626", html)
		self.assertLess(html.index("cx-status-label"), html.index("<h4>Brand</h4>"))
		self.assertIn("The consignor no longer works with the store.", html)

		c = self.page(staff=False, selected="ended2")
		self.assertEqual(c.consignor_status_display.name, "Terminated")
		self.assertNotIn('id="show-terminated"', self.render(dict(c, can_see_emails=False, rate=50, link_code="E2"))
		)

		self.s.find("Consignor Status", "Terminated")[0].update(colour="invalid", description="<b>unsafe</b>")
		c = self.page(selected="ended")
		self.assertEqual(c.consignor_status_display.colour, "")
		c.update(can_see_emails=False, rate=50, link_code="E1")
		html = self.render(c)
		self.assertNotIn("--cx-status-color:", html)
		self.assertNotIn("<b>unsafe</b>", html)

	def test_status_validation(self):
		module = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_status.consignor_status"
		)
		self.st.seed_statuses()
		with self.assertRaises(ValidationError):
			module.ConsignorStatus.validate(D(name="Custom", colour="#DC2626"))
		with self.assertRaises(ValidationError):
			module.ConsignorStatus.validate(D(name="Custom", colour="red"))
		d = D(name="Custom", colour="#ABC123")
		module.ConsignorStatus.validate(d)
		self.assertEqual(d.colour, "#abc123")
		with self.assertRaises(ValidationError):
			module.ConsignorStatus.on_trash(D(name="Terminated"))


if __name__ == "__main__":
	unittest.main()
