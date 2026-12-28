# Copyright (c) 2026, Nardo and contributors
# POS Invoice integration: post consignment sales to the consignor ledger.

import frappe
from frappe.utils import flt, nowdate

from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.stock import adjust_product_stock, change_account_balance, create_ledger_entry


def get_consignor_product_for_item(item_code):
	"""Find the Consignor Product linked to this Item, if any."""
	# The custom field "item" on Consignor Product links to Item
	return frappe.db.get_value(
		"Consignor Product",
		# Any status: an edited product waits for approval again while it is still on sale.
		{"item": item_code},
		["name", "email_id", "consignor_rate", "variant_of", "product_sell_price", "sale_price"],
		as_dict=True,
		order_by="approval_status asc",  # Approved first, if several products share an Item
	)


def on_pos_invoice_submit(doc, method=None):
	"""When a POS Invoice is submitted, post sales of consignment items to the ledger."""
	if doc.docstatus != 1:
		return
	# Historical backfill writes its own single ledger entry per Lightspeed sale line.
	# Skip this hook for that process so the consignor is not credited twice and
	# current product stock is not reduced by historical sales.
	if frappe.flags.get("consignor_backfill") or doc.flags.get("skip_consignor_ledger"):
		return
	# Closing the till merges POS Invoices that were already posted one by one.
	if doc.get("is_consolidated"):
		return

	posting_date = doc.posting_date or nowdate()

	for item in doc.items:
		product = get_consignor_product_for_item(item.item_code)
		if not product:
			continue

		consignor = product.email_id
		if not consignor:
			continue

		# Calculate consignor's share
		# Use the item's actual sold amount: after any discount on the invoice, and without tax
		net_amount = item.get("net_amount")
		sold_amount = flt(item.amount if net_amount is None else net_amount)
		consignor_rate = get_consignor_rate(product)
		consignor_share = flt(sold_amount * consignor_rate / 100, 2)

		qty = flt(item.qty)

		# Create ledger entry for the sale
		create_ledger_entry(
			consignor=consignor,
			entry_type="Sale",
			qty=-qty,  # Negative because stock decreases
			amount=consignor_share,
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=f"Sale of {item.item_code} x {qty}",
			posting_date=posting_date,
			consignor_rate=consignor_rate,
			outlet=item.get("warehouse") or doc.get("set_warehouse"),
		)

		change_account_balance(consignor, consignor_share)

		# Decrease the consignor product stock
		adjust_product_stock(product.name, -qty)


def on_pos_invoice_cancel(doc, method=None):
	"""Reverse the ledger entries and stock of a cancelled invoice, once."""
	if doc.docstatus != 2:
		return
	# Backfill rollback removes its own ledger entries; do not reverse them a second time.
	if frappe.flags.get("consignor_backfill") or doc.flags.get("skip_consignor_ledger"):
		return

	entries = frappe.get_all(
		"Consignor Ledger Entry",
		# Sales Invoice entries were once saved with POS Invoice as their reference type.
		filters={"reference_doctype": ["in", ["POS Invoice", doc.doctype]], "reference_name": doc.name},
		fields=["consignor", "qty", "amount", "consignor_rate", "outlet", "remarks"],
	)
	# Nothing was posted (for example a consolidated invoice), or already reversed.
	if not entries or any((e.remarks or "").startswith("Cancelled:") for e in entries):
		return

	for entry in entries:
		create_ledger_entry(
			consignor=entry.consignor,
			entry_type="Sale",
			qty=-flt(entry.qty),
			amount=-flt(entry.amount),  # The amount credited, even if the rate changed since
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=f"Cancelled: {entry.remarks}",
			posting_date=nowdate(),
			consignor_rate=entry.consignor_rate,
			outlet=entry.get("outlet"),
		)
		change_account_balance(entry.consignor, -flt(entry.amount))

	for item in doc.items:
		product = get_consignor_product_for_item(item.item_code)
		if product and product.email_id:
			adjust_product_stock(product.name, flt(item.qty))


def on_sales_invoice_submit(doc, method=None):
	"""Also handle regular Sales Invoices (not just POS)."""
	on_pos_invoice_submit(doc, method)


def on_sales_invoice_cancel(doc, method=None):
	"""Also handle regular Sales Invoice cancellations."""
	on_pos_invoice_cancel(doc, method)
