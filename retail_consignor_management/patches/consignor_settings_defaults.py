"""Write Consignor Settings DocType defaults that were never stored on the Single.

Frappe applies DocType defaults only while a Single has no rows in tabSingles.
Once any field is saved, later fields stay unset: Select shows blank, Int shows 0,
and Check shows unchecked even when the DocType default is 1. This patch stores
those defaults only where the value is still unset, and never replaces a value
staff already saved. Send and notification switches are left alone.
"""

import json
from pathlib import Path

import frappe

SETTINGS = "Consignor Settings"
DOCTYPE_JSON = (
	Path(__file__).resolve().parents[1]
	/ "retail_consignor_management"
	/ "doctype"
	/ "consignor_settings"
	/ "consignor_settings.json"
)
LAYOUT = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading", "Table", "Table MultiSelect"}
# Do not turn these on from a migration, even when the DocType default is 1.
SEND_SWITCHES = {
	"discount_notification",
	"auto_send_reports",
	"terms_email_enabled",
	"consignor_health_email_enabled",
}
# enable_automatic_monthly_reports stores these, with the values the site had before.
MONTHLY_REPORT_FIELDS = {"auto_create_reports", "auto_send_reports", "auto_send_day"}


def unset(value, fieldtype):
	if value is None:
		return True
	if fieldtype == "Check":
		return value == ""
	return isinstance(value, str) and not value.strip()


def stored_value(field, default):
	fieldtype = field.get("fieldtype")
	if fieldtype == "Check":
		return 1 if str(default) in ("1", "true", "True") else 0
	if fieldtype == "Int":
		return int(default)
	if fieldtype in ("Percent", "Currency", "Float"):
		text = str(default)
		return float(text) if "." in text else int(text)
	return default


def execute():
	saved = frappe.db.get_singles_dict(SETTINGS)
	if not saved:
		# Never saved: Frappe still uses every DocType default, but only while nothing is stored.
		return
	if store_defaults(saved, skip=SEND_SWITCHES | MONTHLY_REPORT_FIELDS) and hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)


def store_defaults(saved, skip):
	"""Store the default of every unset field that isn't in skip. Returns whether anything was written."""
	fields = json.loads(DOCTYPE_JSON.read_text(encoding="utf-8"))["fields"]
	wrote = False
	for field in fields:
		fieldname = field.get("fieldname")
		default = field.get("default")
		if not fieldname or field.get("fieldtype") in LAYOUT or default in (None, ""):
			continue
		if fieldname in skip:
			continue
		current = saved.get(fieldname) if fieldname in saved else None
		if fieldname in saved and not unset(current, field.get("fieldtype")):
			continue
		frappe.db.set_single_value(SETTINGS, fieldname, stored_value(field, default), update_modified=False)
		wrote = True
	return wrote
