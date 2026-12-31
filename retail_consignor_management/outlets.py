# Copyright (c) 2026, Nardo and contributors
"""Consignment stock by outlet.

An outlet is one of the store warehouses in Consignor Settings. Quantities come from ERPNext's own
stock, so a till sale or a transfer between stores shows here without a second count to maintain.
Without stock posting there are no outlets, only the total each product holds.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.consignment_dropoff import (
	get_allowed_warehouses,
	get_company,
	get_default_store_warehouse,
	no_stores_message,
	posting_enabled,
	resolve_item_code,
)
from retail_consignor_management.stock import create_ledger_entry


def get_label(warehouse):
	"""Main Street, for the warehouse Main Street - ABC."""
	return (frappe.db.get_value("Warehouse", warehouse, "warehouse_name", cache=True) if warehouse else None) or warehouse or ""


def get_sale_outlet_label(outlet, outlet_name=None):
	"""Readable store name for a sale. Imported External POS rows keep a separate outlet name."""
	if outlet_name:
		return outlet_name
	if not outlet:
		return ""
	label = get_label(outlet)
	if label and label != outlet:
		return label
	named = frappe.db.get_value("Warehouse", {"warehouse_name": outlet}, "warehouse_name")
	if named:
		return named
	sale_name = frappe.db.get_value("Consignor Product Sale", {"outlet_external_id": outlet}, "outlet_name")
	return sale_name or label


def get_outlets():
	if not posting_enabled():
		return []
	return [frappe._dict(name=name, label=get_label(name)) for name in get_allowed_warehouses()]


def add_outlets(context):
	"""The outlets to choose from, with the one that fits this person."""
	context.outlets = get_outlets()
	context.default_outlet = _get_default(context.outlets)
	context.no_stores = no_stores_message() if posting_enabled() and not context.outlets else None


def _get_default(outlets):
	default = get_default_store_warehouse() if outlets else None
	return default or (outlets[0].name if len(outlets) == 1 else None)


def choose_outlet(outlet=None):
	"""The outlet of a new entry, or None where outlets are not used."""
	outlets = get_outlets()
	if not outlets:
		if posting_enabled():
			frappe.throw(no_stores_message())
		return None
	outlet = outlet or _get_default(outlets)
	if not outlet:
		frappe.throw(_("Choose the store."))
	if outlet not in [o.name for o in outlets]:
		frappe.throw(_("{0} is not one of the stores.").format(outlet))
	return outlet


def get_holdings(products):
	"""Return {product: {warehouse: quantity}} for the names of consignor products."""
	products = list(products)
	holdings = {name: {} for name in products}
	if not products or not posting_enabled():
		return holdings
	items = {
		p.item: p.name
		for p in frappe.get_all("Consignor Product", filters={"name": ["in", products]}, fields=["name", "item"], limit_page_length=0)
		if p.item
	}
	if not items:
		return holdings

	def add(item, warehouse, qty):
		held = holdings[items[item]]
		held[warehouse] = held.get(warehouse, 0) + flt(qty)

	for row in frappe.get_all(
		"Bin", filters={"item_code": ["in", list(items)]}, fields=["item_code", "warehouse", "actual_qty"], limit_page_length=0
	):
		add(row.item_code, row.warehouse, row.actual_qty)
	# ERPNext moves the stock of a POS Invoice only when the till is closed.
	still_open = frappe.get_all(
		"POS Invoice", filters={"docstatus": 1, "consolidated_invoice": ["is", "not set"]}, pluck="name", limit_page_length=0
	)
	if still_open:
		for row in frappe.get_all(
			"POS Invoice Item",
			filters={"parent": ["in", still_open], "item_code": ["in", list(items)]},
			fields=["item_code", "warehouse", "qty", "stock_qty"],
			limit_page_length=0,
		):
			add(row.item_code, row.warehouse, -flt(row.stock_qty or row.qty))
	return {name: {wh: cint(qty) for wh, qty in held.items() if cint(qty)} for name, held in holdings.items()}


def get_product_holding(product):
	"""Pieces a product holds. Warehouse stock when posting is on, otherwise the product count."""
	name = product if isinstance(product, str) else product.get("name")
	item = None if isinstance(product, str) else product.get("item")
	if item is None:
		item = frappe.db.get_value("Consignor Product", name, "item")
	if posting_enabled() and item:
		return sum((get_holdings([name]).get(name) or {}).values())
	if isinstance(product, str):
		return cint(frappe.db.get_value("Consignor Product", name, "qty_on_hand"))
	return cint(product.get("qty_on_hand"))


def apply_warehouse_stock(rows):
	"""Show warehouse quantities on portal rows when stock posting is on."""
	rows = list(rows)
	if not rows or not posting_enabled():
		return rows
	missing_item = [row.name for row in rows if not row.get("item")]
	items = {
		row.name: row.item
		for row in frappe.get_all(
			"Consignor Product", filters={"name": ["in", missing_item]}, fields=["name", "item"], limit_page_length=0
		)
	} if missing_item else {}
	holdings = get_holdings([row.name for row in rows])
	for row in rows:
		item = row.get("item") or items.get(row.name)
		if item:
			row.qty_on_hand = sum((holdings.get(row.name) or {}).values())
			row.held = holdings.get(row.name) or {}
	return rows


def get_consignor_holding(consignor):
	"""Total pieces a consignor still has, using the same stock the portal shows."""
	if not consignor:
		return 0
	products = frappe.get_all(
		"Consignor Product",
		filters={"email_id": consignor, "has_variants": 0},
		fields=["name", "item", "qty_on_hand"],
		limit_page_length=0,
	)
	return sum(get_product_holding(product) for product in products)


def add_holdings(rows):
	"""Give each product row `held`, its quantity by warehouse."""
	holdings = get_holdings([row.name for row in rows])
	for row in rows:
		row.held = holdings[row.name]
	return rows


def describe(held, total):
	"""Lines such as {"label": "Main Street", "qty": 4}, with what no outlet has yet at the end."""
	if not posting_enabled():
		return []
	lines = sorted(({"label": get_label(wh), "qty": qty} for wh, qty in held.items()), key=lambda line: line["label"])
	missing = cint(total) - sum(held.values())
	if missing > 0:
		lines.append({"label": _("No outlet yet"), "qty": missing})
	return lines


def add_held_together(held, more):
	for warehouse, qty in more.items():
		held[warehouse] = held.get(warehouse, 0) + qty
	return held


def check_available(quantities, outlet):
	"""Stop when more would leave the outlet than it holds. `quantities` is {product: quantity}."""
	if not outlet:
		return
	holdings = get_holdings(quantities)
	for product, wanted in quantities.items():
		held = holdings[product].get(outlet, 0)
		if wanted > held:
			message = _("{0}: only {1} at {2}, so {3} can't be taken out.").format(product, held, get_label(outlet), wanted)
			elsewhere = [f"{get_label(wh)}: {qty}" for wh, qty in sorted(holdings[product].items()) if wh != outlet and qty > 0]
			if elsewhere:
				message += " " + _("Other stores have {0}.").format(", ".join(elsewhere))
			frappe.throw(message)


def transfer(quantities, source, target, notes=None):
	"""Move {product: quantity} from one outlet to another. The consignor's total stays the same."""
	if source == target:
		frappe.throw(_("Choose two different stores."))
	check_available(quantities, source)
	company = get_company()
	entry = frappe.new_doc("Stock Entry")
	entry.stock_entry_type = entry.purpose = "Material Transfer"
	entry.company = company
	entry.remarks = notes
	for product, qty in quantities.items():
		entry.append("items", {
			"item_code": resolve_item_code(frappe.get_doc("Consignor Product", product)),
			"qty": qty,
			"s_warehouse": source,
			"t_warehouse": target,
			"cost_center": frappe.db.get_value("Company", company, "cost_center"),
		})
	entry.flags.ignore_permissions = True
	entry.insert(ignore_permissions=True)  # the caller checks the role
	entry.submit()
	return entry.name


def record_transfer(doc, method=None):
	"""Hook: Stock Entry on_submit and on_cancel. Show transfers in the ledger, also those made in ERPNext."""
	if doc.purpose != "Material Transfer":
		return
	cancelled = doc.docstatus == 2
	for row in doc.get("items") or []:
		if not row.s_warehouse or not row.t_warehouse or row.s_warehouse == row.t_warehouse:
			continue
		product = frappe.db.get_value(
			"Consignor Product", {"item": row.item_code}, ["name", "email_id", "product_name"], as_dict=True
		)
		if not product or not product.email_id:
			continue
		qty = flt(row.get("transfer_qty") or row.qty) * (-1 if cancelled else 1)
		remarks = f"{product.product_name or product.name}: {get_label(row.s_warehouse)} to {get_label(row.t_warehouse)} · {doc.name}"
		for outlet, change in ((row.s_warehouse, -qty), (row.t_warehouse, qty)):
			create_ledger_entry(
				consignor=product.email_id,
				entry_type="Transfer",
				qty=change,
				reference_doctype="Consignor Product",
				reference_name=product.name,
				remarks=f"Cancelled: {remarks}" if cancelled else remarks,
				posting_date=None if cancelled else doc.posting_date,
				outlet=outlet,
			)
