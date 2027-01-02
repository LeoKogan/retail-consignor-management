# koganyyc01 / 2026-09-05 — portal experience v1 stock + ledger helpers
# Copyright (c) 2026, Nardo and contributors

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import flt, nowdate, nowtime, cint


PENDING_RETURN_STATUSES = ("Draft", "Pending Approval")
DROPOFF_APPROVED_STATUSES = ("Received", "Received Adjusted")


def has_pending_returns(consignor):
	if not consignor:
		return False
	return bool(
		frappe.db.exists(
			"Consignor Return",
			{"consignor": consignor, "status": ("in", list(PENDING_RETURN_STATUSES))},
		)
	)


def assert_no_pending_returns(consignor):
	if has_pending_returns(consignor):
		frappe.throw(
			_("Cannot create or submit consignor stock drop-offs while consignor stock returns are pending approval."),
			frappe.ValidationError,
		)


# Ledger entry types, with the name shown on the portal ledger.
ACTIVITY_LABELS = {
	"Sale": "Sale",
	"Sale Return": "Sale return",
	"Payout": "Payout",
	"Store Credit": "Payout as store credit",
	"Fee": "Rent and fees",
	"Drop-off": "Consignor Stock Drop-off",
	"Return": "Consignor Stock Return",
	"Adjustment": "Adjustment",
	"Add": "Adjustment: added",
	"Lost": "Adjustment: lost",
	"Damage": "Adjustment: damaged",
	"Inventory Count": "Inventory count",
	"Transfer": "Transfer between outlets",
}


DAMAGED_PAID = "Damaged in store (paid)"
DAMAGED_NOT_PAID = "Damaged/defective (not paid)"


def get_activity_label(entry):
	"""The name shown on the portal, distinguishing paid damage from unpaid damage."""
	if entry.get("entry_type") == "Damage":
		remarks = entry.get("remarks") or ""
		if flt(entry.get("amount")) or (entry.get("reference_doctype") == "Consignor Adjustment" and remarks == DAMAGED_PAID):
			return _(DAMAGED_PAID)
		return _(DAMAGED_NOT_PAID)
	return ACTIVITY_LABELS.get(entry.get("entry_type"), entry.get("entry_type"))


def get_activity_link(entry, consignor=None):
	"""Portal page that shows what a ledger entry is about. Consignors have no Desk, so it is never a Desk address."""
	page, params = {
		"Consignor Dropoff": ("consignor-dropoff", {"name": entry.reference_name}),
		"Consignor Return": ("consignor-return", {"name": entry.reference_name}),
		"Consignor Adjustment": ("consignor-return", {"name": entry.reference_name}),
		"Consignor Payout": ("consignor-payout", {"name": entry.reference_name}),
		"Consignor Fee": ("consignor-fees", {"name": entry.reference_name}),
		"Consignor Product": ("consignor-transfer" if entry.get("entry_type") == "Transfer" else "consignor-adjustments", {"entry": entry.name}),
		"POS Invoice": ("consignor-sales", {"invoice": entry.reference_name}),
		"Consignor Product Sale": ("consignor-sales", {"invoice": entry.reference_name}),
		"Sales Invoice": ("consignor-sales", {"invoice": entry.reference_name}),
	}.get(entry.reference_doctype, (None, None))
	if not page or not entry.reference_name:
		return None
	if consignor:
		params["consignor"] = consignor
	return "/" + page + "?" + urlencode(params)


def reverse_balance_postings(doc, remarks, separate_types=False):
	"""Reverse the net amount a fee or payout actually posted, keeping both rows in the ledger.

	Historical documents inserted without submitting have no ledger rows and change no balance.
	The reversing rows bring each net amount to zero, so repeating the cancellation does nothing.
	"""
	# Serialize cancellations of the same document and changes to the same consignor.
	frappe.db.get_value(doc.doctype, doc.name, "name", for_update=True)
	if doc.get("consignor"):
		frappe.db.get_value("Store Consignor", doc.consignor, "name", for_update=True)
	# A locking read sees the latest committed rows, even if this transaction read earlier data.
	entries = frappe.db.get_values(
		"Consignor Ledger Entry",
		{"reference_doctype": doc.doctype, "reference_name": doc.name},
		["name", "consignor", "entry_type", "amount", "outlet", "consignor_rate"],
		as_dict=True,
		order_by="creation asc",
		for_update=True,
	) or []
	groups = {}
	for entry in entries:
		consignor = entry.consignor or doc.consignor
		key = (consignor, entry.entry_type if separate_types else None)
		group = groups.setdefault(key, {"first": entry, "amount": 0.0})
		group["amount"] += flt(entry.amount)

	reversed_rows = []
	for (consignor, _entry_type), group in groups.items():
		amount = flt(-group["amount"], 2)
		if not amount:
			continue
		first = group["first"]
		change_account_balance(consignor, amount)
		create_ledger_entry(
			consignor=consignor,
			entry_type=first.entry_type,
			amount=amount,
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=remarks(first.entry_type),
			posting_date=nowdate(),
			outlet=first.get("outlet"),
			consignor_rate=first.get("consignor_rate"),
		)
		reversed_rows.append({"consignor": consignor, "entry_type": first.entry_type, "amount": amount})
	return reversed_rows


def change_account_balance(consignor, amount):
	"""Change what the store owes a consignor."""
	balance = frappe.db.get_value("Store Consignor", consignor, "account_balance", for_update=True)
	frappe.db.set_value("Store Consignor", consignor, "account_balance", flt(flt(balance) + flt(amount), 2))


