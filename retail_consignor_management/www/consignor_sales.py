# Copyright (c) 2026, Nardo and contributors
# Portal wrapper for the "Consignor Sales" Script Report (/consignor-sales).
# Consignor users are forced to their own Store Consignor by the report itself.

from urllib.parse import urlencode

import frappe
from frappe.utils import get_first_day, today

from retail_consignor_management.outlets import get_sale_outlet_label
from retail_consignor_management.portal import apply_portal_context, require_consignor_user
from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import execute, get_allowed_consignor, get_totals
from retail_consignor_management.sku import find_consignor, get_display_names, get_link_codes

no_cache = 1
MAX_ROWS = 500  # lines in the table; the totals and the graph use every sale
MAX_PRODUCTS = 2000  # a longer list makes the page heavy


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/consignor-sales"
		raise frappe.Redirect
	allowed = get_allowed_consignor()
	picked = require_consignor_user()
	apply_portal_context(context, picked)
	fd = frappe.form_dict
	if allowed:
		consignor = allowed
	else:
		# Choosing "All consignors" sends an empty value; no value at all keeps the one already picked.
		# An unknown consignor finds no sales, rather than everyone's.
		given = fd.get("consignor")
		consignor = (find_consignor(given) or given) if "consignor" in fd else picked
	filters = {
		"from_date": fd.get("from_date") or str(get_first_day(today())),
		"to_date": fd.get("to_date") or today(),
		"consignor": consignor,
		"outlet": fd.get("outlet"),
		"product": fd.get("product"),
		"invoice": (fd.get("invoice") or "").strip(),
	}
	owner = {"email_id": consignor} if consignor else {}
	context.choose_consignor_first = not consignor and frappe.db.count("Consignor Product") > MAX_PRODUCTS
	context.products = [] if context.choose_consignor_first else frappe.get_all(
		"Consignor Product",
		filters=owner,
		fields=["name", "product_sku", "product_name"],
		order_by="product_name asc",
		limit_page_length=0,
	)
	# A product left over from another consignor would silently give an empty page.
	if filters["product"] not in {p.name for p in context.products}:
		filters["product"] = None

	_columns, data, _msg, chart, _summary = execute(filters)
	context.filters = frappe._dict(filters)
	context.names = get_display_names()
	context.link_codes = get_link_codes() if allowed is None else {}
	link_code = context.link_codes.get(consignor, consignor) if allowed is None else None
	context.download_query = urlencode({key: value for key, value in {**filters, "consignor": link_code}.items() if value})
	context.rows = data[::-1][:MAX_ROWS]  # newest first
	context.invoice_number = (data[0].invoice_number if filters["invoice"] and data else None) or filters["invoice"]
	context.is_truncated = len(data) > MAX_ROWS
	context.sale_count = len(data)
	context.is_cancelled = bool(filters["invoice"] and data and data[0].docstatus == 2)
	context.totals = get_totals(data)
	context.is_staff_view = allowed is None
	context.consignor = consignor
	context.chart = chart
	context.stores = get_stores(filters, data)
	names = {}
	for row in data:
		if row.outlet:
			names[row.outlet] = get_sale_outlet_label(row.outlet, row.get("outlet_name"))
			row.outlet_label = names[row.outlet]
		else:
			row.outlet_label = ""
	context.store_labels = {store: names.get(store) or get_sale_outlet_label(store) for store in context.stores}
	context.title = "Sales"


def get_stores(filters, data):
	"""Stores with sales for the other filters, plus the chosen one."""
	if filters["outlet"]:
		data = execute({**filters, "outlet": None})[1]
	return sorted({r.outlet for r in data if r.outlet} | ({filters["outlet"]} if filters["outlet"] else set()))
