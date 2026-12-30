# Copyright (c) 2026, Nardo and contributors
# Consignor Sales Summary: one line for each consignor, added up from the Consignor Sales report.

import frappe
from frappe import _
from frappe.utils import flt

from retail_consignor_management.permissions import is_manager
from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import (
	execute as get_sales,
)

CHART_CONSIGNORS = 10


def execute(filters=None):
	if not is_manager():
		frappe.throw(_("Only store managers can see the sales of every consignor."), frappe.PermissionError)
	data = summarise(get_sales(filters)[1])
	add_consignors(data)
	columns = [
		{"label": _("Consignor"), "fieldname": "consignor", "fieldtype": "Link", "options": "Store Consignor", "width": 220},
		{"label": _("Brand"), "fieldname": "brand_name", "fieldtype": "Data", "width": 180},
		{"label": _("Qty Sold"), "fieldname": "quantity", "fieldtype": "Int", "width": 90},
		{"label": _("Retail Amount"), "fieldname": "retail_amount", "fieldtype": "Currency", "width": 130},
		{"label": _("Consignor Share"), "fieldname": "consignor_share", "fieldtype": "Currency", "width": 140},
		{"label": _("Store Share"), "fieldname": "store_share", "fieldtype": "Currency", "width": 130},
		{"label": _("Balance Owed Today"), "fieldname": "account_balance", "fieldtype": "Currency", "width": 160},
	]
	return columns, data, None, get_chart(data)


def summarise(sales):
	totals = {}
	for sale in sales:
		row = totals.setdefault(
			sale.consignor, frappe._dict(consignor=sale.consignor, quantity=0, retail_amount=0, consignor_share=0)
		)
		row.quantity += flt(sale.quantity)
		row.retail_amount += flt(sale.retail_amount)
		row.consignor_share += flt(sale.consignor_share)
	for row in totals.values():
		row.retail_amount = flt(row.retail_amount, 2)
		row.consignor_share = flt(row.consignor_share, 2)
		row.store_share = flt(row.retail_amount - row.consignor_share, 2)
	return sorted(totals.values(), key=lambda row: -row.retail_amount)


def add_consignors(data):
	consignors = {
		c.name: c
		for c in frappe.get_all(
			"Store Consignor",
			filters={"name": ["in", [row.consignor for row in data]]},
			fields=["name", "brand_name", "account_balance"],
			limit_page_length=0,
		)
	} if data else {}
	for row in data:
		consignor = consignors.get(row.consignor) or frappe._dict()
		row.brand_name = consignor.brand_name
		row.account_balance = flt(consignor.account_balance, 2)


def get_chart(data):
	top = data[:CHART_CONSIGNORS]
	if not top:
		return None
	return {
		"data": {
			"labels": [row.brand_name or row.consignor or _("Unknown") for row in top],
			"datasets": [{"name": _("Retail Amount"), "values": [row.retail_amount for row in top]}],
		},
		"type": "bar",
	}
