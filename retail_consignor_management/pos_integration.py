# Copyright (c) 2026, Nardo and contributors
# POS Invoice integration: post consignment sales to the consignor ledger.

import frappe
from frappe.utils import flt, nowdate

from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.pricing import PRICE_FIELDS, get_consignor_price
from retail_consignor_management.stock import adjust_product_stock, change_account_balance, create_ledger_entry


def get_consignor_product_for_item(item_code):
	"""Find the Consignor Product linked to this Item, if any."""
	# The custom field "item" on Consignor Product links to Item
	return frappe.db.get_value(
		"Consignor Product",
		# Any status: an edited product waits for approval again while it is still on sale.
		{"item": item_code},
		["name", "email_id", "consignor_rate", "variant_of", *PRICE_FIELDS],
		as_dict=True,
		order_by="approval_status asc",  # Approved first, if several products share an Item
	)


def get_sale_remark(item_code, qty):
	"""How the ledger names an invoice line. The sales report finds the recorded share by it."""
	return f"Sale return of {item_code} x {-qty}" if qty < 0 else f"Sale of {item_code} x {qty}"


def get_paid_amount(doc, item, product):
	"""The amount of an invoice line that the consignor is paid their share of, without tax.

	The store pays for its own discounts, on the product or at the till, so this is at least the
	consignor's price. A line sold for more counts in full."""
	net_amount = item.get("net_amount")
	sold = flt(item.amount if net_amount is None else net_amount)
	price = get_consignor_price(product)
	if not price:
		return sold
	# Taxes that are part of the price don't belong to the consignor.
	included = sum(
		flt(tax.get("rate"))
		for tax in doc.get("taxes") or []
		if tax.get("included_in_print_rate") and tax.get("charge_type") == "On Net Total"
	)
	pieces = flt(item.get("stock_qty")) or flt(item.qty)
	full = flt(price * abs(pieces) / (1 + included / 100), 2)
	return max(sold, full) if flt(item.qty) >= 0 else min(sold, -full)


def get_original_sale(doc, item):
	"""What the sale that this line returns gave: consignor, rate, and the share of one piece."""
	if not doc.get("return_against"):
		return None
	sales = []
	for entry in frappe.get_all(
		"Consignor Ledger Entry",
		filters={"entry_type": "Sale", "reference_doctype": doc.doctype, "reference_name": doc.return_against},
		fields=["consignor", "consignor_rate", "remarks", "qty", "amount"],
		limit_page_length=0,
	):
		if (entry.remarks or "").startswith(f"Sale of {item.item_code} x "):
			sales.append(entry)
	qty = -sum(flt(entry.qty) for entry in sales)
	if qty <= 0:
		return None
	return frappe._dict(
		consignor=sales[0].consignor,
		consignor_rate=sales[0].consignor_rate,
		share=sum(flt(entry.amount) for entry in sales) / qty,
	)


def is_history(doc):
	"""A past sale copied from another system. Its consignment lines are already in the ledger.

	is_backfilled_sale is a field that the Retail Store app adds to Sales Invoice."""
	return bool(
		frappe.flags.get("consignor_backfill") or doc.flags.get("skip_consignor_ledger") or doc.get("is_backfilled_sale")
	)


def on_pos_invoice_submit(doc, method=None):
	"""When a POS Invoice is submitted, post sales of consignment items to the ledger."""
	if doc.docstatus != 1:
		return
	# Historical backfill writes its own single ledger entry per past sale line.
	# Skip this hook for that process so the consignor is not credited twice and
	# current product stock is not reduced by historical sales.
	if is_history(doc):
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
		qty = flt(item.qty)
		# A customer's return has negative quantities and amounts. It takes back what the sale gave.
		original = get_original_sale(doc, item) if qty < 0 else None
		consignor_rate = get_consignor_rate(product)
		if original:
			consignor = original.consignor
			consignor_rate = flt(original.consignor_rate) or consignor_rate
			consignor_share = flt(original.share * qty, 2)
		else:
			consignor_share = flt(get_paid_amount(doc, item, product) * consignor_rate / 100, 2)

		# Create ledger entry for the sale
		create_ledger_entry(
			consignor=consignor,
			entry_type="Sale Return" if qty < 0 else "Sale",
			qty=-qty,  # Negative for a sale, because stock decreases
			amount=consignor_share,
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=get_sale_remark(item.item_code, qty),
			original_invoice=doc.get("return_against") if qty < 0 else None,
			posting_date=posting_date,
			consignor_rate=consignor_rate,
			outlet=item.get("warehouse") or doc.get("set_warehouse"),
		)

		change_account_balance(consignor, consignor_share)

		# Decrease the consignor product stock
		adjust_product_stock(product.name, -qty, is_sale=True)


def on_pos_invoice_cancel(doc, method=None):
	"""Reverse the ledger entries and stock of a cancelled invoice, once."""
	if doc.docstatus != 2:
		return
	# Backfill rollback removes its own ledger entries; do not reverse them a second time.
	if is_history(doc):
		return

	entries = frappe.get_all(
		"Consignor Ledger Entry",
		# Sales Invoice entries were once saved with POS Invoice as their reference type.
		filters={"reference_doctype": ["in", ["POS Invoice", doc.doctype]], "reference_name": doc.name},
		fields=["entry_type", "consignor", "qty", "amount", "consignor_rate", "outlet", "original_invoice", "remarks"],
	)
	# Nothing was posted (for example a consolidated invoice), or already reversed.
	if not entries or any((e.remarks or "").startswith("Cancelled:") for e in entries):
		return

	for entry in entries:
		create_ledger_entry(
			consignor=entry.consignor,
			entry_type=entry.entry_type or "Sale",
			original_invoice=entry.get("original_invoice"),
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
			adjust_product_stock(product.name, flt(item.qty), is_sale=True)


def on_sales_invoice_submit(doc, method=None):
	"""Also handle regular Sales Invoices (not just POS)."""
	on_pos_invoice_submit(doc, method)


def on_sales_invoice_cancel(doc, method=None):
	"""Also handle regular Sales Invoice cancellations."""
	on_pos_invoice_cancel(doc, method)
