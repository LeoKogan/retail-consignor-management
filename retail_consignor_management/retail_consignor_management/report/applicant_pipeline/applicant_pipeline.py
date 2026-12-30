# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _


def execute(filters=None):
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart(data)
	report_summary = get_report_summary(data)
	return columns, data, None, chart, report_summary


def get_columns():
	return [
		{
			"fieldname": "name",
			"label": _("Application ID"),
			"fieldtype": "Link",
			"options": "Consignor Applicant",
			"width": 150,
		},
		{
			"fieldname": "brand_name",
			"label": _("Brand Name"),
			"fieldtype": "Data",
			"width": 150,
		},
		{
			"fieldname": "first_name",
			"label": _("Contact"),
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"fieldname": "email_id",
			"label": _("Email"),
			"fieldtype": "Data",
			"width": 180,
		},
		{
			"fieldname": "application_status",
			"label": _("Status"),
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"fieldname": "creation",
			"label": _("Applied On"),
			"fieldtype": "Date",
			"width": 100,
		},
		{
			"fieldname": "province",
			"label": _("Province"),
			"fieldtype": "Data",
			"width": 100,
		},
		{
			"fieldname": "consignor_id",
			"label": _("Consignor"),
			"fieldtype": "Link",
			"options": "Store Consignor",
			"width": 150,
		},
	]


def get_data(filters):
	conditions = []
	values = {}

	if filters.get("status"):
		conditions.append("application_status = %(status)s")
		values["status"] = filters.get("status")

	if filters.get("from_date"):
		conditions.append("creation >= %(from_date)s")
		values["from_date"] = filters.get("from_date")

	if filters.get("to_date"):
		conditions.append("creation <= %(to_date)s")
		values["to_date"] = filters.get("to_date")

	if filters.get("province"):
		conditions.append("province = %(province)s")
		values["province"] = filters.get("province")

	where_clause = " AND ".join(conditions) if conditions else "1=1"

	return frappe.db.sql(
		f"""
		SELECT
			name,
			brand_name,
			first_name,
			last_name,
			email_id,
			application_status,
			creation,
			province,
			consignor_id
		FROM `tabConsignor Applicant`
		WHERE {where_clause}
		ORDER BY creation DESC
		""",
		values,
		as_dict=True,
	)


def get_chart(data):
	status_counts = {}
	for row in data:
		status = row.get("application_status") or "Unknown"
		status_counts[status] = status_counts.get(status, 0) + 1

	return {
		"data": {
			"labels": list(status_counts.keys()),
			"datasets": [{"values": list(status_counts.values())}],
		},
		"type": "donut",
		"colors": ["#2490EF", "#29CD42", "#FF6B6B", "#7B68EE", "#FFA500"],
	}


def get_report_summary(data):
	total = len(data)
	received = sum(1 for d in data if d.get("application_status") == "Received")
	terms_shared = sum(1 for d in data if d.get("application_status") == "Terms Shared")
	accepted = sum(1 for d in data if d.get("application_status") in ("Accepted", "Consignor Created"))
	rejected = sum(1 for d in data if d.get("application_status") == "Rejected")
	conversion_rate = (accepted / total * 100) if total > 0 else 0

	return [
		{"value": total, "label": _("Total Applications"), "datatype": "Int"},
		{"value": received, "label": _("New/Received"), "datatype": "Int", "indicator": "blue"},
		{"value": terms_shared, "label": _("Terms Shared"), "datatype": "Int", "indicator": "orange"},
		{"value": accepted, "label": _("Converted"), "datatype": "Int", "indicator": "green"},
		{"value": rejected, "label": _("Rejected"), "datatype": "Int", "indicator": "red"},
		{"value": f"{conversion_rate:.1f}%", "label": _("Conversion Rate"), "datatype": "Data", "indicator": "green" if conversion_rate > 20 else "orange"},
	]
