import frappe


def execute():
	"""Create the Store Consignor for applicants whose signing saved but conversion did not.

	Safe to run more than once: applicants that already have a consignor are left alone.
	"""
	from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant import (
		retry_stuck_conversions,
	)

	if not frappe.db.exists("DocType", "Consignor Applicant"):
		return
	retry_stuck_conversions()
