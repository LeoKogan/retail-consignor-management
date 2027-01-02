"""Make sure the new discount fields exist before sales are posted.

The fields are part of the DocTypes (Consignor Ledger Entry, Consignor Sales Report Detail and
Consignor Settings). This patch only checks that the columns are there after the DocTypes are
synced, and stores the default for discounts of unknown source where nothing was chosen yet.
Existing ledger entries are not changed.
"""

import frappe

DEFAULT_UNKNOWN = "List price (as a store discount)"


def execute():
	for doctype in ("Consignor Ledger Entry", "Consignor Sales Report Detail"):
		if frappe.db.exists("DocType", doctype):
			frappe.reload_doc("retail_consignor_management", "doctype", frappe.scrub(doctype))
	if frappe.db.exists("DocType", "Consignor Settings"):
		frappe.reload_doc("retail_consignor_management", "doctype", "consignor_settings")
		if not (frappe.db.get_single_value("Consignor Settings", "unknown_discount_paid_on") or "").strip():
			frappe.db.set_single_value(
				"Consignor Settings", "unknown_discount_paid_on", DEFAULT_UNKNOWN, update_modified=False
			)
