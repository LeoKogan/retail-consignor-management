# Consignor Stock Differences: products whose consignor's stock record and Item stock don't agree.

import frappe
from frappe import _

from retail_consignor_management.consignment_dropoff import posting_enabled
from retail_consignor_management.permissions import is_consignment_manager
from retail_consignor_management.stock_check import find_differences


def execute(filters=None):
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can see this report."), frappe.PermissionError)
	columns = [
		{"label": _("SKU"), "fieldname": "product", "fieldtype": "Link", "options": "Consignor Product", "width": 150},
		{"label": _("Product"), "fieldname": "product_name", "fieldtype": "Data", "width": 220},
		{"label": _("Consignor"), "fieldname": "consignor", "fieldtype": "Link", "options": "Store Consignor", "width": 200},
		{"label": _("Item"), "fieldname": "item", "fieldtype": "Link", "options": "Item", "width": 150},
		{"label": _("Consignor's Record"), "fieldname": "consignor_stock", "fieldtype": "Int", "width": 150},
		{"label": _("Item Stock"), "fieldname": "item_stock", "fieldtype": "Int", "width": 110},
		{"label": _("Difference"), "fieldname": "difference", "fieldtype": "Int", "width": 100},
		{"label": _("Reason"), "fieldname": "reason", "fieldtype": "Data", "width": 240},
	]
	message = None if posting_enabled() else _("Turn on stock posting in Consignor Settings to compare the stock.")
	return columns, find_differences(consignor=(filters or {}).get("consignor")), message
