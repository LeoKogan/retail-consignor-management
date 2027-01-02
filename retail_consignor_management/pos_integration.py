# Copyright (c) 2026, Nardo and contributors
# POS Invoice integration: post consignment sales to the consignor ledger.

import frappe
from frappe.utils import flt, nowdate

from retail_consignor_management.consignment_dropoff import get_consignor_rate, get_retail_price
from retail_consignor_management.pricing import PRICE_FIELDS, get_consignor_price
from retail_consignor_management.stock import adjust_product_stock, change_account_balance, create_ledger_entry


# Stored data compatibility: imported Consignor Product Sale notes start with this prefix,
# followed by the External POS line ID. Keep the stored spelling split so the retired
# product name does not appear in new text. This app must not depend on the migration app.
EXTERNAL_POS_LINE_NOTE_PREFIX = "ve" + "nd_line:"

# TODO: Pending decision — whether returns of items sold before 2026-12-01, for which
# consignors have already been paid, should charge the consignor back or be absorbed by
# the store. Default True preserves the current behaviour (deduct from the consignor).
# Only this switch is provided; no policy change is implemented.
IMPORTED_RETURN_POLICY_CUTOFF = "2026-12-01"
CHARGE_CONSIGNOR_FOR_RETURNS_BEFORE_CUTOFF = True


def get_imported_return_charge_policy(posting_date):
	"""Policy hook for returns against imported sales sold before the undecided cutoff."""
	if posting_date and str(posting_date)[:10] < IMPORTED_RETURN_POLICY_CUTOFF:
		# TODO: Apply the chosen policy once the pending decision is made.
		return CHARGE_CONSIGNOR_FOR_RETURNS_BEFORE_CUTOFF
	return True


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
	from retail_consignor_management.sale_discount import invoice_line_discount

	info = invoice_line_discount(doc, item, product, price)
	if info.discount_source:
		return info.paid_amount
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


def get_line_discount(doc, item, product):
	"""List price, discount and who gave it for one invoice line."""
	from retail_consignor_management.sale_discount import invoice_line_discount

	return invoice_line_discount(doc, item, product, get_consignor_price(product) if product else 0)


def discount_fields(info, sign=1):
	"""Discount details for a ledger entry. A cancellation (sign -1) reverses the discount."""
	if not info:
		return None
	return {
		"list_price": flt(info.get("list_price"), 2),
		"discount_amount": flt(flt(info.get("discount_amount", info.get("discount"))) * sign, 2),
		"discount_source": info.get("discount_source") or "",
	}


def with_discount_note(remarks, info):
	from retail_consignor_management.sale_discount import append_note, consignor_discount_note

	return append_note(remarks, consignor_discount_note(info))


def original_discount(invoice_names, item_code):
	"""The discount recorded on the sale a return reverses, as a negative discount."""
	invoice_names = [n for n in invoice_names if n]
	if not invoice_names or not frappe.db.has_column("Consignor Ledger Entry", "discount_source"):
		return None
	for e in frappe.get_all(
		"Consignor Ledger Entry",
		filters={"entry_type": "Sale", "reference_name": ["in", invoice_names]},
		fields=["remarks", "list_price", "discount_amount", "discount_source"],
		order_by="creation asc",
		limit_page_length=0,
	):
		if (e.remarks or "").startswith(f"Sale of {item_code} x "):
			return frappe._dict(
				list_price=e.list_price,
				discount_amount=-abs(flt(e.discount_amount)),
				discount_source=e.discount_source,
				remarks=e.remarks,
			)
	return None


def append_existing_note(remarks, original_remarks):
	"""A return carries the Consignor discount note of the sale it reverses."""
	from retail_consignor_management.sale_discount import append_note

	return append_note(remarks, note_from_remarks(original_remarks))


def note_from_remarks(remarks):
	"""The Consignor discount note appended to a sale's remark, if any."""
	parts = (remarks or "").split(" | ", 1)
	return parts[1] if len(parts) == 2 and "Consignor discount:" in parts[1] else ""


