# The drop-off page moved to /consignor-dropoff. Keep old links working.
from urllib.parse import urlencode

import frappe


def get_context(context):
	name = frappe.form_dict.get("name")
	frappe.local.flags.redirect_location = "/consignor-dropoff" + ("?" + urlencode({"name": name}) if name else "")
	raise frappe.Redirect
