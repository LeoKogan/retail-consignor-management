# Copyright (c) 2025, Consignor and contributors
# For license information, please see license.txt

import frappe
from frappe import _


def execute(filters=None):
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart(data)
	summary = get_summary(data)
	return columns, data, None, chart, summary


def get_columns():
	return [
		{
			"fieldname": "product_sku",
			"label": _("Product SKU"),
			"fieldtype": "Link",
			"options": "Consignor Product",
			"width": 150
		},
		{
			"fieldname": "product_name",
			"label": _("Product Name"),
			"fieldtype": "Data",
			"width": 200
		},
		{
			"fieldname": "brand",
			"label": _("Brand"),
			"fieldtype": "Link",
			"options": "Brand",
			"width": 150
		},
		{
			"fieldname": "email_id",
			"label": _("Consignor"),
			"fieldtype": "Link",
			"options": "Store Consignor",
			"width": 180
		},
		{
			"fieldname": "product_sell_price",
			"label": _("Sell Price"),
			"fieldtype": "Currency",
			"width": 120
		},
		{
			"fieldname": "quantity_in_stock",
			"label": _("Qty in Stock"),
			"fieldtype": "Int",
			"width": 100
		},
		{
			"fieldname": "stock_value",
			"label": _("Stock Value"),
			"fieldtype": "Currency",
			"width": 130
		},
		{
			"fieldname": "product_latest_state",
			"label": _("Status"),
			"fieldtype": "Data",
			"width": 100
		},
		{
			"fieldname": "active",
			"label": _("Active"),
			"fieldtype": "Check",
			"width": 80
		}
	]


def get_data(filters):
	conditions = ""
	if filters:
		if filters.get("consignor"):
			conditions += f" AND cp.email_id = '{filters.get('consignor')}'"
		if filters.get("brand"):
			conditions += f" AND cp.brand = '{filters.get('brand')}'"
		if filters.get("status"):
			conditions += f" AND cp.product_latest_state = '{filters.get('status')}'"
		if filters.get("active_only"):
			conditions += " AND cp.active = 1"

	data = frappe.db.sql(f"""
		SELECT
			cp.product_sku,
			cp.product_name,
			cp.brand,
			cp.email_id,
			cp.product_sell_price,
			cp.quantity_in_stock,
			(cp.product_sell_price * cp.quantity_in_stock) as stock_value,
			cp.product_latest_state,
			cp.active
		FROM `tabConsignor Product` cp
		WHERE 1=1 {conditions}
		ORDER BY cp.email_id, cp.product_name
	""", as_dict=True)

	return data


def get_chart(data):
	if not data:
		return None

	# Group by consignor
	consignor_stock = {}
	for d in data:
		consignor = d.get("email_id") or "Unknown"
		if consignor not in consignor_stock:
			consignor_stock[consignor] = 0
		consignor_stock[consignor] += d.get("quantity_in_stock") or 0

	# Get top 10 consignors by stock
	sorted_consignors = sorted(consignor_stock.items(), key=lambda x: x[1], reverse=True)[:10]
	labels = [c[0] for c in sorted_consignors]
	values = [c[1] for c in sorted_consignors]

	return {
		"data": {
			"labels": labels,
			"datasets": [
				{
					"name": _("Stock Quantity"),
					"values": values
				}
			]
		},
		"type": "bar",
		"colors": ["#ff5858"]
	}


def get_summary(data):
	total_products = len(data)
	total_quantity = sum(d.get("quantity_in_stock") or 0 for d in data)
	total_value = sum(d.get("stock_value") or 0 for d in data)
	active_products = sum(1 for d in data if d.get("active"))

	return [
		{
			"value": total_products,
			"indicator": "Blue",
			"label": _("Total Products"),
			"datatype": "Int"
		},
		{
			"value": total_quantity,
			"indicator": "Green",
			"label": _("Total Quantity"),
			"datatype": "Int"
		},
		{
			"value": total_value,
			"indicator": "Orange",
			"label": _("Total Stock Value"),
			"datatype": "Currency"
		},
		{
			"value": active_products,
			"indicator": "Green",
			"label": _("Active Products"),
			"datatype": "Int"
		}
	]
