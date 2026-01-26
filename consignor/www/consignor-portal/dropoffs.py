# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe

no_cache = 1


def get_context(context):
	# Require login
	if frappe.session.user == "Guest":
		frappe.throw("Please login to access the Consignor Portal", frappe.PermissionError)

	context.title = "Dropoff History - Consignor Portal"

	# Get the consignor linked to this user
	consignor = get_consignor_for_user()
	context.consignor = consignor

	if consignor:
		# Get all dropoffs for this consignor
		dropoffs = frappe.get_all(
			"Consignor Dropoff",
			filters={"consignor_id": consignor.name},
			fields=["name", "dropoff_date", "status"],
			order_by="dropoff_date desc"
		)

		# Get items for each dropoff
		for dropoff in dropoffs:
			items = frappe.get_all(
				"Consignor Dropoff Item",
				filters={"parent": dropoff.name},
				fields=["product_id", "product_name", "quantity"]
			)
			dropoff.items = items
			dropoff.item_count = len(items)

		context.dropoffs = dropoffs
	else:
		context.dropoffs = []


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
