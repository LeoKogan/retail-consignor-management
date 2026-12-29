# Copyright (c) 2026, Nardo and contributors
# Consignor Inventory: what each consignor has in the stores, and what it would sell for.

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.outlets import add_holdings, describe
from retail_consignor_management.permissions import is_staff
from retail_consignor_management.pricing import PRICE_FIELDS, get_consignor_price


def execute(filters=None):
	if not is_staff():
		frappe.throw(_("Only store staff can see the stock of every consignor."), frappe.PermissionError)
	filters = frappe._dict(filters or {})
	data = get_data(filters)
	columns = [
		{"label": _("SKU"), "fieldname": "product", "fieldtype": "Link", "options": "Consignor Product", "width": 150},
		{"label": _("Product"), "fieldname": "product_name", "fieldtype": "Data", "width": 220},
		{"label": _("Consignor"), "fieldname": "consignor", "fieldtype": "Link", "options": "Store Consignor", "width": 200},
		{"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link", "options": "Brand", "width": 150},
		{"label": _("Qty"), "fieldname": "quantity", "fieldtype": "Int", "width": 70},
		{"label": _("Where"), "fieldname": "outlets", "fieldtype": "Data", "width": 220},
		{"label": _("Price"), "fieldname": "price", "fieldtype": "Currency", "width": 100},
		{"label": _("Retail Value"), "fieldname": "retail_value", "fieldtype": "Currency", "width": 120},
		{"label": _("Consignor Share"), "fieldname": "consignor_share", "fieldtype": "Currency", "width": 130},
		{"label": _("Status"), "fieldname": "approval_status", "fieldtype": "Data", "width": 170},
	]
	summary = [
		{"label": _("Products"), "value": len(data), "datatype": "Int"},
		{"label": _("Qty"), "value": sum(row.quantity for row in data), "datatype": "Int"},
		{"label": _("Retail Value"), "value": flt(sum(row.retail_value for row in data), 2), "datatype": "Currency"},
	]
	return columns, data, None, None, summary


def get_data(filters):
	# The stock of a product with variants is on its variants.
	conditions = {"has_variants": 0}
	if filters.consignor:
		conditions["email_id"] = filters.consignor
	if filters.brand:
		conditions["brand"] = filters.brand
	products = frappe.get_all(
		"Consignor Product",
		filters=conditions,
		fields=["name", "product_name", "email_id", "brand", "variant_of", "consignor_rate", "qty_on_hand", *PRICE_FIELDS],
		order_by="email_id asc, product_name asc",
		limit_page_length=0,
	)
	rates = {}
	data = []
	for product in add_holdings(products):
		quantity = cint(product.held.get(filters.outlet)) if filters.outlet else cint(product.qty_on_hand)
		if not quantity and not cint(filters.include_empty):
			continue
		key = (product.email_id, product.variant_of, flt(product.consignor_rate))
		if key not in rates:
			rates[key] = flt(get_consignor_rate(product))
		price = flt(product.product_sell_price) or flt(product.sale_price)
		value = flt(quantity * price, 2)
		data.append(frappe._dict(
			product=product.name,
			product_name=product.product_name,
			consignor=product.email_id,
			brand=product.brand,
			quantity=quantity,
			outlets=", ".join(f"{line['label']}: {line['qty']}" for line in describe(product.held, product.qty_on_hand)),
			price=price,
			retail_value=value,
			# A discount that the store gives doesn't lower the consignor's share.
			consignor_share=flt(quantity * (get_consignor_price(product) or price) * rates[key] / 100, 2),
			approval_status=product.approval_status,
		))
	return data
