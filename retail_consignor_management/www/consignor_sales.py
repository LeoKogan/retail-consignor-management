# Copyright (c) 2026, Nardo and contributors
# Portal wrapper for the "Consignor Sales" Script Report (/consignor-sales).
# Consignor users are forced to their own Store Consignor by the report itself.

import frappe
from frappe.utils import get_first_day, today

from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import execute, get_allowed_consignor, get_totals

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/consignor-sales"
		raise frappe.Redirect
	allowed = get_allowed_consignor()
	fd = frappe.form_dict
	filters = {
		"from_date": fd.get("from_date") or str(get_first_day(today())),
		"to_date": fd.get("to_date") or today(),
		"consignor": fd.get("consignor"),
		"outlet": fd.get("outlet"),
		"product": fd.get("product"),
	}
	columns, data, _msg, chart, _summary = execute(filters)
	context.filters = frappe._dict(filters)
	context.rows = data
	context.totals = get_totals(data)
	context.is_staff_view = allowed is None
	context.consignor = allowed
	context.chart = chart
	outlets = []
	if allowed is None:
		if frappe.db.exists("DocType", "Outlets"):
			outlets.extend(frappe.get_all("Outlets", pluck="name"))
		from retail_consignor_management.consignment_dropoff import get_allowed_warehouses

		outlets.extend(get_allowed_warehouses())
	else:
		outlets = [r.outlet for r in data if r.outlet]
		if filters.get("outlet") and filters["outlet"] not in outlets:
			outlets.append(filters["outlet"])
	context.outlets = sorted(set(outlets))
	context.show_sidebar = False
	context.title = "Sales"
