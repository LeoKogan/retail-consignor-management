import frappe


def execute():
	"""Existing sites have this format as a custom one. The standard file of this release replaces it."""
	name = "Format for Consignor Monthly Sales Report"
	if frappe.db.exists("Print Format", name) and frappe.db.get_value("Print Format", name, "standard") != "Yes":
		frappe.db.set_value("Print Format", name, "modified", "2000-01-01 00:00:00", update_modified=False)
