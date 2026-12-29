import frappe
from frappe.utils import cint

from retail_consignor_management.consignment_dropoff import get_company
from retail_consignor_management.portal import apply_portal_context, require_consignor_user
from retail_consignor_management.rent import get_line_label, get_next_charge


def get_context(context):
	consignor = require_consignor_user()
	apply_portal_context(context, consignor)
	context.focus_name = (frappe.form_dict.get("name") or "").strip()
	context.fees = []
	context.next_charge = None
	if not consignor or not context.can_see_ledger:
		return
	# Drafts are not charged yet.
	names = frappe.get_all(
		"Consignor Fee",
		filters={
			"consignor": consignor,
			"docstatus": ["in", [1, 2]],
			**({"name": context.focus_name} if context.focus_name else {}),
		},
		pluck="name",
		order_by="posting_date desc, creation desc",
		limit_page_length=100,
	)
	context.fees = [frappe.get_doc("Consignor Fee", name) for name in names]
	context.get_line_label = get_line_label
	company = get_company(required=False)
	context.store_name = company
	context.store_gst_number = frappe.db.get_value("Company", company, "tax_id") if company else None
	settings = frappe.get_single("Consignor Settings")
	if cint(settings.charge_rent) and not context.focus_name:
		context.next_charge = get_next_charge(frappe.get_doc("Store Consignor", consignor), settings)
