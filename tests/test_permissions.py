"""Offline permission tests. Run with the rest of the suite:

python3 -m unittest discover -s tests -v
"""

import importlib
import json
import unittest
from pathlib import Path
from unittest import mock

from test_offline import ROOT, D, Doc, OfflineTest, PermissionError_


OWNED = (
	("Store Consignor", "pqc_store_consignor", {"name": "a@example.com", "portal_user": "a@example.com"}),
	("Consignor Product", "pqc_product", {"name": "SKU-A", "email_id": "a@example.com"}),
	("Consignor Dropoff", "pqc_dropoff", {"name": "DROP-A", "consignor": "a@example.com"}),
	("Consignor Sales Report", "pqc_sales_report", {"name": "CSR-A", "email_id": "a@example.com"}),
	("Consignor Return", "pqc_return", {"name": "RET-A", "consignor": "a@example.com"}),
	("Consignor Ledger Entry", "pqc_ledger", {"name": "LED-A", "consignor": "a@example.com"}),
	("Consignor Fee", "pqc_fee", {"name": "FEE-A", "consignor": "a@example.com"}),
	("Consignor Adjustment", "pqc_adjustment", {"name": "ADJ-A", "consignor": "a@example.com"}),
	("Consignor Product Sale", "pqc_product_sale", {"name": "SALE-A", "consignor_external_id": "a@example.com"}),
	("Consignor Payout", "pqc_payout", {"name": "PAY-A", "consignor": "a@example.com"}),
)

OTHER = {
	"Store Consignor": {"name": "b@example.com", "portal_user": "b@example.com"},
	"Consignor Product": {"name": "SKU-B", "email_id": "b@example.com"},
	"Consignor Dropoff": {"name": "DROP-B", "consignor": "b@example.com"},
	"Consignor Sales Report": {"name": "CSR-B", "email_id": "b@example.com"},
	"Consignor Return": {"name": "RET-B", "consignor": "b@example.com"},
	"Consignor Ledger Entry": {"name": "LED-B", "consignor": "b@example.com"},
	"Consignor Fee": {"name": "FEE-B", "consignor": "b@example.com"},
	"Consignor Adjustment": {"name": "ADJ-B", "consignor": "b@example.com"},
	"Consignor Product Sale": {"name": "SALE-B", "consignor_external_id": "b@example.com"},
	"Consignor Payout": {"name": "PAY-B", "consignor": "b@example.com"},
}

STAFF_ROLES = (
	"System Manager",
	"Consignor Manager",
	"Store Manager",
	"Sales Store Manager",
	"Sales Associate",
	"Store Associate",
)


class PermissionTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.perms = importlib.import_module("retail_consignor_management.permissions")
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.hooks = self._hooks()
		for name in ("a@example.com", "b@example.com"):
			self.s.add("User", name=name, user_type="Website User", enabled=1)
			self.s.add("Store Consignor", name=name, portal_user=name, owner=name,
			           bank_account_number="1234567", bank_transit_number="00001", bank_institution_number="001")
		self.s.add("User", name="legacy@example.com", user_type="Website User", enabled=1)
		self.s.add("Store Consignor", name="legacy@example.com", portal_user="legacy@example.com",
		           owner="legacy@example.com")
		self.s.add("Consignor Product", name="SKU-L", email_id="legacy@example.com")
		self.s.add("Consignor Payout", name="PAY-L", consignor="legacy@example.com")
		self.s.add("User", name="nobody@example.com", user_type="Website User", enabled=1)
		self.s.add("User", name="staff@example.com", user_type="System User", enabled=1)
		for doctype, _pqc, own in OWNED:
			if doctype == "Store Consignor":
				continue
			self.s.add(doctype, **own)
			self.s.add(doctype, **OTHER[doctype])
		self.s.add("Consignor Applicant", name="applicant@example.com", email_id="applicant@example.com",
		           bank_account_number="999")
		self.s.add("Consignor Batch Payout", name="BATCH-1")

	def _hooks(self):
		import ast
		tree = ast.parse((ROOT / "retail_consignor_management" / "hooks.py").read_text())
		hooks = {}
		for node in tree.body:
			if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
				try:
					hooks[node.targets[0].id] = ast.literal_eval(node.value)
				except (ValueError, TypeError):
					pass
		return hooks

	def as_user(self, user, roles):
		self.f.session.user = user
		self.f.user_roles = list(roles)

	def doc(self, doctype, name):
		row = self.s.find(doctype, name)[0]
		row.doctype = doctype
		return row

	def pqc(self, doctype, user):
		fn = getattr(self.perms, {
			"Store Consignor": "pqc_store_consignor",
			"Consignor Product": "pqc_product",
			"Consignor Dropoff": "pqc_dropoff",
			"Consignor Sales Report": "pqc_sales_report",
			"Consignor Return": "pqc_return",
			"Consignor Ledger Entry": "pqc_ledger",
			"Consignor Fee": "pqc_fee",
			"Consignor Adjustment": "pqc_adjustment",
			"Consignor Product Sale": "pqc_product_sale",
			"Consignor Payout": "pqc_payout",
			"Consignor Applicant": "pqc_applicant",
			"Consignor Batch Payout": "pqc_batch_payout",
		}[doctype])
		return fn(user)

	def test_hooks_cover_every_consignor_owned_doctype(self):
		for doctype, _pqc, _own in OWNED:
			self.assertIn(doctype, self.hooks["permission_query_conditions"])
			self.assertIn(doctype, self.hooks["has_permission"])
		for doctype in ("Consignor Applicant", "Consignor Batch Payout"):
			self.assertIn(doctype, self.hooks["permission_query_conditions"])
			self.assertIn(doctype, self.hooks["has_permission"])

	def test_doctype_permissions_never_grant_all_guest_or_desk_user(self):
		folder = ROOT / "retail_consignor_management" / "retail_consignor_management" / "doctype"
		for path in folder.glob("*/*.json"):
			data = json.loads(path.read_text())
			if data.get("doctype") != "DocType":
				continue
			roles = {p.get("role") for p in data.get("permissions", [])}
			self.assertFalse(roles & {"All", "Guest", "Desk User"}, path.name)

	def test_bank_fields_are_permlevel_1_and_hidden_from_floor_staff(self):
		folder = ROOT / "retail_consignor_management" / "retail_consignor_management" / "doctype"
		expected = {
			"store_consignor": ("bank_account_number", "bank_institution_number", "bank_transit_number"),
			"consignor_applicant": ("bank_account_number", "bank_institution_number", "bank_transit_number"),
			"consignor_payout": ("bank_account", "bank_institution", "bank_transit"),
		}
		for name, fields in expected.items():
			data = json.loads((folder / name / f"{name}.json").read_text())
			by_name = {f["fieldname"]: f for f in data["fields"]}
			for field in fields:
				self.assertEqual(by_name[field].get("permlevel"), 1, f"{name}.{field}")
			level1 = {p["role"] for p in data["permissions"] if p.get("permlevel") == 1 and p.get("read")}
			self.assertTrue({"System Manager", "Consignor Manager"} <= level1, name)
			self.assertFalse(level1 & {"Store Manager", "Store Associate", "Sales Associate", "All", "Guest"}, name)
			if name != "consignor_applicant":
				self.assertTrue({"Consignor", "Consignor User"} <= level1, name)

	def owned_pair(self, doctype, consignor):
		if doctype == "Store Consignor":
			own = consignor
			other = "b@example.com" if consignor != "b@example.com" else "a@example.com"
			return self.doc(doctype, own), self.doc(doctype, other)
		field = {
			"Consignor Product": "email_id",
			"Consignor Sales Report": "email_id",
			"Consignor Product Sale": "consignor_external_id",
		}.get(doctype, "consignor")
		rows = [r for r in self.s.find(doctype) if r.get(field) == consignor or r.get("email_id") == consignor]
		others = [r for r in self.s.find(doctype) if r not in rows]
		own = rows[0] if rows else None
		if own:
			own.doctype = doctype
		other = others[0]
		other.doctype = doctype
		return own, other

	def assert_list_and_read(self, user, roles, linked, sees_all, staff_only_ok):
		self.as_user(user, roles)
		for doctype, _pqc, _own in OWNED:
			condition = self.pqc(doctype, user)
			own_doc, other_doc = self.owned_pair(doctype, linked or "a@example.com")
			if sees_all:
				self.assertEqual(condition, "", f"{roles} list {doctype}")
			elif linked:
				self.assertNotIn(condition, ("", "1=0"), f"{roles} list {doctype}")
				self.assertIn(linked, condition, f"{roles} list {doctype}")
			else:
				self.assertEqual(condition, "1=0", f"{roles} list {doctype}")
			if own_doc:
				self.assertEqual(
					bool(self.perms.has_permission(own_doc, user=user, ptype="read")),
					bool(sees_all or linked),
					f"{roles} read own {doctype}",
				)
			self.assertEqual(
				bool(self.perms.has_permission(other_doc, user=user, ptype="read")),
				sees_all,
				f"{roles} read other {doctype}",
			)
		for doctype, name in (("Consignor Applicant", "applicant@example.com"), ("Consignor Batch Payout", "BATCH-1")):
			condition = self.pqc(doctype, user)
			self.assertEqual(condition, "" if staff_only_ok else "1=0", f"{roles} list {doctype}")
			self.assertEqual(
				bool(self.perms.has_permission(self.doc(doctype, name), user=user, ptype="read")),
				staff_only_ok,
				f"{roles} read {doctype}",
			)

	def test_no_role_user_sees_nothing(self):
		self.assert_list_and_read("nobody@example.com", [], None, False, False)
		self.as_user("Guest", [])
		self.assertEqual(self.pqc("Store Consignor", "Guest"), "1=0")
		self.assertFalse(self.perms.has_permission(self.doc("Store Consignor", "a@example.com"), user="Guest"))

	def test_legacy_consignor_user_sees_only_their_own_records(self):
		self.assert_list_and_read("legacy@example.com", ["Consignor User"], "legacy@example.com", False, False)
		self.as_user("legacy@example.com", ["Consignor User"])
		self.assertTrue(self.perms.has_permission(self.doc("Store Consignor", "legacy@example.com"), user="legacy@example.com"))
		self.assertFalse(self.perms.has_permission(self.doc("Store Consignor", "a@example.com"), user="legacy@example.com"))
		self.assertFalse(self.perms.has_permission(self.doc("Consignor Product", "SKU-A"), user="legacy@example.com"))
		self.assertIn("legacy@example.com", self.pqc("Consignor Product", "legacy@example.com"))
		self.assertNotIn("a@example.com", self.pqc("Consignor Product", "legacy@example.com"))

	def test_consignor_a_cannot_read_consignor_b(self):
		self.assert_list_and_read("a@example.com", ["Consignor"], "a@example.com", False, False)
		self.as_user("a@example.com", ["Consignor"])
		self.assertTrue(self.perms.has_permission(self.doc("Store Consignor", "a@example.com"), user="a@example.com"))
		self.assertFalse(self.perms.has_permission(self.doc("Store Consignor", "b@example.com"), user="a@example.com"))
		self.assertTrue(self.perms.has_permission(self.doc("Consignor Product", "SKU-A"), user="a@example.com"))
		self.assertFalse(self.perms.has_permission(self.doc("Consignor Product", "SKU-B"), user="a@example.com"))
		self.assertTrue(self.perms.can_read_bank_details("Store Consignor", self.doc("Store Consignor", "a@example.com"), "a@example.com"))
		self.assertFalse(self.perms.can_read_bank_details("Store Consignor", self.doc("Store Consignor", "b@example.com"), "a@example.com"))

	def test_staff_keep_full_list_and_read_access(self):
		for role in STAFF_ROLES:
			self.assert_list_and_read("staff@example.com", [role], "a@example.com", True, True)
			self.as_user("staff@example.com", [role])
			self.assertTrue(self.perms.can_read_bank_details("Store Consignor", self.doc("Store Consignor", "b@example.com")))
			self.assertTrue(self.perms.can_read_bank_details("Consignor Applicant", self.doc("Consignor Applicant", "applicant@example.com")))

	def test_unlinked_consignor_sees_nothing(self):
		self.s.add("User", name="orphan@example.com", user_type="Website User")
		self.assert_list_and_read("orphan@example.com", ["Consignor"], None, False, False)

	def test_portal_and_sales_report_deny_users_without_a_consignor_role(self):
		self.as_user("nobody@example.com", [])
		with self.assertRaises(PermissionError_):
			self.portal.require_consignor_user()
		sales = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		with self.assertRaises(PermissionError_):
			sales.get_allowed_consignor("nobody@example.com")
		self.as_user("legacy@example.com", ["Consignor User"])
		self.assertEqual(self.portal.require_consignor_user(), "legacy@example.com")
		self.assertEqual(sales.get_allowed_consignor("legacy@example.com"), "legacy@example.com")
		self.as_user("a@example.com", ["Consignor"])
		self.assertEqual(self.portal.require_consignor_user(), "a@example.com")
		self.assertEqual(sales.get_allowed_consignor("a@example.com"), "a@example.com")

	def test_legacy_role_patch_only_adds_the_consignor_role(self):
		self.s.add("Role", name="Consignor", desk_access=0)
		self.s.add("Role", name="Consignor User", desk_access=0)
		user = self.s.find("User", "legacy@example.com")[0]
		user.roles = [D(role="Consignor User")]
		user.enabled = 1
		self.s.add("Has Role", name="HR-1", parent="legacy@example.com", parenttype="User", role="Consignor User")
		self.s.add("Has Role", name="HR-2", parent="nobody@example.com", parenttype="User", role="Employee")
		patch = importlib.import_module("retail_consignor_management.patches.grant_consignor_to_legacy_users")
		with mock.patch.object(Doc, "save", lambda doc, ignore_permissions=False: None, create=True):
			patch.execute()
		self.assertEqual([r.role for r in user.roles], ["Consignor User", "Consignor"])
		self.assertEqual(user.enabled, 1)
		nobody = self.s.find("User", "nobody@example.com")[0]
		self.assertFalse(getattr(nobody, "roles", None))
		self.assertEqual(nobody.enabled, 1)


if __name__ == "__main__":
	unittest.main()
