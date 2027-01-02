import frappe
from frappe.permissions import add_permission, update_permission_property

DOCTYPE, ROLE = "Consignor Applicant", "Store Manager"


def execute():
	"""A site with its own copy of these permissions doesn't get the Store Manager row from the app."""
	if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE}):
		return
	if frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": ROLE, "permlevel": 0}):
		return  # an administrator already decided
	add_permission(DOCTYPE, ROLE, 0)
	for ptype in ("read", "write", "select", "print", "email", "report", "export"):
		update_permission_property(DOCTYPE, ROLE, 0, ptype, 1)