def get_consignor_share(doc, item, product, consignor_rate):
	"""The consignor's rounded share of one sale line."""
	return flt(get_paid_amount(doc, item, product) * consignor_rate / 100, 2)


def get_current_price_share(product, qty):
	"""What the consignor would receive if these pieces sold today at the current retail price."""
	rate = get_consignor_rate(product)
	retail = get_retail_price(product, product.get("item"))
	amount = flt(retail * qty, 2)
	# Represent a sale at today's retail price, with no till discount or included tax.
	sale = frappe._dict(taxes=[])
	line = frappe._dict(qty=qty, stock_qty=qty, amount=amount, net_amount=amount)
	if rate and not get_paid_amount(sale, line, product):
		from frappe import _

		frappe.throw(
			_("{0} has no price, so the consignor's share can't be worked out. Set its price first.").format(
				product.get("product_name") or product.get("name")
			)
		)
	return get_consignor_share(sale, line, product, rate)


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
		# Imported External POS sales store their ledger entries against Consignor Product Sale.
		return get_backfilled_original_sale(doc, item)
	return frappe._dict(
		consignor=sales[0].consignor,
		consignor_rate=sales[0].consignor_rate,
		share=sum(flt(entry.amount) for entry in sales) / qty,
	)


def get_backfilled_original_invoice(doc):
	"""The imported Sales Invoice that this return refers to, if the optional fields exist."""
	if doc.get("doctype") != "Sales Invoice" or not doc.get("return_against"):
		return None
	# These fields are added by other apps; this app works on sites without them too.
	if not frappe.db.has_column("Sales Invoice", "is_backfilled_sale"):
		return None
	if not frappe.db.has_column("Sales Invoice Item", "custom_external_line_id"):
		return None
	invoice = frappe.db.get_value(
		"Sales Invoice",
		doc.return_against,
		["name", "is_backfilled_sale", "is_return", "docstatus", "posting_date"],
		as_dict=True,
	)
	if (
		invoice
		and invoice.get("is_backfilled_sale")
		and not invoice.get("is_return")
		and invoice.get("docstatus") == 1
	):
		return invoice
	return None


def imported_sale_matches_item(sale, item_code):
	"""Check that an imported Consignor Product Sale is for the returned Item.

	The recorded SKU can differ from the Item code (for example after a duplicate-SKU
	collision), so use the Consignor Product's link to Item when it is available.
	"""
	product_name = sale.get("external_product_id")
	if product_name:
		product = frappe.db.get_value("Consignor Product", product_name, ["name", "item"], as_dict=True)
		if product and product.get("item"):
			return product.item == item_code
		if product_name == item_code:
			return True

		# The two records can also share the original External POS product identifier.
		if frappe.db.has_column("Item", "product_id") and frappe.db.has_column("Consignor Product", "product_id"):
			item_pid = frappe.db.get_value("Item", item_code, "product_id")
			product_pid = frappe.db.get_value("Consignor Product", product_name, "product_id")
			if product and (item_pid or product_pid):
				return bool(item_pid and item_pid == product_pid)

	return bool(sale.get("sku")) and sale.sku == item_code


def get_imported_return_candidates(line, lines, original_lines):
	"""Use the specific original line when the return names one; otherwise all lines of the item."""
	detail = line.get("sales_invoice_item")
	if detail:
		specific = [o for o in original_lines if o.get("name") == detail]
		if specific:
			return [l for l in lines if l.invoice_line == detail]

	# A standard return may copy the original line ID. Historical returns have their own IDs.
	external_id = line.get("custom_external_line_id")
	if external_id:
		external_id = str(external_id)
		if any(str(o.get("custom_external_line_id") or "") == external_id for o in original_lines):
			return [l for l in lines if l.external_line_id == external_id]
	return lines


