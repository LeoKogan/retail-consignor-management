"""Generate a consignor's monthly report from the consignor ledger."""

import re
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, get_first_day, get_last_day, getdate, nowdate

from retail_consignor_management.permissions import is_consignment_manager, is_manager
from retail_consignor_management.rent import get_carried_amount, get_closing_balance, get_month_fees, set_report_fees

# Alberta GST. A GST-registered consignor charges this on their share of sales.
CONSIGNOR_GST_PERCENT = 5


def get_report_gst(consignor, payment):
	"""GST a registered consignor charges on their share. Unregistered consignors charge none."""
	if (frappe.db.get_value("Store Consignor", consignor, "gst") or "").lower() != "yes":
		return 0
	amount = Decimal(str(flt(payment))) * Decimal(CONSIGNOR_GST_PERCENT) / Decimal(100)
	return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def check_month(month):
	if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month or ""):
		frappe.throw(_("Month must be in the format YYYY-MM."))


def get_month_range(month):
	start = getdate(get_first_day(month + "-01"))
	return start, getdate(get_last_day(start))


def get_month_sales(month, consignor=None):
	"""The month's sale lines of each consignor, from the consignor ledger: {consignor: [lines]}.

	Each Sale or Sale Return ledger entry of the month is one line, with the share and rate
	recorded when the sale was made. Sales without a ledger entry are kept, with a share of 0.
	"""
	from retail_consignor_management.ledger_sales import get_ledger_sales, log_problems

	start, end = get_month_range(month)
	sales, problems = get_ledger_sales(start, end, consignor)
	log_problems(month, problems)
	return sales


def get_consignors_with_fees(month):
	start, end = get_month_range(month)
	return set(
		frappe.get_all(
			"Consignor Ledger Entry",
			filters={"entry_type": "Fee", "posting_date": ["between", [start, end]]},
			pluck="consignor",
			limit_page_length=0,
		)
	)


@frappe.whitelist(methods=["POST"])
def generate_monthly_report(consignor, month):
	"""Create or replace the unsent report for a consignor and month (YYYY-MM)."""
	if not is_manager():
		frappe.throw(_("Only store managers can generate monthly reports."), frappe.PermissionError)
	check_month(month)
	if not frappe.db.exists("Store Consignor", consignor):
		frappe.throw(_("Store Consignor {0} does not exist.").format(consignor))
	return save_report(consignor, month, get_month_sales(month, consignor).get(consignor, []))


def save_report(consignor, month, rows):
	"""Fill the consignor's report for a month from its sale lines and fees."""
	start, end = get_month_range(month)
	fees = get_month_fees(consignor, start, end)
	if not rows and not fees:
		frappe.throw(_("No sales or fees found for {0} in {1}.").format(consignor, month))

	# Serialize report creation for this Consignor, including a manual action and the scheduled job.
	frappe.db.get_value("Store Consignor", consignor, "name", for_update=True)
	existing = frappe.db.get_value(
		"Consignor Sales Report", {"email_id": consignor, "month_of_sales": month}, "name"
	)
	if existing:
		locked = frappe.db.get_value(
			"Consignor Sales Report", existing, ["report_sent", "report_status"], as_dict=True, for_update=True
		)
		doc = frappe.get_doc("Consignor Sales Report", existing)
		if doc.report_sent or doc.report_status == "Sent" or (locked and (cint(locked.report_sent) or locked.report_status == "Sent")):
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
				"list_price": flt(r.get("list_price"), 2),
				"discount_amount": flt(r.get("discount_amount"), 2),
				"discount_source": r.get("discount_source") or "",
				"discount_note": r.get("discount_note") or "",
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
			"total_gst": get_report_gst(consignor, payment),
			"report_status": "New",
		}
	)
	set_report_fees(doc, fees, get_carried_amount(consignor, start))
	# Show the real closing balance, so a negative balance is visible even when the month's
	# sales and returns cancel out and "carried forward" stays 0.
	doc.closing_balance = get_closing_balance(consignor, end)
	doc.save(ignore_permissions=True)
	return doc.name


@frappe.whitelist(methods=["POST"])
def recompute_monthly_report_balances(month=None, consignor=None, name=None):
	"""Staff: refresh closing balances on stored monthly reports, including ones already sent."""
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can recompute monthly reports."), frappe.PermissionError)
	filters = {}
	if name:
		filters["name"] = name
	if month:
		check_month(month)
		filters["month_of_sales"] = month
	if consignor:
		filters["email_id"] = consignor
	updated = []
	for report in frappe.get_all(
		"Consignor Sales Report",
		filters=filters,
		fields=["name", "email_id", "month_of_sales"],
		limit_page_length=0,
	):
		_start, end = get_month_range(report.month_of_sales)
		closing = get_closing_balance(report.email_id, end)
		payment = frappe.db.get_value("Consignor Sales Report", report.name, "total_payment_to_consignor")
		gst = get_report_gst(report.email_id, payment)
		frappe.db.set_value(
			"Consignor Sales Report",
			report.name,
			{"closing_balance": closing, "total_gst": gst},
			update_modified=False,
		)
		updated.append({"name": report.name, "closing_balance": closing, "total_gst": gst})
	return {"updated": len(updated), "reports": updated}
