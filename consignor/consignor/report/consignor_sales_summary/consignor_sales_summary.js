// Copyright (c) 2025, Consignor and contributors
// For license information, please see license.txt

frappe.query_reports["Consignor Sales Summary"] = {
	"filters": [
		{
			"fieldname": "from_date",
			"label": __("From Date"),
			"fieldtype": "Date",
			"default": frappe.datetime.add_months(frappe.datetime.get_today(), -12),
			"reqd": 0
		},
		{
			"fieldname": "to_date",
			"label": __("To Date"),
			"fieldtype": "Date",
			"default": frappe.datetime.get_today(),
			"reqd": 0
		},
		{
			"fieldname": "consignor",
			"label": __("Consignor"),
			"fieldtype": "Link",
			"options": "Store Consignor",
			"reqd": 0
		}
	]
};