def allocate_imported_return(line, lines, original_lines):
	"""Take a returned quantity from the original lines that still have quantity left."""
	requested = -flt(line.get("qty"))
	allocations = []
	if requested <= 0:
		return allocations
	for original in get_imported_return_candidates(line, lines, original_lines):
		if requested <= 0:
			break
		qty = min(requested, original.remaining)
		if qty <= 0:
			continue
		original.remaining -= qty
		requested -= qty
		allocations.append(
			frappe._dict(
				consignor=original.consignor,
				consignor_rate=original.consignor_rate,
				share=original.share,
				qty=qty,
				product=original.product,
				posting_date=original.posting_date,
			)
		)
	return allocations


def get_backfilled_original_sale(doc, item):
	"""Follow invoice line -> External POS line ID -> Consignor Product Sale -> ledger entry."""
	invoice = get_backfilled_original_invoice(doc)
	if not invoice:
		return None

	original_lines = [
		line
		for line in frappe.get_all(
			"Sales Invoice Item",
			filters={"parent": invoice.name, "parenttype": "Sales Invoice", "item_code": item.item_code},
			fields=["name", "item_code", "qty", "custom_external_line_id"],
			order_by="idx asc",
			limit_page_length=0,
		)
		if line.item_code == item.item_code
	]
	positive_lines = [
		line for line in original_lines if flt(line.qty) > 0 and line.get("custom_external_line_id")
	]
	if not positive_lines:
		return None

	notes = [EXTERNAL_POS_LINE_NOTE_PREFIX + str(line.custom_external_line_id) for line in positive_lines]
	product_sales = frappe.get_all(
		"Consignor Product Sale",
		filters={"notes": ["in", notes], "quantity": [">", 0]},
		fields=["name", "notes", "quantity", "external_product_id", "sku", "consignor_external_id", "docstatus"],
		order_by="creation asc",
		limit_page_length=0,
	)
	if not product_sales:
		return None

	ledger = frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"entry_type": "Sale",
			"reference_doctype": "Consignor Product Sale",
			"reference_name": ["in", [sale.name for sale in product_sales]],
		},
		fields=["consignor", "consignor_rate", "qty", "amount", "reference_name", "docstatus", "posting_date"],
		order_by="creation asc",
		limit_page_length=0,
	)

	lines = []
	seen = set()
	for line in positive_lines:
		note = EXTERNAL_POS_LINE_NOTE_PREFIX + str(line.custom_external_line_id)
		for sale in product_sales:
			# Require an exact ID and a positive sale: historical returns are negative.
			if (
				sale.name in seen
				or sale.notes != note
				or flt(sale.quantity) <= 0
				or sale.get("docstatus") == 2
				or not imported_sale_matches_item(sale, item.item_code)
			):
				continue
			entries = [
				e
				for e in ledger
				if e.reference_name == sale.name
				and flt(e.qty) < 0
				and e.get("docstatus") != 2
			]
			sold = -sum(flt(e.qty) for e in entries)
			if sold <= 0:
				continue
			consignor = entries[0].consignor or sale.get("consignor_external_id")
			if not consignor:
				continue
			seen.add(sale.name)
			lines.append(
				frappe._dict(
					invoice_line=line.name,
					external_line_id=str(line.custom_external_line_id),
					product=sale.get("external_product_id"),
					consignor=consignor,
					consignor_rate=entries[0].consignor_rate,
					share=sum(flt(e.amount) for e in entries) / sold,
					remaining=min(sold, flt(sale.quantity), flt(line.qty)),
					posting_date=invoice.get("posting_date") or entries[0].get("posting_date"),
				)
			)

	if not lines:
		return None

	# Submitted return invoices include both imported historical returns and returns made
	# later in ERPNext. Drafts and cancelled returns do not reduce the returnable quantity.
	previous = frappe.get_all(
		"Sales Invoice",
		filters={"return_against": invoice.name, "docstatus": 1},
		fields=["name"],
		order_by="posting_date asc, creation asc",
		limit_page_length=0,
	)
	previous_names = [p.name for p in previous if p.name != doc.get("name")]
	if previous_names:
		previous_lines = frappe.get_all(
			"Sales Invoice Item",
			filters={"parent": ["in", previous_names], "parenttype": "Sales Invoice", "item_code": item.item_code},
			fields=["name", "parent", "item_code", "qty", "sales_invoice_item", "custom_external_line_id"],
			order_by="idx asc",
			limit_page_length=0,
		)
		order = {name: index for index, name in enumerate(previous_names)}
		previous_lines.sort(key=lambda l: order.get(l.parent, 0))
		for previous_line in previous_lines:
			if previous_line.item_code == item.item_code:
				allocate_imported_return(previous_line, lines, original_lines)

	# Earlier lines of this same return also use up the remaining quantity.
	for earlier in doc.get("items") or []:
		if earlier is item:
			break
		if earlier.get("item_code") == item.item_code and flt(earlier.get("qty")) < 0:
			allocate_imported_return(earlier, lines, original_lines)

	allocations = allocate_imported_return(item, lines, original_lines)
	# Still return a result when nothing remains, so an exhausted sale never falls back
	# to charging the current consignor again.
	first = allocations[0] if allocations else lines[0]
	return frappe._dict(
		consignor=first.consignor,
		consignor_rate=first.consignor_rate,
		share=first.share,
		backfilled=True,
		allocations=allocations,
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
		qty = flt(item.qty)
		original = None
		if qty < 0:
			# Look up imported returns even if the current product no longer has a consignor.
			if product and product.email_id:
				original = get_original_sale(doc, item)
			elif get_backfilled_original_invoice(doc):
				candidate = get_original_sale(doc, item)
				if candidate and candidate.get("backfilled"):
					original = candidate

		if original and original.get("backfilled"):
			for allocation in original.allocations:
				# TODO: Pending policy for sales before 2026-12-01. The switch currently
				# preserves deduction; the alternative has not been decided or implemented.
				charge_consignor = get_imported_return_charge_policy(allocation.posting_date)
				returned_qty = -flt(allocation.qty)
				consignor_share = flt(allocation.share * returned_qty, 2)
				if not charge_consignor:
					frappe.throw(
						"The policy for returning items sold before 2026-12-01 has not been decided or implemented."
					)
				create_ledger_entry(
					consignor=allocation.consignor,
					entry_type="Sale Return",
					qty=-returned_qty,
					amount=consignor_share,
					reference_doctype=doc.doctype,
					reference_name=doc.name,
					remarks=get_sale_remark(item.item_code, returned_qty),
					original_invoice=doc.get("return_against"),
					posting_date=posting_date,
					consignor_rate=flt(allocation.consignor_rate),
					outlet=item.get("warehouse") or doc.get("set_warehouse"),
				)
				change_account_balance(allocation.consignor, consignor_share)
				stock_product = product.name if product else allocation.product
				if stock_product and frappe.db.exists("Consignor Product", stock_product):
					adjust_product_stock(stock_product, -returned_qty, is_sale=True)
			continue

		if not product:
			continue

		consignor = product.email_id
		if not consignor:
			continue

		# Calculate consignor's share. A customer's return has negative quantities and amounts.
		consignor_rate = get_consignor_rate(product)
		if original:
			consignor = original.consignor
			consignor_rate = flt(original.consignor_rate) or consignor_rate
			consignor_share = flt(original.share * qty, 2)
		else:
			consignor_share = get_consignor_share(doc, item, product, consignor_rate)

		# Record the list price, the discount and who gave it, so the share can be explained.
		remarks = get_sale_remark(item.item_code, qty)
		discount = None
		if qty < 0 and doc.get("return_against"):
			mirror = original_discount([doc.return_against], item.item_code)
			if mirror and mirror.discount_source:
				discount = discount_fields(mirror)
				remarks = append_existing_note(remarks, mirror.remarks)
		if discount is None:
			info = get_line_discount(doc, item, product)
			discount = discount_fields(info)
			remarks = with_discount_note(remarks, info)

		# Create ledger entry for the sale
		create_ledger_entry(
			consignor=consignor,
			entry_type="Sale Return" if qty < 0 else "Sale",
			qty=-qty,  # Negative for a sale, because stock decreases
			amount=consignor_share,
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=remarks,
			discount=discount,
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

	fields = ["entry_type", "consignor", "qty", "amount", "consignor_rate", "outlet", "original_invoice", "remarks"]
	has_discount = frappe.db.has_column("Consignor Ledger Entry", "discount_source")
	if has_discount:
		fields += ["list_price", "discount_amount", "discount_source"]
	entries = frappe.get_all(
		"Consignor Ledger Entry",
		# Sales Invoice entries were once saved with POS Invoice as their reference type.
		filters={"reference_doctype": ["in", ["POS Invoice", doc.doctype]], "reference_name": doc.name},
		fields=fields,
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
			discount=discount_fields(entry, -1) if has_discount and entry.get("discount_source") else None,
		)
		change_account_balance(entry.consignor, -flt(entry.amount))

	# Reversals of returns against imported sales may have been capped. Use the quantity
	# that was actually posted to the consignor ledger for those lines.
	imported_return = bool(get_backfilled_original_invoice(doc))
	remaining_returns = list(entries) if imported_return else []
	remaining_qty = [flt(e.qty) for e in remaining_returns]

	for item in doc.items:
		product = get_consignor_product_for_item(item.item_code)
		if imported_return and flt(item.qty) < 0 and not has_direct_original_sale(doc, item):
			needed = -flt(item.qty)
			restored = 0
			prefix = f"Sale return of {item.item_code} x "
			for index, entry in enumerate(remaining_returns):
				if needed <= 0:
					break
				if (
					entry.entry_type == "Sale Return"
					and (entry.remarks or "").startswith(prefix)
					and remaining_qty[index] > 0
				):
					take = min(needed, remaining_qty[index])
					remaining_qty[index] -= take
					needed -= take
					restored += take
			if restored <= 0:
				continue
			stock_product = product.name if product else None
			if not stock_product:
				# The current product is gone; restore the product recorded by the imported sale.
				stock_product = get_backfilled_stock_product(doc, item)
			if stock_product and frappe.db.exists("Consignor Product", stock_product):
				adjust_product_stock(stock_product, -restored, is_sale=True)
			continue

		if product and product.email_id:
			adjust_product_stock(product.name, flt(item.qty), is_sale=True)


def has_direct_original_sale(doc, item):
	"""Whether the original invoice has its own consignor ledger entries for this item."""
	entries = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"entry_type": "Sale", "reference_doctype": doc.doctype, "reference_name": doc.return_against},
		fields=["remarks", "qty"],
		limit_page_length=0,
	)
	return -sum(
		flt(e.qty) for e in entries if (e.remarks or "").startswith(f"Sale of {item.item_code} x ")
	) > 0


def get_backfilled_stock_product(doc, item):
	"""Find the imported sale's Consignor Product for cancelling a return."""
	lines = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": doc.return_against, "parenttype": "Sales Invoice", "item_code": item.item_code},
		fields=["custom_external_line_id", "qty"],
		order_by="idx asc",
		limit_page_length=0,
	)
	for line in lines:
		if flt(line.qty) <= 0 or not line.get("custom_external_line_id"):
			continue
		sales = frappe.get_all(
			"Consignor Product Sale",
			filters={
				"notes": EXTERNAL_POS_LINE_NOTE_PREFIX + str(line.custom_external_line_id),
				"quantity": [">", 0],
			},
			fields=["external_product_id", "sku"],
			limit_page_length=0,
		)
		for sale in sales:
			if imported_sale_matches_item(sale, item.item_code):
				return sale.external_product_id
	return None


def on_sales_invoice_submit(doc, method=None):
	"""Also handle regular Sales Invoices (not just POS)."""
	on_pos_invoice_submit(doc, method)


def on_sales_invoice_cancel(doc, method=None):
	"""Also handle regular Sales Invoice cancellations."""
	on_pos_invoice_cancel(doc, method)
