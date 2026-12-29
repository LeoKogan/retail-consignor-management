"""Generate a consignor's monthly report from recorded sales."""

import re

import frappe
from frappe import _
from frappe.utils import flt, get_first_day, get_last_day, nowdate

from retail_consignor_management.permissions import is_manager
from retail_consignor_management.rent import get_carried_amount, get_month_fees, set_report_fees


@frappe.whitelist(methods=["POST"])
def generate_monthly_report(consignor, month):
	"""Create or replace the unsent report for a consignor and month (YYYY-MM)."""
	if not is_manager():
		frappe.throw(_("Only store managers can generate monthly reports."), frappe.PermissionError)
	if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month or ""):
		frappe.throw(_("Month must be in the format YYYY-MM."))
	if not frappe.db.exists("Store Consignor", consignor):
		frappe.throw(_("Store Consignor {0} does not exist.").format(consignor))

	from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import execute

	start = get_first_day(month + "-01")
	end = get_last_day(start)
	_columns, rows, *_rest = execute(
		{"from_date": str(start), "to_date": str(end), "consignor": consignor}
	)
	fees = get_month_fees(consignor, start, end)
	if not rows and not fees:
		frappe.throw(_("No sales or fees found for {0} in {1}.").format(consignor, month))

	existing = frappe.db.get_value(
		"Consignor Sales Report", {"email_id": consignor, "month_of_sales": month}, "name"
	)
	if existing:
		doc = frappe.get_doc("Consignor Sales Report", existing)
		if doc.report_sent or doc.report_status == "Sent":
			frappe.throw(_("Monthly report {0} has already been sent.").format(existing))
		doc.set("summary_of_consignor_sales", [])
	else:
		doc = frappe.new_doc("Consignor Sales Report")

	sc = frappe.get_doc("Store Consignor", consignor)
	total = 0.0
	payment = 0.0
	for r in rows:
		sku = r.sku if r.sku and frappe.db.exists("Consignor Product", r.sku) else None
		retail = flt(r.retail_amount, 2)
		share = flt(r.consignor_share, 2)
		total += retail
		payment += share
		doc.append(
			"summary_of_consignor_sales",
			{
				"product_sku": sku,
				"product_name": r.product_name,
				"quantity_sold": r.quantity,
				"unit_price": r.unit_price,
				"total_amount": retail,
				"consignor_share": share,
				"store_share": flt(retail - share, 2),
			},
		)
	doc.update(
		{
			"email_id": consignor,
			"consignor_name": sc.brand_name,
			"consignor_payment_method": sc.payment_method,
			"consignment_rate": sc.consignor_rate,
			"month_of_sales": month,
			"report_date": nowdate(),
			"total_month_sales": flt(total, 2),
			"total_payment_to_consignor": flt(payment, 2),
			"report_status": "New",
		}
	)
	set_report_fees(doc, fees, get_carried_amount(consignor, start))
	doc.save(ignore_permissions=True)
	return doc.name
