# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe

no_cache = 1


def get_context(context):
	# Require login
	if frappe.session.user == "Guest":
		frappe.throw("Please login to access the Consignor Portal", frappe.PermissionError)

	context.title = "Consignor Portal"

	# Get the consignor linked to this user
	consignor = get_consignor_for_user()
	context.consignor = consignor

	if consignor:
		# Get product count
		context.product_count = frappe.db.count(
			"Consignor Product",
			filters={"consignor_id": consignor.name}
		)

		# Get active products
		context.active_products = frappe.db.count(
			"Consignor Product",
			filters={"consignor_id": consignor.name, "is_active": 1}
		)

		# Get total dropoffs
		context.total_dropoffs = frappe.db.count(
			"Consignor Dropoff",
			filters={"consignor_id": consignor.name}
		)

		# Get pending sales reports
		context.pending_reports = frappe.db.count(
			"Consignor Sales Report",
			filters={"consignor_id": consignor.name, "status": "Pending"}
		)
	else:
		context.product_count = 0
		context.active_products = 0
		context.total_dropoffs = 0
		context.pending_reports = 0


def get_consignor_for_user():
	"""Get the Store Consignor record linked to the current user"""
	user = frappe.session.user

	# Check if user is linked to a consignor via email
	consignor_name = frappe.db.get_value(
		"Store Consignor",
		filters={"email": user},
		fieldname="name"
	)

	if consignor_name:
		return frappe.get_doc("Store Consignor", consignor_name)

	# Also check user field if it exists
	consignor_name = frappe.db.get_value(
		"Store Consignor",
		filters={"user": user},
		fieldname="name"
	)

	if consignor_name:
		return frappe.get_doc("Store Consignor", consignor_name)

	return None
