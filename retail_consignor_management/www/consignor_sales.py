# Copyright (c) 2026, Nardo and contributors
# Portal wrapper for the "Consignor Sales" Script Report (/consignor-sales).
# Consignor users are forced to their own Store Consignor by the report itself.

from datetime import date

from retail_consignor_management import portal_lists as lists

import frappe
from frappe.utils import get_first_day, today

from retail_consignor_management.outlets import get_sale_outlet_label
from retail_consignor_management.portal import apply_portal_context, require_consignor_user
from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import execute, get_allowed_consignor, get_totals, sales_over_time
from retail_consignor_management.sku import find_consignor, get_display_names, get_link_codes

no_cache = 1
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
	errors = []
	date_values = {}
	for key, fallback in (("from_date", str(get_first_day(today()))), ("to_date", today())):
		value = lists.arg(fd, key) or str(fallback)
		try:
			date.fromisoformat(value)
		except ValueError:
			errors.append("Enter a valid date for " + ("From" if key == "from_date" else "To") + ".")
			value = str(fallback)
		date_values[key] = value
	filters = {
		**date_values,
		"consignor": consignor,
		"outlet": lists.arg(fd, "outlet") or None,
		"product": lists.arg(fd, "product") or None,
		"invoice": lists.arg(fd, "invoice"),
	}
	if filters["from_date"] > filters["to_date"] and not filters["invoice"]:
		errors.append("Start date cannot be after end date.")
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
	context.invoice_number = (data[0].invoice_number if filters["invoice"] and data else None) or filters["invoice"]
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
	base = dict(
		from_date=filters["from_date"], to_date=filters["to_date"],
		outlet=filters["outlet"], product=filters["product"], invoice=filters["invoice"],
	)
	extra = []
	keep_empty = ()
	if context.is_staff_view:
		base = {"consignor": link_code or "", **base}
		keep_empty = ("consignor",)
		extra.append({
			"name": "consignor", "label": "Consignor", "type": "select", "value": link_code or "",
			"all_label": "All consignors", "placeholder": "",
			"options": [{"value": c.link_code, "label": c.consignor_name or c.name} for c in (context.consignor_list or [])],
		})
	extra += [
		{"name": "outlet", "label": "Outlet", "type": "select", "value": filters["outlet"] or "",
		 "all_label": "All outlets", "placeholder": "",
		 "options": [{"value": store, "label": context.store_labels.get(store) or store} for store in context.stores]},
		{"name": "product", "label": "Product", "type": "select", "value": filters["product"] or "",
		 "all_label": "Choose a consignor first" if context.choose_consignor_first else "All products", "placeholder": "",
		 "options": [{"value": p.name, "label": (p.product_name or p.name) + (f" ({p.product_sku})" if p.product_sku else "")}
		             for p in context.products]},
		{"name": "from_date", "label": "From", "type": "date", "value": filters["from_date"], "placeholder": "", "options": []},
		{"name": "to_date", "label": "To", "type": "date", "value": filters["to_date"], "placeholder": "", "options": []},
	]
	if filters["invoice"]:
		# A single invoice covers its own date, independent of the default date range.
		base = {k: v for k, v in base.items() if k in ("consignor", "invoice")}

	columns = [
		lists.column("date", "Date", lambda r: str(r.sale_date or "")),
		lists.column("invoice_number", "Invoice", lambda r: r.invoice_number),
	]
	if context.is_staff_view:
		columns.append(lists.column("consignor", "Consignor",
		                            lambda r: context.names.get(r.consignor, "Unknown consignor") if r.consignor else ""))
	columns += [
		lists.column("sku", "SKU", lambda r: r.sku),
		lists.column("product_name", "Product", lambda r: r.product_name),
		lists.column("quantity", "Qty", lambda r: int(lists.number(r.quantity)), numeric=True),
		lists.column("retail", "Retail", lambda r: lists.number(r.retail_amount), numeric=True),
		lists.column("consignor_share", "Consignor share" if context.is_staff_view else "Your share",
		             lambda r: lists.number(r.consignor_share), numeric=True),
		lists.column("store_share", "Store share", lambda r: lists.number(r.store_share), numeric=True),
		lists.column("outlet_name", "Outlet", lambda r: r.outlet_label or context.store_labels.get(r.outlet, "") or ""),
	]
	# A consignor's export and page must remain strictly limited to that consignor.
	if allowed:
		data = [r for r in data if r.consignor == allowed]

	selector = lists.search("reference", "Invoice, SKU or product",
	                        lambda r: [r.invoice_number, r.sku, r.product_name], "Invoice, SKU or product name")
	list_filters = [selector, lists.choice(
		"sale_type", "Type", [("sale", "Sale"), ("return", "Return")],
		lambda r: "return" if lists.number(r.quantity) < 0 else "sale",
	)]
	context.rows, filtered = lists.apply(
		context, data[::-1], path="/consignor-sales", kind="sales", consignor=consignor,
		filters=list_filters, columns=columns, default_sort=("date", "desc"),
		base_filters=base, keep_empty=keep_empty, custom_filters=True,
		extra_fields=extra, initial_errors=errors,
	)
	if filters["invoice"]:
		# Preserve the selected invoice when applying additional filters or sorting.
		context.portal_list["fields"] = [f for f in context.portal_list["fields"] if f["name"] not in base]
		context.portal_list["hidden"] += [{"name": k, "value": v or ""} for k, v in base.items()]
	context.is_truncated = False
	context.sale_count = len(filtered)
	context.totals = get_totals(filtered)
	if context.portal_list["active"]:
		if data and filters["invoice"]:
			chart_from = chart_to = str(data[0].sale_date)
		else:
			chart_from, chart_to = filters["from_date"], filters["to_date"]
		labels, amounts = sales_over_time(filtered, chart_from, chart_to)
		context.chart = {"data": {"labels": labels, "datasets": [{"name": "Retail Amount", "values": amounts}]}, "type": chart["type"]}
	context.has_sales = bool(filtered)


def get_stores(filters, data):
	"""Stores with sales for the other filters, plus the chosen one."""
	if filters["outlet"]:
		data = execute({**filters, "outlet": None})[1]
	return sorted({r.outlet for r in data if r.outlet} | ({filters["outlet"]} if filters["outlet"] else set()))
