import frappe

from retail_consignor_management.monthly_reports import get_report_gst


def execute():
	"""Fill GST on stored monthly reports for consignors who collect GST."""
	for report in frappe.get_all(
		"Consignor Sales Report",
		fields=["name", "email_id", "total_payment_to_consignor"],
		limit_page_length=0,
	):
		if not report.email_id:
			continue
		frappe.db.set_value(
			"Consignor Sales Report",
			report.name,
			"total_gst",
			get_report_gst(report.email_id, report.total_payment_to_consignor),
			update_modified=False,
		)
