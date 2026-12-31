# The legacy /consignor_home page moved to /consignor/home. Keep old links working.
import frappe


def get_context(context):
	frappe.local.flags.redirect_location = "/consignor/home"
	raise frappe.Redirect
