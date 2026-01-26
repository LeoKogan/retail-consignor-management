// Copyright (c) 2025, Consignor and contributors
// For license information, please see license.txt

frappe.query_reports["Applicant Pipeline Report"] = {
	"filters": [
		{
			"fieldname": "status",
			"label": __("Application Status"),
			"fieldtype": "Select",
			"options": "\nReceived\nReplied\nRejected\nHold\nAccepted\nContract Sent\nContract Received\nVendor Did Not Agree to conditions\nConsignor Created",
			"reqd": 0
		},
		{
			"fieldname": "organization",
			"label": __("Organization"),
			"fieldtype": "Select",
			"options": "\nNo Organization\nAWCS",
			"reqd": 0
		},
		{
			"fieldname": "from_date",
			"label": __("From Date"),
			"fieldtype": "Date",
			"reqd": 0
		},
		{
			"fieldname": "to_date",
			"label": __("To Date"),
			"fieldtype": "Date",
			"default": frappe.datetime.get_today(),
			"reqd": 0
		}
	]
};