def create_ledger_entry(consignor, entry_type, qty=0, amount=0, reference_doctype=None, reference_name=None, remarks=None, posting_date=None, consignor_rate=None, outlet=None, original_invoice=None, discount=None):
	if entry_type not in ACTIVITY_LABELS:
		frappe.throw(f"Invalid ledger type: {entry_type}")
	doc = frappe.get_doc(
		{
			"doctype": "Consignor Ledger Entry",
			"naming_series": "CLE-.YYYY.-",
			"consignor": consignor,
			"posting_date": posting_date or nowdate(),
			"posting_time": nowtime(),
			"entry_type": entry_type,
			"qty": flt(qty),
			"amount": flt(amount),
			"consignor_rate": consignor_rate,
			"outlet": outlet,
			"original_invoice": original_invoice,
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"remarks": remarks,
		}
	)
	if discount:
		# List price, discount and who gave it, when the ledger has those fields.
		meta = getattr(doc, "meta", None)
		if meta is None and hasattr(frappe, "get_meta"):
			meta = frappe.get_meta("Consignor Ledger Entry")
		for field, value in discount.items():
			if meta is None or meta.has_field(field):
				doc.set(field, value)
	doc.insert(ignore_permissions=True)
	return doc.name


HISTORY_PREFIX = "HIST-"


def is_historical(doc):
	"""Drop-offs, returns and adjustments copied from the old system, or being copied now.

	Today's stock already includes them, so approving or cancelling one must not move stock."""
	return bool(frappe.flags.get("consignor_backfill")) or (doc.name or "").startswith(HISTORY_PREFIX)


def adjust_product_stock(product, qty_delta, is_sale=False):
	"""Increase or decrease qty_on_hand and quantity_in_stock.

	A sale goes through even when our count is too low, because the customer is holding the product.
	The product then shows a negative quantity until someone counts it."""
	if not product:
		return
	doc = frappe.get_doc("Consignor Product", product)
	if doc.has_variants:
		frappe.throw(_("{0} has variants. Choose one of its variants instead.").format(doc.product_name or product))
	new_qty = cint(doc.qty_on_hand or 0) + cint(qty_delta)
	if new_qty < 0 and cint(qty_delta) < 0 and not is_sale:
		frappe.throw(_("Stock for {0} cannot go below zero.").format(product))
	doc.db_set("qty_on_hand", new_qty, update_modified=False)
	doc.db_set("quantity_in_stock", new_qty, update_modified=False)


def apply_dropoff_stock(dropoff_doc):
	"""On staff approve: increase stock and write ledger."""
	if is_historical(dropoff_doc):
		return
	total_qty = 0
	total_amount = 0
	for row in dropoff_doc.get("items_section") or []:
		qty = cint(row.quantity or 0)
		if row.product and qty:
			adjust_product_stock(row.product, qty)
			total_qty += qty
			total_amount += flt(row.estimated_value or 0)
	create_ledger_entry(
		consignor=dropoff_doc.consignor,
		entry_type="Drop-off",
		qty=total_qty,
		amount=total_amount,
		reference_doctype="Consignor Dropoff",
		reference_name=dropoff_doc.name,
		remarks="Consignor Stock Drop-off approved",
		outlet=dropoff_doc.get("custom_target_warehouse"),
		posting_date=(dropoff_doc.dropoff_date.date() if hasattr(dropoff_doc.dropoff_date, "date") else dropoff_doc.dropoff_date),
	)


def reverse_dropoff_stock_if_needed(dropoff_doc, previous_status):
	"""If moving away from approved status, reverse once (best-effort)."""
	pass  # v1: only apply on first transition into approved


def apply_return_stock(return_doc):
	"""On approval: decrease stock and write ledger."""
	total_qty = 0
	for row in return_doc.get("items") or []:
		qty = cint(row.qty or 0)
		if row.product and qty:
			adjust_product_stock(row.product, -qty)
			total_qty += qty
	create_ledger_entry(
		consignor=return_doc.consignor,
		entry_type="Return",
		qty=-total_qty,
		amount=0,
		reference_doctype="Consignor Return",
		reference_name=return_doc.name,
		remarks="Consignor Stock Return approved",
		posting_date=return_doc.return_date,
	)


def reverse_portal_stock(doc):
	"""Reverse the portal quantities and ledger movement of a cancelled document."""
	if is_historical(doc):
		return
	remark = "Cancelled: " + doc.doctype + " " + doc.name
	if frappe.db.exists(
		"Consignor Ledger Entry",
		{"reference_doctype": doc.doctype, "reference_name": doc.name, "remarks": remark},
	):
		return
	entries = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"reference_doctype": doc.doctype, "reference_name": doc.name},
		fields=["entry_type", "qty", "amount"],
	)
	if not entries:
		return

	if doc.doctype == "Consignor Dropoff":
		lines = [(r.product, -cint(r.quantity)) for r in (doc.get("items_section") or []) if r.product]
	else:
		sign = -1 if doc.get("stock_change") == "Add" else 1
		lines = [(r.product_name, sign * cint(r.quantity)) for r in (doc.get("products") or []) if r.product_name]
	for product, delta in lines:
		if delta:
			adjust_product_stock(product, delta)

	create_ledger_entry(
		consignor=doc.consignor,
		entry_type=entries[0].entry_type,
		qty=-sum(flt(e.qty) for e in entries),
		amount=-sum(flt(e.amount) for e in entries),
		reference_doctype=doc.doctype,
		reference_name=doc.name,
		remarks=remark,
		outlet=doc.get("custom_target_warehouse") or doc.get("custom_source_warehouse"),
		posting_date=nowdate(),
	)
