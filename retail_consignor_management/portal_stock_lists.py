"""Shared filters and line-by-line CSV export for consignor stock movement lists."""

import frappe

from retail_consignor_management import portal_lists as lists
from retail_consignor_management.outlets import get_label

PAGE_SIZES = (10, 20, 50)

# Same wording as the status badges on Consignor Stock Return lines.
RETURN_STATUS_LABELS = {
	"Pending Manager Approval": "In review",
	"Pending Approval": "In review",
	"Pending": "In review",
	"Rejected": "Not accepted",
}


def child_lines(doctype, documents, parenttype, fields):
	"""Read all lines of the given documents in one query, grouped by document."""
	grouped = {doc.name: [] for doc in documents}
	if grouped:
		lines = frappe.get_all(
			doctype,
			filters={"parent": ["in", list(grouped)], "parenttype": parenttype},
			fields=["parent", *fields],
			order_by="idx asc",
			limit_page_length=0,
		)
		for line in lines:
			parent = line.pop("parent", None)
			if parent in grouped:
				grouped[parent].append(line)
	return grouped


def products(consignor, names):
	"""Product details, limited to products that belong to this consignor."""
	names = sorted({name for name in names if name})
	if not names:
		return {}
	rows = frappe.get_all(
		"Consignor Product",
		filters={"name": ["in", names], "email_id": consignor},
		fields=["name", "product_sku", "product_name", "product_sell_price", "sale_price"],
		limit_page_length=0,
	)
	return {row.name: row for row in rows}


def outlet_labels():
	cache = {}

	def label(warehouse):
		if warehouse not in cache:
			cache[warehouse] = get_label(warehouse)
		return cache[warehouse]

	return label


def sku(line):
	return str(line.get("product") or "").upper()


def apply(context, rows, *, path, kind, consignor, date, outlet, lines, extra_label, extra,
          status_labels=None, date_sort=None, status_label="Status", route=False):
	"""Apply the portal list controls to documents already scoped to one consignor.

	Each document has line_items. A search matches when any of its lines matches.
	`outlet` returns a warehouse, or a list of them. With `route`, each line has its own origin and destination.
	"""
	statuses = sorted({row.status for row in rows if row.get("status")}, key=lists.text)
	labels = status_labels or {}
	status_options = []
	for status in statuses:
		caption = labels.get(status, status)
		# Disambiguate statuses whose displayed wording happens to be the same.
		if [labels.get(s, s) for s in statuses].count(caption) > 1:
			caption = f"{caption} ({status})"
		status_options.append((status, caption))

	def warehouses(row):
		value = outlet(row)
		return value if isinstance(value, list) else [value] if value else []

	outlets = {}
	label = outlet_labels()
	for row in rows:
		for warehouse in warehouses(row):
			if warehouse not in outlets:
				outlets[warehouse] = label(warehouse)
	outlet_options = sorted(outlets.items(), key=lambda item: (lists.text(item[1]), lists.text(item[0])))

	def searchable(row):
		values = []
		for line in lines(row):
			values.extend([line.get("product"), line.get("product_sku"), line.get("product_name"),
			               line.get("item_description")])
		return values

	def sort_date(row):
		day = str(date(row) or "")[:10]
		if not day:
			return None
		return date_sort(row) if date_sort else (day, str(row.get("modified") or ""))

	page, filtered = lists.apply(
		context, rows, path=path, kind=kind, consignor=consignor,
		filters=lists.dates(date) + [
			lists.choice("status", status_label, status_options, lambda row: row.get("status")),
			lists.choice("outlet", "Outlet", outlet_options, warehouses),
			lists.search("q", "SKU or product", searchable, "SKU or product name"),
		],
		columns=[
			lists.column("date", "Date", sort_date),
			lists.column("status", status_label, lambda row: labels.get(row.get("status"), row.get("status"))),
		],
		default_sort=("date", "desc"),
		page_sizes=PAGE_SIZES,
	)
	if lists.is_export(context):
		data = [["Document", "Date", status_label, *(["From", "To"] if route else ["Outlet"]), "SKU", "Product", "Qty", extra_label]]
		for row in filtered:
			base = [row.name, str(date(row) or "")[:10], row.get("status") or ""]
			places = [", ".join(label(warehouse) for warehouse in warehouses(row))]
			items = lines(row)
			for line in items:
				data.append(base + ([line["origin"], line["destination"]] if route else places) + [
					sku(line),
					line.get("product_name") or line.get("item_description") or line.get("product") or "",
					line.get("qty"),
					extra(row, line),
				])
			if not items:
				# Keep documents without lines visible in the export.
				data.append(base + (["", ""] if route else places) + ["", "", "", ""])
		context._portal_csv = data
	return page


