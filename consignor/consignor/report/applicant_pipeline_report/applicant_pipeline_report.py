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
			"fieldname": "email_id",
			"label": _("Email"),
			"fieldtype": "Link",
			"options": "Consignor Applicant",
			"width": 220
		},
		{
			"fieldname": "full_name",
			"label": _("Applicant Name"),
			"fieldtype": "Data",
			"width": 180
		},
		{
			"fieldname": "brand_name",
			"label": _("Brand Name"),
			"fieldtype": "Data",
			"width": 180
		},
		{
			"fieldname": "phone_number",
			"label": _("Phone"),
			"fieldtype": "Data",
			"width": 130
		},
		{
			"fieldname": "application_status",
			"label": _("Status"),
			"fieldtype": "Data",
			"width": 140
		},
		{
			"fieldname": "organization_terms",
			"label": _("Organization"),
			"fieldtype": "Data",
			"width": 130
		},
		{
			"fieldname": "consignor_rate",
			"label": _("Consignor Rate (%)"),
			"fieldtype": "Percent",
			"width": 140
		},
		{
			"fieldname": "applicant_rating",
			"label": _("Rating"),
			"fieldtype": "Rating",
			"width": 100
		},
		{
			"fieldname": "city",
			"label": _("City"),
			"fieldtype": "Data",
			"width": 120
		},
		{
			"fieldname": "creation",
			"label": _("Applied On"),
			"fieldtype": "Date",
			"width": 110
		}
	]


def get_data(filters):
	conditions = ""
	if filters:
		if filters.get("status"):
			conditions += f" AND ca.application_status = '{filters.get('status')}'"
		if filters.get("organization"):
			conditions += f" AND ca.organization_terms = '{filters.get('organization')}'"
		if filters.get("from_date"):
			conditions += f" AND ca.creation >= '{filters.get('from_date')}'"
		if filters.get("to_date"):
			conditions += f" AND ca.creation <= '{filters.get('to_date')}'"

	data = frappe.db.sql(f"""
		SELECT
			ca.email_id,
			CONCAT(ca.first_name, ' ', ca.last_name) as full_name,
			ca.brand_name,
			ca.phone_number,
			ca.application_status,
			ca.organization_terms,
			ca.consignor_rate,
			ca.applicant_rating,
			ca.city,
			DATE(ca.creation) as creation
		FROM `tabConsignor Applicant` ca
		WHERE 1=1 {conditions}
		ORDER BY
			CASE ca.application_status
				WHEN 'Received' THEN 1
				WHEN 'Replied' THEN 2
				WHEN 'Hold' THEN 3
				WHEN 'Accepted' THEN 4
				WHEN 'Contract Sent' THEN 5
				WHEN 'Contract Received' THEN 6
				WHEN 'Consignor Created' THEN 7
				WHEN 'Rejected' THEN 8
				WHEN 'Vendor Did Not Agree to conditions' THEN 9
				ELSE 10
			END,
			ca.creation DESC
	""", as_dict=True)

	return data


def get_chart(data):
	if not data:
		return None

	# Count by status
	status_count = {}
	for d in data:
		status = d.get("application_status") or "Unknown"
		if status not in status_count:
			status_count[status] = 0
		status_count[status] += 1

	# Define the pipeline order
	pipeline_order = [
		"Received",
		"Replied",
		"Hold",
		"Accepted",
		"Contract Sent",
		"Contract Received",
		"Consignor Created",
		"Rejected",
		"Vendor Did Not Agree to conditions"
	]

	labels = []
	values = []
	for status in pipeline_order:
		if status in status_count:
			labels.append(status)
			values.append(status_count[status])

	return {
		"data": {
			"labels": labels,
			"datasets": [
				{
					"name": _("Applications"),
					"values": values
				}
			]
		},
		"type": "bar",
		"colors": ["#7cd6fd"]
	}


def get_summary(data):
	total = len(data)
	received = sum(1 for d in data if d.get("application_status") == "Received")
	in_progress = sum(1 for d in data if d.get("application_status") in ["Replied", "Hold", "Accepted", "Contract Sent", "Contract Received"])
	converted = sum(1 for d in data if d.get("application_status") == "Consignor Created")
	rejected = sum(1 for d in data if d.get("application_status") in ["Rejected", "Vendor Did Not Agree to conditions"])

	conversion_rate = (converted / total * 100) if total > 0 else 0

	return [
		{
			"value": total,
			"indicator": "Blue",
			"label": _("Total Applications"),
			"datatype": "Int"
		},
		{
			"value": received,
			"indicator": "Orange",
			"label": _("New (Received)"),
			"datatype": "Int"
		},
		{
			"value": in_progress,
			"indicator": "Yellow",
			"label": _("In Progress"),
			"datatype": "Int"
		},
		{
			"value": converted,
			"indicator": "Green",
			"label": _("Converted"),
			"datatype": "Int"
		},
		{
			"value": f"{conversion_rate:.1f}%",
			"indicator": "Green" if conversion_rate > 50 else "Red",
			"label": _("Conversion Rate"),
			"datatype": "Data"
		}
	]
