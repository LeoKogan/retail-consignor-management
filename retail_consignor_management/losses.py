"""Lost, damaged and missing products: the store pays the consignor, as if they were sold.

The amount is the consignor's share of the price they are paid on, as if it were sold today. It goes in the consignor's ledger, where it
is the store's loss, and on the account balance.
"""

import frappe
from frappe import _
from frappe.utils import flt

from retail_consignor_management.consignment_dropoff import get_consignor_rate, get_paid_price

LOSS_TYPES = ("Lost", "Damage", "Inventory Count")


def get_loss_value(product, rate=None):
	"""What the store owes the consignor for one lost piece."""
	rate = get_consignor_rate(product) if rate is None else rate
	return flt(get_paid_price(product, product.get("item")) * rate / 100, 2)


def get_loss_amount(product, qty):
	rate = get_consignor_rate(product)
	value = get_loss_value(product, rate)
	if not value and rate:
		frappe.throw(
			_("{0} has no price, so the consignor's share can't be worked out. Set its price first.").format(
				product.product_name or product.name
			)
		)
	return flt(value * qty, 2)


def get_found_amount(product, qty):
	"""Take back what was paid for a product that turns up again: a negative amount."""
	paid = [
		row
		for row in frappe.get_all(
			"Consignor Ledger Entry",
			filters={
				"reference_doctype": "Consignor Product",
				"reference_name": product.name,
				"consignor": product.email_id,
				"entry_type": ["in", LOSS_TYPES],
			},
			fields=["qty", "amount"],
			limit_page_length=0,
		)
		if flt(row.amount)
	]
	missing = -sum(flt(row.qty) for row in paid)
	if qty > missing:
		frappe.throw(
			_("The store paid for {0} lost or damaged pieces of {1}, so {2} can't be found again. Use Correct the quantity for the rest.").format(
				int(max(missing, 0)), product.product_name or product.name, qty
			)
		)
	total = flt(sum(flt(row.amount) for row in paid), 2)
	return -(total if qty == missing else flt(total * qty / missing, 2))
