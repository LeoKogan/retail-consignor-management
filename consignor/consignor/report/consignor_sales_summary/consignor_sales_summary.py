# Copyright (c) 2025, Consignor and contributors
# For license information, please see license.txt

import frappe
from frappe import _


def execute(filters=None):
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart(data)
	return columns, data, None, chart


def get_columns():
	return [
		{
			"fieldname": "consignor_name",
			"label": _("Consignor Name"),
			"fieldtype": "Data",
			"width": 200
		},
		{
			"fieldname": "email_id",
			"label": _("Email"),
			"fieldtype": "Link",
			"options": "Store Consignor",
			"width": 200
		},
		{
			"fieldname": "total_sales",
			"label": _("Total Sales"),
			"fieldtype": "Currency",
			"width": 150
		},
		{
			"fieldname": "total_gst",
			"label": _("Total GST"),
			"fieldtype": "Currency",
			"width": 120
		},
		{
			"fieldname": "total_payment",
			"label": _("Total Payment to Consignor"),
			"fieldtype": "Currency",
			"width": 180
		},
		{
			"fieldname": "report_count",
			"label": _("Number of Reports"),
			"fieldtype": "Int",
			"width": 140
		},
		{
			"fieldname": "avg_consignment_rate",
			"label": _("Avg. Consignment Rate (%)"),
			"fieldtype": "Percent",
			"width": 160
		}
	]


def get_data(filters):
	conditions = ""
	if filters:
		if filters.get("from_date"):
			conditions += f" AND csr.report_date >= '{filters.get('from_date')}'"
		if filters.get("to_date"):
			conditions += f" AND csr.report_date <= '{filters.get('to_date')}'"
		if filters.get("consignor"):
			conditions += f" AND csr.email_id = '{filters.get('consignor')}'"

	data = frappe.db.sql(f"""
		SELECT
			csr.consignor_name,
			csr.email_id,
			SUM(csr.total_month_sales) as total_sales,
			SUM(csr.total_gst) as total_gst,
			SUM(csr.total_payment_to_artisan) as total_payment,
			COUNT(csr.name) as report_count,
			AVG(csr.consignment_rate) as avg_consignment_rate
		FROM `tabConsignor Sales Report` csr
		WHERE 1=1 {conditions}
		GROUP BY csr.email_id
		ORDER BY total_sales DESC
	""", as_dict=True)

	return data


def get_chart(data):
	if not data:
		return None

	labels = [d.get("consignor_name") or d.get("email_id") for d in data[:10]]
	values = [d.get("total_sales") or 0 for d in data[:10]]

	return {
		"data": {
			"labels": labels,
			"datasets": [
				{
					"name": _("Total Sales"),
					"values": values
				}
			]
		},
		"type": "bar",
		"colors": ["#5e64ff"]
	}
