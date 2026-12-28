# koganyyc01 / 2026-09-05 — portal experience v1
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context

def get_context(context):
    from retail_consignor_management.permissions import is_staff
    if is_staff() and not frappe.form_dict.get("stay") and "retail" in frappe.get_installed_apps():
        frappe.local.flags.redirect_location = "/staff"
        raise frappe.Redirect
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    filters = {"email_id": consignor} if consignor else {}
    drop_filters = {"consignor": consignor} if consignor else {}
    context.product_count = frappe.db.count("Consignor Product", filters) if consignor else 0
    context.dropoff_count = frappe.db.count("Consignor Dropoff", drop_filters) if consignor else 0
    if frappe.db.exists("DocType", "Consignor Return"):
        context.return_count = frappe.db.count("Consignor Return", drop_filters) if consignor else 0
    else:
        context.return_count = 0
    if frappe.db.exists("DocType", "Consignor Ledger Entry"):
        context.ledger_count = frappe.db.count("Consignor Ledger Entry", drop_filters) if consignor else 0
    else:
        context.ledger_count = 0
