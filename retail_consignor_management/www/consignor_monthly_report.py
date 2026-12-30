import frappe

from retail_consignor_management import portal_lists as lists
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
			limit_page_length=0,
		)

		context.reports, filtered = lists.apply(
			context, context.reports, path="/consignor-monthly-report", kind="monthly_reports", consignor=consignor,
			filters=[
				lists.choice("month", "Month", sorted({r.month_of_sales for r in context.reports if r.month_of_sales}, reverse=True),
				             lambda r: r.month_of_sales),
				*lists.dates(lambda r: r.report_date, "Report date"),
				lists.choice("status", "Status", lists.options("Consignor Sales Report", "report_status"), lambda r: r.report_status),
				lists.search("reference", "Reference", lambda r: [r.name, r.month_of_sales], "Report number or month"),
			],
			columns=[
				lists.column("month", "Month", lambda r: r.month_of_sales),
				lists.column("total_sales", "Total sales", lambda r: r.total_month_sales or 0, numeric=True),
				lists.column("gst", "GST", lambda r: r.total_gst or 0, numeric=True),
				lists.column("payment", "Payment", lambda r: r.total_payment_to_consignor or 0, numeric=True),
				lists.column("closing_balance", "Closing balance", lambda r: r.closing_balance or 0, numeric=True),
				lists.column("status", "Status", lambda r: r.report_status),
			],
			default_sort=("month", "desc"),
		)
		context.reports_total = {
			"sales": round(sum(r.total_month_sales or 0 for r in filtered), 2),
			"payment": round(sum(r.total_payment_to_consignor or 0 for r in filtered), 2),
		}
