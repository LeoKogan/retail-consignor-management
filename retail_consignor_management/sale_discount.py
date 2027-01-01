"""Who gave a discount on a consignment sale, and the price the Consignor's share is paid on.

- A discount given by the store (at the till, on the invoice, a store promotion or pricing rule,
  an employee discount, a store markdown or an age discount) does not reduce the Consignor's
  share: the share is the rate times the full list price.
- A discount the Consignor sets on their own product is shared: the share is the rate times the
  discounted price. A further store discount on top of it does not reduce the share either.
- A discount whose source can't be told is treated as the default in Consignor Settings, which
  is the store unless staff choose otherwise.
"""

import frappe
from frappe.utils import flt

STORE = "Store"
CONSIGNOR = "Consignor"
BOTH = "Store and Consignor"
UNKNOWN = "Unknown"
SOURCES = (STORE, CONSIGNOR, BOTH, UNKNOWN)

UNKNOWN_SETTING = "unknown_discount_paid_on"
UNKNOWN_AS_CONSIGNOR = "Discounted price (as a Consignor discount)"  # the other option is "List price (as a store discount)"

MANUAL = "Manual"


def unknown_discount_is_store():
	"""Whether a discount of unknown source is treated as the store's (the default)."""
	try:
		value = frappe.db.get_single_value("Consignor Settings", UNKNOWN_SETTING)
	except Exception:
		value = None
	return value != UNKNOWN_AS_CONSIGNOR


def included_tax_rate(doc):
	"""Tax that is part of the price, which doesn't belong to the Consignor."""
	return sum(
		flt(tax.get("rate"))
		for tax in (doc.get("taxes") if doc else None) or []
		if tax.get("included_in_print_rate") and tax.get("charge_type") == "On Net Total"
	)


def consignor_offers_discount(product):
	"""Whether the product's current discount is one the Consignor set on their own product."""
	return bool(
		product
		and flt(product.get("discount_percent")) > 0
		and product.get("discount_tier_applied") == MANUAL
		and product.get("discount_offered_by") == CONSIGNOR
	)


def product_discount_source(product):
	"""Who discounted the product's price: Consignor, Store, or None when it isn't discounted."""
	if not product or flt(product.get("discount_percent")) <= 0:
		return None
	return CONSIGNOR if consignor_offers_discount(product) else STORE


def invoice_line_discount(doc, item, product, consignor_price=0):
	"""The discount of one invoice line: list price, discount, who gave it, and the price paid on.

	Returns a dict with unit list_price, discount (line total), discount_source, paid_unit_price
	and paid_amount (the line amount the share is worked out from, without included tax).
	consignor_price is the price the Consignor is paid on for the product's own discount."""
	qty = flt(item.get("qty"))
	pieces = abs(flt(item.get("stock_qty")) or qty)
	included = included_tax_rate(doc)
	net_amount = item.get("net_amount")
	sold = flt(item.get("amount") if net_amount is None else net_amount)
	sold_unit = abs(sold) / pieces if pieces else 0

	price_list_rate = flt(item.get("price_list_rate"))
	original = flt(product.get("original_price")) if product else 0
	sell = flt(product.get("product_sell_price")) if product else 0
	product_source = product_discount_source(product)
	# The list price before any discount: the price list, or the product's original price when
	# the product itself is discounted.
	list_unit = price_list_rate or sell or original
	pending = bool(product) and product.get("approval_status") not in (None, "", "Approved")
	if pending and flt(product.get("consignor_price")) > 0:
		# A price waiting for approval isn't on sale yet: the till still charges the approved price.
		approved = flt(product.get("consignor_price"))
		list_unit = price_list_rate or approved
		original = approved
	elif product_source and original > list_unit:
		list_unit = original
	if not list_unit:
		list_unit = sold_unit

	line_discount = pieces > 0 and price_list_rate > 0 and sold_unit < price_list_rate / (1 + included / 100) - 0.005
	product_discount = pieces > 0 and list_unit > (price_list_rate or list_unit) + 0.005

	sources = set()
	if product_discount or (product_source and not price_list_rate):
		sources.add(product_source or STORE)
	if line_discount or flt(item.get("discount_amount")) or flt(item.get("discount_percentage")):
		# A discount on the invoice line is given at the till or by the store's pricing rules.
		sources.add(STORE)
	discounted = pieces > 0 and sold_unit < list_unit / (1 + included / 100) - 0.005
	if discounted and not sources:
		sources.add(UNKNOWN)

	if UNKNOWN in sources:
		sources.discard(UNKNOWN)
		sources.add(STORE if unknown_discount_is_store() else CONSIGNOR)
		unknown = True
	else:
		unknown = False

	if not sources:
		source = ""
	elif len(sources) == 2:
		source = BOTH
	else:
		source = sources.pop()

	full = flt(list_unit * pieces / (1 + included / 100), 2)
	if CONSIGNOR in (source, BOTH) and source != STORE:
		# The Consignor's own discount is shared: paid on the Consignor's price, never below it.
		if unknown:
			# Treated as a Consignor discount by the setting: paid on what was sold.
			base = abs(sold)
		else:
			floor = flt(flt(consignor_price) * pieces / (1 + included / 100), 2) if consignor_price else abs(sold)
			base = max(abs(sold), floor)
	elif source == STORE:
		base = max(abs(sold), full)
	else:
		base = abs(sold)
	base = flt(base, 2)
	paid_amount = base if qty >= 0 else -base
	discount = flt(full - abs(sold), 2) if discounted else 0
	return frappe._dict(
		list_price=flt(list_unit, 2),
		discount=discount if qty >= 0 else -discount,
		discount_source=(UNKNOWN if unknown and source in (STORE, CONSIGNOR) else source),
		paid_amount=paid_amount,
		unknown_source=unknown,
		effective_source=source,
		sold_unit_price=flt(sold_unit * (1 + included / 100), 2),
		discount_percent=flt((1 - sold_unit * (1 + included / 100) / list_unit) * 100, 1) if discounted and list_unit else 0,
		rule=discount_rule_name(product) if source in (CONSIGNOR, BOTH) and not unknown else "",
	)


