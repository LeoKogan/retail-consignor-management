import frappe
from frappe import _

from retail_consignor_management.permissions import is_staff
from retail_consignor_management.portal import apply_portal_context, require_consignor_user

no_cache = 1


def get_context(context):
	consignor = require_consignor_user()
	apply_portal_context(context, consignor)
	context.reports = []
	context.report = None
	name = (frappe.form_dict.get("report_number") or frappe.form_dict.get("name") or "").strip()
	if name:
		report = frappe.get_doc("Consignor Sales Report", name)
		if report.email_id != consignor:
			if not (is_staff() and frappe.has_permission("Consignor Sales Report", "read", doc=report)):
				frappe.throw(_("Not permitted"), frappe.PermissionError)
		context.report = report
		return
	if consignor:
		context.reports = frappe.get_all(
			"Consignor Sales Report",
			filters={"email_id": consignor},
			fields=[
				"name",
				"month_of_sales",
				"report_date",
				"total_month_sales",
				"total_gst",
				"total_payment_to_consignor",
				"closing_balance",
				"report_status",
			],
			order_by="month_of_sales desc, creation desc",
			limit_page_length=100,
		)
