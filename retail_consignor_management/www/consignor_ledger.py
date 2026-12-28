# koganyyc01 portal — movement history ledger
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context

def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.entries = []
    context.totals = {"movement_qty": 0, "qty_holding": 0}
    if consignor and frappe.db.exists("DocType", "Consignor Ledger Entry"):
        context.entries = frappe.get_all(
            "Consignor Ledger Entry",
            filters={"consignor": consignor},
            fields=[
                "name",
                "posting_date",
                "entry_type",
                "qty",
                "qty_holding",
                "amount",
                "reference_doctype",
                "reference_name",
                "remarks",
            ],
            order_by="posting_date desc, creation desc",
            limit_page_length=500,
        )
        if context.entries:
            context.totals["qty_holding"] = context.entries[0].qty_holding or 0
            context.totals["movement_qty"] = sum((e.qty or 0) for e in context.entries)
