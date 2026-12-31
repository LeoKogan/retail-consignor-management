"""Consignor Product Health: consignor rate, brand, disabled consignor and SKU checks. Report only."""

import frappe
from frappe import _

from retail_consignor_management.consignor_health import enabled_checks, find_issues
from retail_consignor_management.permissions import is_consignment_manager

REPORT = "Consignor Product Health"


def execute(filters=None):
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can see this report."), frappe.PermissionError)
	filters = filters or {}
	checks = enabled_checks(frappe.get_cached_doc("Consignor Settings"))
	if filters.get("check"):
		checks = {filters["check"]}
	rows = find_issues(checks)
	if filters.get("consignor"):
		rows = [r for r in rows if r.consignor == filters["consignor"]]
	columns = [
		{"label": _("Check"), "fieldname": "check", "fieldtype": "Data", "width": 190},
		{"label": _("Consignor"), "fieldname": "consignor", "fieldtype": "Link", "options": "Store Consignor", "width": 200},
		{"label": _("Consignor Name"), "fieldname": "consignor_name", "fieldtype": "Data", "width": 160},
		{"label": _("SKU"), "fieldname": "product", "fieldtype": "Link", "options": "Consignor Product", "width": 160},
		{"label": _("Product"), "fieldname": "product_name", "fieldtype": "Data", "width": 220},
		{"label": _("Detail"), "fieldname": "detail", "fieldtype": "Data", "width": 320},
	]
	return columns, rows
