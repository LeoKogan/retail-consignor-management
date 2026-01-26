// Copyright (c) 2025, Consignor and contributors
// For license information, please see license.txt

frappe.query_reports["Product Inventory Report"] = {
	"filters": [
		{
			"fieldname": "consignor",
			"label": __("Consignor"),
			"fieldtype": "Link",
			"options": "Store Consignor",
			"reqd": 0
		},
		{
			"fieldname": "brand",
			"label": __("Brand"),
			"fieldtype": "Link",
			"options": "Brand",
			"reqd": 0
		},
		{
			"fieldname": "status",
			"label": __("Product Status"),
			"fieldtype": "Select",
			"options": "\nNew Product\nSynced\nFailed\nto be Deleted",
			"reqd": 0
		},
		{
			"fieldname": "active_only",
			"label": __("Active Products Only"),
			"fieldtype": "Check",
			"default": 0
		}
	]
};
