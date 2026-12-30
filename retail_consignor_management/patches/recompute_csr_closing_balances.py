import frappe

from retail_consignor_management.monthly_reports import get_month_range
from retail_consignor_management.rent import get_closing_balance


def execute():
	"""Fill closing balances on stored monthly reports that were saved as zero."""
	for report in frappe.get_all(
		"Consignor Sales Report",
		fields=["name", "email_id", "month_of_sales"],
		limit_page_length=0,
	):
		if not report.email_id or not report.month_of_sales:
			continue
		_start, end = get_month_range(report.month_of_sales)
		frappe.db.set_value(
			"Consignor Sales Report",
			report.name,
			"closing_balance",
			get_closing_balance(report.email_id, end),
			update_modified=False,
		)
