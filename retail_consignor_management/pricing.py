# Copyright (c) 2026, Nardo and contributors
"""Manual prices on Consignor Products, and the ERPNext Item Price the POS charges."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today

MANUAL = "Manual"
# What get_consignor_price needs to know about a product
PRICE_FIELDS = (
	"consignor_price",
	"approval_status",
	"product_sell_price",
	"sale_price",
	"original_price",
	"discount_percent",
	"discount_tier_applied",
	"discount_offered_by",
)


def get_manual_price(product):
	"""The manual price in force today, or None. The expiry date is the last day it applies."""
	if not product.get("use_manual_pricing"):
		return None
	expiry = product.get("manual_discount_expiry")
	if expiry and getdate(expiry) < getdate(today()):
		return None
	if flt(product.get("manual_price_override")) > 0:
		return flt(product.manual_price_override, 2)
	discount = flt(product.get("manual_discount_percent"))
	if discount > 0:
		return flt(flt(product.original_price) * (1 - discount / 100), 2)
	return None


def apply_manual_price(product):
	"""Set the current price from the manual price, or go back to the original price once it ends."""
	if not 0 <= flt(product.get("manual_discount_percent")) <= 100:
		frappe.throw(_("Manual Discount % must be between 0 and 100."))
	if flt(product.get("manual_price_override")) < 0:
		frappe.throw(_("Manual Sale Price can't be negative."))
	price, original = get_manual_price(product), flt(product.original_price)
	if price is not None:
		product.product_sell_price = price
		product.discount_percent = max(0, flt((1 - price / original) * 100, 2)) if original else 0
		product.discount_tier_applied = MANUAL
	elif product.get("discount_tier_applied") == MANUAL:
		# The daily job applies the tier for the product's age again, if tiers are on.
		product.product_sell_price = original
		product.discount_percent = 0
		product.discount_tier_applied = None


def get_consignor_price(product):
	"""The price the consignor is paid their share of, or 0 if it isn't known.

	A discount that the store gives is the store's cost, so the consignor is still paid on the full
	price. A discount that the consignor offers lowers it.
	A product that waits for approval keeps the price that was approved last: the till still sells
	it at the old price, so a new price must not count yet."""
	if flt(product.get("consignor_price")) > 0:
		return flt(product.consignor_price, 2)
	return work_out_consignor_price(product) if product.get("approval_status") == "Approved" else 0


def work_out_consignor_price(product):
	price = flt(product.get("product_sell_price")) or flt(product.get("sale_price"))
	own_discount = product.get("discount_tier_applied") == MANUAL and product.get("discount_offered_by") == "Consignor"
	if flt(product.get("discount_percent")) > 0 and not own_discount:
		price = max(price, flt(product.get("original_price")))
	return flt(price, 2)


def set_consignor_price(product):
	"""Remember the price when it is approved."""
	if product.approval_status == "Approved":
		product.consignor_price = work_out_consignor_price(product)
	elif not flt(product.get("consignor_price")):
		before = product.get_doc_before_save()
		if before and before.approval_status == "Approved":
			product.consignor_price = work_out_consignor_price(before)


def get_price_list():
	return frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value(
		"Price List", {"selling": 1, "enabled": 1}, "name"
	)


def sync_item_price(item_code, price):
	"""Make the default selling Item Price match. Prices for one customer are left alone."""
	price_list, price = get_price_list(), flt(price, 2)
	if not (item_code and price_list and price > 0):
		return
	if frappe.db.get_value("Item", item_code, "has_variants"):
		return  # only the variants of a template have prices
	names = frappe.get_all(
		"Item Price",
		filters={"item_code": item_code, "price_list": price_list, "customer": ["is", "not set"]},
		order_by="valid_from desc, creation desc",
		pluck="name",
	)
	if not names:
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": price_list,
				"price_list_rate": price,
			}
		).insert(ignore_permissions=True)
		return
	item_price = frappe.get_doc("Item Price", names[0])
	if flt(item_price.price_list_rate, 2) != price:
		item_price.price_list_rate = price
		item_price.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def add_missing_item_prices(preview=0):
	"""Give the Items of approved products a selling price where they have none, or the till can't sell them.

	For products that were copied from another system. Existing prices are left alone."""
	frappe.only_for(["System Manager", "Consignor Manager"])
	price_list = get_price_list()
	if not price_list:
		frappe.throw(_("Choose a default Price List in Selling Settings first."))
	priced = set(
		frappe.get_all(
			"Item Price",
			filters={"price_list": price_list, "customer": ["is", "not set"]},
			pluck="item_code",
			limit_page_length=0,
		)
	)
	added, without_price = 0, []
	for product in frappe.get_all(
		"Consignor Product",
		filters={"approval_status": "Approved", "has_variants": 0, "item": ["is", "set"]},
		fields=["name", "item", "product_sell_price", "sale_price"],
		limit_page_length=0,
	):
		if product.item in priced:
			continue
		price = flt(product.product_sell_price) or flt(product.sale_price)
		if price <= 0:
			without_price.append(product.name)
			continue
		if not int(preview):
			sync_item_price(product.item, price)
		priced.add(product.item)
		added += 1
	return {"added": added, "without_price": without_price}


def end_expired_manual_prices():
	"""Daily: put products whose manual price has ended back on their original price."""
	for name in frappe.get_all(
		"Consignor Product",
		filters={
			"use_manual_pricing": 1,
			"discount_tier_applied": MANUAL,
			"manual_discount_expiry": ["<", today()],
		},
		pluck="name",
	):
		try:
			frappe.get_doc("Consignor Product", name).save(ignore_permissions=True)
		except Exception:
			frappe.log_error(
				title=f"Ending the manual price failed for {name}", message=frappe.get_traceback()
			)
