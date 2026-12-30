"""Consigned products in a store count of the Retail Store app (/inventory-count).

Staff count everything on the shelves together. When the count is completed, consigned products
wait here for a Consignor Manager, because a difference also goes in the consignor's ledger and can
be paid by the store. See retail_store/inventory_count.py for the functions a handler needs.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.permissions import is_consignment_manager


def claim(item_codes):
	"""{item_code: consignor} for the Items that belong to a consignor."""
	rows = frappe.get_all(
		"Consignor Product",
		filters={"item": ["in", list(item_codes)], "has_variants": 0},
		fields=["item", "email_id"],
		limit_page_length=0,
	)
	return {row.item: row.email_id for row in rows if row.email_id}


def get_info(warehouse):
	from retail_consignor_management.consignment_dropoff import get_allowed_warehouses, posting_enabled

	blocked = None
	if not posting_enabled():
		blocked = _("Turn on stock posting in Consignor Settings first, so that consigned stock is kept per store.")
	elif warehouse not in get_allowed_warehouses():
		blocked = _("This store is not one of the outlets in Consignor Settings.")
	return {
		"title": _("Consigned products"),
		"approver": _("Consignor Manager"),
		"can_post": is_consignment_manager(),
		"blocked": blocked,
		"option": _("Pay the consignors for missing products"),
	}


def post(count, lines, pay_missing):
	"""One consignor's lines: the ledger, the payment for missing products and the warehouse stock."""
	from retail_consignor_management.portal import record_count

	consignor, counted = lines[0].owner_name, []
	for line in lines:
		# A full count lists every product. The ledger only needs those that were counted or changed.
		if not line.counted and line.new_qty == line.available_qty:
			continue
		name = frappe.db.get_value("Consignor Product", {"item": line.item_code, "email_id": consignor}, "name")
		if not name:
			frappe.throw(_("{0} no longer belongs to {1}.").format(line.item_name, consignor))
		if flt(line.new_qty) != cint(line.new_qty) or flt(line.available_qty) != cint(line.available_qty):
			frappe.throw(_("{0}: consigned products are counted in whole numbers.").format(line.item_name))
		counted.append((frappe.get_doc("Consignor Product", name), cint(line.new_qty), cint(line.available_qty)))
	entries = record_count(consignor, counted, count.warehouse, f"{count.title} ({count.name})", pay_missing)
	purposes = {frappe.db.get_value("Stock Entry", entry, "purpose"): entry for entry in entries or []}
	result = {}
	for line in lines:
		difference = flt(line.new_qty) - flt(line.available_qty)
		entry = purposes.get("Material Receipt" if difference > 0 else "Material Issue") if difference else None
		if entry:
			result[line.item_code] = {"voucher_type": "Stock Entry", "voucher_no": entry}
	return result
