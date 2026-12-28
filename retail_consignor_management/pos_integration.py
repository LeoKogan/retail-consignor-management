# Copyright (c) 2026, Nardo and contributors
# POS Invoice integration: post consignment sales to the consignor ledger.

import frappe
from frappe.utils import flt, nowdate

from retail_consignor_management.stock import create_ledger_entry, adjust_product_stock


def get_consignor_product_for_item(item_code):
	"""Find the Consignor Product linked to this Item, if any."""
	# The custom field "item" on Consignor Product links to Item
	return frappe.db.get_value(
		"Consignor Product",
		{"item": item_code, "approval_status": "Approved"},
		["name", "email_id", "consignor_rate", "product_sell_price", "sale_price"],
		as_dict=True,
	)


def on_pos_invoice_submit(doc, method=None):
	"""When a POS Invoice is submitted, post sales of consignment items to the ledger."""
	if doc.docstatus != 1:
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
		# Use the item's actual sold amount (after any discount)
		sold_amount = flt(item.amount)
		consignor_rate = flt(product.consignor_rate) or 50.0
		consignor_share = flt(sold_amount * consignor_rate / 100, 2)

		qty = flt(item.qty)

		# Create ledger entry for the sale
		create_ledger_entry(
			consignor=consignor,
			entry_type="Sale",
			qty=-qty,  # Negative because stock decreases
			amount=consignor_share,
			reference_doctype="POS Invoice",
			reference_name=doc.name,
			remarks=f"Sale of {item.item_code} x {qty}",
			posting_date=posting_date,
		)

		# Decrease the consignor product stock
		adjust_product_stock(product.name, -qty)


def on_pos_invoice_cancel(doc, method=None):
	"""Reverse ledger entries when a POS Invoice is cancelled."""
	if doc.docstatus != 2:
		return

	posting_date = nowdate()

	for item in doc.items:
		product = get_consignor_product_for_item(item.item_code)
		if not product:
			continue

		consignor = product.email_id
		if not consignor:
			continue

		# Check if we already reversed this
		existing_reversal = frappe.db.exists(
			"Consignor Ledger Entry",
			{
				"reference_doctype": "POS Invoice",
				"reference_name": doc.name,
				"remarks": ("like", "Cancelled:%"),
			},
		)
		if existing_reversal:
			continue

		# Calculate the original consignor share to reverse
		sold_amount = flt(item.amount)
		consignor_rate = flt(product.consignor_rate) or 50.0
		consignor_share = flt(sold_amount * consignor_rate / 100, 2)

		qty = flt(item.qty)

		# Create reversal ledger entry
		create_ledger_entry(
			consignor=consignor,
			entry_type="Return",  # Use Return for cancelled sales
			qty=qty,  # Positive because stock increases back
			amount=-consignor_share,  # Negative to reverse the credit
			reference_doctype="POS Invoice",
			reference_name=doc.name,
			remarks=f"Cancelled: Sale of {item.item_code} x {qty}",
			posting_date=posting_date,
		)

		# Restore the consignor product stock
		adjust_product_stock(product.name, qty)


def on_sales_invoice_submit(doc, method=None):
	"""Also handle regular Sales Invoices (not just POS)."""
	on_pos_invoice_submit(doc, method)


def on_sales_invoice_cancel(doc, method=None):
	"""Also handle regular Sales Invoice cancellations."""
	on_pos_invoice_cancel(doc, method)
