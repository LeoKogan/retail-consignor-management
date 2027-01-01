"""Keep each existing site's monthly report setting when automatic reports become the default.

New sites create and send monthly reports automatically. A site that is being updated keeps what it
had: a saved switch stays as it is, and one that was never saved is stored as off, because a missing
value now counts as on. The file keeps its first name so that sites that already ran it don't run it again.
"""

import frappe

SETTINGS = "Consignor Settings"
# What a site did before this update when the field was never saved.
PREVIOUS_DEFAULTS = {"auto_create_reports": 0, "auto_send_reports": 0, "auto_send_day": 5}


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
	from retail_consignor_management.patches import consignor_settings_defaults

	saved = frappe.db.get_singles_dict(SETTINGS)
	if not saved:
		# Storing any field stops Frappe from using the defaults of the others, so store those as well.
		consignor_settings_defaults.store_defaults({}, skip=PREVIOUS_DEFAULTS)
	for field, previous in PREVIOUS_DEFAULTS.items():
		value = saved.get(field)
		if value in (None, "") or (field == "auto_send_day" and str(value) == "0"):
			frappe.db.set_single_value(SETTINGS, field, previous, update_modified=False)
	if hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
