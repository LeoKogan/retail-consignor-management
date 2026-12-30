import frappe
from retail_consignor_management import portal_lists as lists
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
	fees = frappe.get_all(
		"Consignor Fee",
		filters={
			"consignor": consignor,
			"docstatus": ["in", [1, 2]],
			**({"name": context.focus_name} if context.focus_name else {}),
		},
		fields=["name", "posting_date", "fee_type", "docstatus", "total_amount", "period_start", "period_end"],
		order_by="posting_date desc, creation desc",
		limit_page_length=0,
	)
	descriptions = {fee.name: [] for fee in fees}
	if fees:
		lines = frappe.get_all(
			"Consignor Fee Item",
			filters={"parent": ["in", list(descriptions)], "parenttype": "Consignor Fee"},
			fields=["parent", "description", "outlet"],
			order_by="idx asc",
			limit_page_length=0,
		)
		for line in lines:
			if line.parent in descriptions:
				descriptions[line.parent].append(get_line_label(line))
	for fee in fees:
		fee.portal_status = "Cancelled" if fee.docstatus == 2 else "Charged"
		fee.portal_description = "; ".join(d for d in descriptions[fee.name] if d)

	types = lists.options("Consignor Fee", "fee_type")
	for fee in fees:
		if fee.fee_type and fee.fee_type not in types:
			types.append(fee.fee_type)
	page, filtered = lists.apply(
		context, fees, path="/consignor-fees", kind="fees", consignor=consignor,
		filters=lists.dates(lambda f: f.posting_date) + [
			lists.choice("fee_type", "Type", types, lambda f: f.fee_type),
			lists.choice("status", "Status", ["Charged", "Cancelled"], lambda f: f.portal_status),
			lists.search("reference", "Reference or description",
			             lambda f: [f.name, f.portal_description, f.fee_type], "Fee number, description or location"),
		],
		columns=[
			lists.column("reference", "Reference", lambda f: f.name),
			lists.column("date", "Date", lambda f: str(f.posting_date or "")),
			lists.column("fee_type", "Type", lambda f: f.fee_type),
			lists.column("status", "Status", lambda f: f.portal_status),
			lists.column("description", "Description", lambda f: f.portal_description),
			lists.column("amount", "Amount", lambda f: f.total_amount or 0, numeric=True),
		],
		default_sort=("date", "desc"),
		preserved={"name": context.focus_name} if context.focus_name else {},
	)
	context.fees_total = round(sum(f.total_amount or 0 for f in filtered if f.docstatus == 1), 2)
	if not lists.is_export(context):
		context.fees = [frappe.get_doc("Consignor Fee", f.name) for f in page]
	else:
		return
	context.get_line_label = get_line_label
	company = get_company(required=False)
	context.store_name = company
	context.store_gst_number = frappe.db.get_value("Company", company, "tax_id") if company else None
	settings = frappe.get_single("Consignor Settings")
	if cint(settings.charge_rent) and not context.focus_name:
		context.next_charge = get_next_charge(frappe.get_doc("Store Consignor", consignor), settings)
