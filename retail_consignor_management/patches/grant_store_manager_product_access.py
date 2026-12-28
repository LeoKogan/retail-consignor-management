import frappe
from frappe.permissions import update_permission_property


def execute():
	"""Setup copied Consignor Product permissions to the site before Store Managers could edit products."""
	if frappe.db.exists("Custom DocPerm", {"parent": "Consignor Product", "role": "Store Manager", "permlevel": 0}):
		for ptype in ("create", "write"):
			update_permission_property("Consignor Product", "Store Manager", 0, ptype, 1)
