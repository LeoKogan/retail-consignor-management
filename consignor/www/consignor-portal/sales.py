# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe

no_cache = 1


def get_context(context):
	# Require login
	if frappe.session.user == "Guest":
		frappe.throw("Please login to access the Consignor Portal", frappe.PermissionError)

	context.title = "Sales Reports - Consignor Portal"

	# Get the consignor linked to this user
	consignor = get_consignor_for_user()
	context.consignor = consignor

	if consignor:
		# Get all sales reports for this consignor
		context.reports = frappe.get_all(
			"Consignor Sales Report",
			filters={"email_id": consignor.name},
			fields=[
				"name", "report_date", "total_month_sales",
				"total_payment_to_artisan", "consignment_rate", "report_status"
			],
			order_by="report_date desc"
		)

		# Calculate totals
		context.total_sales = sum(r.total_month_sales or 0 for r in context.reports)
		context.total_earnings = sum(r.total_payment_to_artisan or 0 for r in context.reports)

		# Format as currency strings
		context.total_sales = f"{context.total_sales:,.2f}"
		context.total_earnings = f"{context.total_earnings:,.2f}"
	else:
		context.reports = []
		context.total_sales = "0.00"
		context.total_earnings = "0.00"


def get_consignor_for_user():
	"""Get the Store Consignor record linked to the current user"""
	user = frappe.session.user

	consignor_name = frappe.db.get_value(
		"Store Consignor",
		filters={"portal_user": user},
		fieldname="name"
	)

	if consignor_name:
		return frappe.get_doc("Store Consignor", consignor_name)

	consignor_name = frappe.db.get_value(
		"Store Consignor",
		filters={"email_id": user},
		fieldname="name"
	)

	if consignor_name:
		return frappe.get_doc("Store Consignor", consignor_name)

	return None
