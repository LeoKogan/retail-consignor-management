import frappe


def execute():
	"""Give users who still have the legacy Consignor User role the Consignor role as well.

	This only appends a role. It does not create, enable, invite, disable, or rename users.
	"""
	if not frappe.db.exists("Role", "Consignor") or not frappe.db.exists("Role", "Consignor User"):
		return
	users = frappe.get_all(
		"Has Role",
		filters={"role": "Consignor User", "parenttype": "User"},
		pluck="parent",
	)
	for user in users:
		if not user or user in ("Guest", "Administrator"):
			continue
		if not frappe.db.exists("User", user):
			continue
		if frappe.db.exists("Has Role", {"parent": user, "role": "Consignor", "parenttype": "User"}):
			continue
		doc = frappe.get_doc("User", user)
		doc.append("roles", {"role": "Consignor"})
		doc.save(ignore_permissions=True)
	if hasattr(frappe, "clear_cache"):
		frappe.clear_cache()
