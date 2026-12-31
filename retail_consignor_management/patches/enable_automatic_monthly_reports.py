"""Turn on automatic creation and sending of monthly Consignor reports on existing sites.

Writes the settings directly, without the form's validation, which skips a month when a manager
turns sending on late. Leaves the record of sent months unchanged: reports already sent stay sent.
"""

import frappe

SETTINGS = "Consignor Settings"


def fill_missing():
	"""Install and migrate: partially saved settings don't get the DocType defaults from Frappe."""
	saved = frappe.db.get_singles_dict(SETTINGS)
	if not saved:
		return  # Never saved: Frappe uses the defaults of every field.
	wrote = False
	for field in ("auto_create_reports", "auto_send_reports", "auto_send_day"):
		if saved.get(field) in (None, ""):
			frappe.db.set_single_value(SETTINGS, field, 1, update_modified=False)
			wrote = True
	if wrote and hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)


def execute():
	saved = frappe.db.get_singles_dict(SETTINGS)
	if not saved:
		return
	frappe.db.set_single_value(SETTINGS, "auto_create_reports", 1, update_modified=False)
	frappe.db.set_single_value(SETTINGS, "auto_send_reports", 1, update_modified=False)
	day = saved.get("auto_send_day")
	# Replace the previous default of the 5th; keep a different day that a manager chose.
	if day in (None, "") or str(day) in ("0", "5"):
		frappe.db.set_single_value(SETTINGS, "auto_send_day", 1, update_modified=False)
	if hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