def discount_rule_name(product):
	"""How the product's discount is named: the tier, or a manual discount."""
	if not product:
		return ""
	tier = product.get("discount_tier_applied")
	if tier == MANUAL:
		return "manual discount"
	return tier or ""


def consignor_discount_note(info):
	"""The ledger note for a sale whose share is split on the Consignor's own discounted price."""
	if not info or info.get("effective_source") not in (CONSIGNOR, BOTH) or info.get("unknown_source"):
		return ""
	if not flt(info.get("discount")):
		return ""
	rule = f", {info.rule}" if info.get("rule") else ""
	note = (
		f"Consignor discount: list ${flt(info.list_price):.2f}, sold ${flt(info.sold_unit_price):.2f} "
		f"({flt(info.discount_percent):g}% off{rule}), share on discounted price"
	)
	if info.get("effective_source") == BOTH:
		note += "; a further store discount does not reduce the share"
	return note


def append_note(remarks, note):
	"""Add a note after the existing remark, keeping the invoice-line reference text."""
	if not note:
		return remarks
	return f"{remarks} | {note}" if remarks else note


def imported_sale_discount(sale, ledger_amount=None, ledger_rate=None):
	"""The discount of a past sale imported from External POS (a Consignor Product Sale).

	store_discount holds the discount on the line, and unit_price is the price actually sold.
	External POS doesn't say who gave it, so a discount is of unknown source."""
	qty = flt(sale.get("quantity"))
	unit = flt(sale.get("unit_price"))
	discount = flt(sale.get("store_discount"))
	sold = flt(qty * unit, 2)
	if discount > 0:
		sign = -1 if qty < 0 else 1
		list_total = flt(sold + sign * discount, 2)
		list_unit = flt(list_total / qty, 2) if qty else unit
		unknown = True
		source = STORE if unknown_discount_is_store() else CONSIGNOR
		paid_total = list_total if source == STORE else sold
	else:
		list_unit, discount, source, unknown, paid_total = unit, 0, "", False, sold
	return frappe._dict(
		list_price=flt(list_unit, 2),
		discount=flt(discount if discount > 0 else 0, 2) * (-1 if qty < 0 else 1),
		discount_source=(UNKNOWN if unknown else source),
		paid_amount=flt(paid_total, 2),
		unknown_source=unknown,
		sold_amount=sold,
	)


def ledger_values(info):
	"""The discount fields stored on a ledger entry."""
	if not info:
		return {}
	return {
		"list_price": flt(info.get("list_price"), 2),
		"discount_amount": flt(info.get("discount"), 2),
		"discount_source": info.get("discount_source") or "",
	}
