"""Consigned products in a store count of the Retail Store app (/inventory-count).

Staff count everything on the shelves together. When the count is completed, each consigned
product's difference is compared with the consignor's own stock record, and the differences become
Consignor Adjustments: one for what is missing and one for what is extra, per consignor. They wait
for a Consignor Manager like any other adjustment, and no consigned stock changes before that.
See retail_store/inventory_count.py for the functions a handler needs.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from retail_consignor_management.outlets import get_holdings, get_label

ADJUSTMENT = "Consignor Adjustment"
# ERPNext may submit larger stock documents in the background. Smaller ones are also easier to check.
MAX_LINES = 100


def claim(item_codes):
	"""{item_code: consignor} for the Items that belong to a consignor."""
	rows = frappe.get_all(
		"Consignor Product",
		filters={"item": ["in", list(item_codes)], "has_variants": 0},
		fields=["item", "email_id"],
		limit_page_length=0,
	)
	return {row.item: row.email_id for row in rows if row.email_id}


def get_blocked(warehouse):
	"""Why consigned products can't be counted in this store, or None."""
	from retail_consignor_management.consignment_dropoff import get_allowed_warehouses, posting_enabled

	if not posting_enabled():
		return _("Turn on stock posting in Consignor Settings first, so that consigned stock is kept per store.")
	if warehouse not in get_allowed_warehouses():
		return _("This store is not one of the outlets in Consignor Settings.")


def post(count, lines):
	"""One consignor's lines: create the adjustments that wait for approval."""
	consignor = lines[0].owner_name
	products = {
		row.item: row
		for row in frappe.get_all(
			"Consignor Product",
			filters={"item": ["in", [line.item_code for line in lines]], "email_id": consignor, "has_variants": 0},
			fields=["name", "item", "product_name", "qty_on_hand"],
			limit_page_length=0,
		)
	}
	for line in lines:
		if line.item_code not in products:
			frappe.throw(_("{0} no longer belongs to {1}.").format(line.item_name, consignor))
		if any(flt(qty) != cint(qty) for qty in (line.counted_qty, line.expected_qty)):
			frappe.throw(_("{0}: consigned products are counted in whole numbers.").format(line.item_name))
	names = [product.name for product in products.values()]
	stop_if_adjusted_since(count, lines, products)
	replace_waiting(count, consignor, set(names))

	holdings = get_holdings(names)
	compared, result = {}, {}
	for line in lines:
		product = products[line.item_code]
		item_stock = sum(holdings[product.name].values())
		row = compared[line.item_code] = {
			"product": product.name,
			"product_name": product.product_name,
			"expected": cint(line.expected_qty),
			"counted": cint(line.counted_qty) if line.counted else 0,
			# Pieces sold after they were counted are not missing twice.
			"difference": cint(line.new_qty) - cint(line.available_qty),
			"item_stock": item_stock,
			"consignor_stock": cint(product.qty_on_hand),
			"record_difference": cint(product.qty_on_hand) - item_stock,
		}
		if row["record_difference"]:
			result[line.item_code] = {
				"note": _("Before the count, the consignor's record said {0} and the Item's stock {1}, in all stores together").format(
					row["consignor_stock"], item_stock
				)
			}
	for stock_change, sign in (("Remove", -1), ("Add", 1)):
		changed = [(code, row) for code, row in compared.items() if row["difference"] * sign > 0]
		for start in range(0, len(changed), MAX_LINES):
			part = changed[start : start + MAX_LINES]
			name = create_adjustment(count, consignor, stock_change, [row for _code, row in part])
			for code, _row in part:
				result.setdefault(code, {}).update(voucher_type=ADJUSTMENT, voucher_no=name)
	return result


def create_adjustment(count, consignor, stock_change, rows):
	doc = frappe.get_doc(
		{
			"doctype": ADJUSTMENT,
			"date": nowdate(),
			"consignor": consignor,
			"inventory_count": count.name,
			"stock_change": stock_change,
			# The store pays for what is missing. The Consignor Manager can change this before approving.
			"responsibility": "Store",
			"custom_source_warehouse": count.warehouse,
			"comments": _("From the inventory count {0} of {1}").format(
				frappe.utils.escape_html(count.title or count.name), frappe.utils.escape_html(get_label(count.warehouse))
			),
			"products": [
				{
					"product_name": row["product"],
					"quantity": abs(row["difference"]),
					"notes": _("Counted {0}, expected {1}").format(row["counted"], row["expected"]),
				}
				for row in rows
			],
			"count_comparison": rows,
		}
	)
	doc.flags.from_count = True
	doc.insert(ignore_permissions=True)  # the Store Manager role was checked when the count was completed
	return doc.name


def stop_if_adjusted_since(count, lines, products):
	"""An earlier count's adjustment that was approved or cancelled after this product was counted: the difference no longer fits."""
	changed = dict(
		frappe.db.sql(
			"""select row.product_name, max(ledger.creation)
			from `tabConsignor Ledger Entry` ledger
			join `tabConsignor Adjustment` adj on adj.name = ledger.reference_name
			join `tabConsignor Dropoff Products` row on row.parent = adj.name and row.parenttype = 'Consignor Adjustment'
			where ledger.reference_doctype = 'Consignor Adjustment' and ifnull(adj.inventory_count, '') != ''
				and adj.custom_source_warehouse = %s and row.product_name in %s
			group by row.product_name""",
			(count.warehouse, [product.name for product in products.values()]),
		)
	)
	late = [
		line.item_name
		for line in lines
		if line.counted and changed.get(products[line.item_code].name) and changed[products[line.item_code].name] > line.counted_at
	]
	if late:
		frappe.throw(
			_("An earlier count of these products was approved or cancelled after they were counted. Count them again, or exclude them: {0}").format(
				", ".join(late[:10])
			)
		)


def replace_waiting(count, consignor, products):
	"""The latest count wins: a waiting adjustment of an earlier count would change the same difference twice."""
	for name in frappe.get_all(
		ADJUSTMENT,
		filters={
			"docstatus": 0,
			"consignor": consignor,
			"custom_source_warehouse": count.warehouse,
			"inventory_count": ["is", "set"],
		},
		pluck="name",
		limit_page_length=0,
	):
		doc = frappe.get_doc(ADJUSTMENT, name)
		keep = [row for row in doc.products if row.product_name not in products]
		if len(keep) == len(doc.products):
			continue
		if not keep:
			frappe.delete_doc(ADJUSTMENT, name, ignore_permissions=True)
			continue
		doc.products = keep
		doc.count_comparison = [row for row in doc.count_comparison if row.product not in products]
		doc.flags.from_count = True
		doc.save(ignore_permissions=True)
		doc.add_comment("Comment", _("Products that were counted again in {0} were taken off.").format(count.title or count.name))
