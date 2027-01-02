# Copyright (c) 2026, Nardo and contributors
"""CSV downloads of the sales page and the monthly reports."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import flt

from retail_consignor_management.outlets import get_sale_outlet_label
from retail_consignor_management.permissions import get_store_consignor_for_user, is_consignor, is_staff
from retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales import (
	execute,
	get_allowed_consignor,
)
from retail_consignor_management.sku import find_consignor, get_display_names


def to_csv(rows):
	"""CSV that Excel opens with the right accents. Text never runs as a formula."""
	stream = io.StringIO(newline="")
	writer = csv.writer(stream)
	for row in rows:
		writer.writerow([_cell(value) for value in row])
	return stream.getvalue().encode("utf-8-sig")


def _cell(value):
	if value is None:
		return ""
	if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
		return "'" + value
	return value


def _send(filename, rows):
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = to_csv(rows)
	frappe.local.response.type = "download"


@frappe.whitelist(methods=["GET"])
def download_sales(from_date=None, to_date=None, consignor=None, outlet=None, product=None, invoice=None):
	"""Every sale for the filters of the sales page. The report limits consignors to their own sales."""
	# An unknown consignor finds no sales, rather than everyone's.
	consignor = find_consignor(consignor) or consignor
	data = execute(
		{"from_date": from_date, "to_date": to_date, "consignor": consignor, "outlet": outlet,
		 "product": product, "invoice": invoice}
	)[1]
	# The columns of the sales page
	staff = get_allowed_consignor() is None
	names = get_display_names() if staff else {}
	rows = [[_("Date"), _("Invoice"), *([_("Consignor")] if staff else []), _("SKU"), _("Product"), _("Qty"),
	         _("Retail"), _("Consignor share") if staff else _("Your share"), _("Store share"), _("Outlet")]]
	for sale in data:
		rows.append([str(sale.sale_date or ""), sale.invoice_number, *([names.get(sale.consignor, _("Unknown consignor")) if sale.consignor else ""] if staff else []), sale.sku,
		             sale.product_name, sale.quantity, sale.retail_amount, sale.consignor_share,
		             sale.store_share if sale.get("store_share") is not None else flt(sale.retail_amount) - flt(sale.consignor_share),
		             get_sale_outlet_label(sale.get("outlet"), sale.get("outlet_name"))])
	_send(f"consignor-sales-{invoice}.csv" if invoice else f"consignor-sales-{from_date}-to-{to_date}.csv", rows)


def get_rent_rows(report):
	"""Sales share, less rent, equals payout: only on reports with rent or an amount carried over."""
	if not (report.fees or report.carried_from_before):
		return []
	return [
		[_("Less rent and fees"), report.total_fees or 0],
		*([[_("Less carried from earlier months"), report.carried_from_before]] if report.carried_from_before else []),
		[_("Payout"), report.total_after_fees or 0],
		*([[_("Carried forward to later sales"), report.carried_forward]] if report.carried_forward else []),
	]


@frappe.whitelist(methods=["GET"])
def download_monthly_report(name):
	"""The lines of a monthly report, for staff who can read it and for its own consignor."""
	report = frappe.get_doc("Consignor Sales Report", name)
	if is_staff():
		allowed = frappe.has_permission("Consignor Sales Report", "read", doc=report)
	else:
		consignor = get_store_consignor_for_user() if is_consignor() else None
		allowed = bool(consignor) and report.email_id == consignor
	if not allowed:
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	_send(f"{report.name}.csv", get_report_rows(report))


def get_report_rows(report):
	"""A monthly report as the rows of a CSV file."""
	rows = [
		[_("Consignor"), report.consignor_name],
		[_("Month"), report.month_of_sales],
		[_("Report date"), str(report.report_date or "")],
		[_("Total sales"), report.total_month_sales],
		[_("GST"), report.total_gst or 0],
		[_("Payment"), report.total_payment_to_consignor],
		*get_rent_rows(report),
		[_("Closing balance"), report.closing_balance or 0],
		[],
		[_("SKU"), _("Product"), _("Qty"), _("Unit price"), _("Sales"), _("Consignor share"), _("Store share"),
		 _("List price"), _("Discount"), _("Discount given by"), _("Discount note")],
	]
	rows += [
		[row.product_sku, row.product_name, row.quantity_sold, row.unit_price, row.total_amount,
		 row.consignor_share, row.store_share, row.list_price, row.discount_amount,
		 row.discount_source, row.discount_note]
		for row in report.summary_of_consignor_sales or []
	]
	if report.fees:
		rows += [[], [_("Date"), _("Rent and fees"), _("Amount")]]
		rows += [[str(fee.posting_date or ""), fee.description, fee.amount] for fee in report.fees]
	return rows
