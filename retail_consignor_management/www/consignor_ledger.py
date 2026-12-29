# koganyyc01 portal — movement history ledger
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.losses import LOSS_TYPES
from retail_consignor_management.stock import ACTIVITY_LABELS, get_activity_link
from retail_consignor_management.outlets import get_label

MAX_ENTRIES = 500
MONEY_TYPES = ("Sale", "Sale Return", "Payout", "Store Credit")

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
                "invoice_number",
                "original_invoice",
                "remarks",
                "outlet",
            ],
            order_by="posting_date desc, creation desc",
            limit_page_length=MAX_ENTRIES,
        )
        context.is_truncated = len(context.entries) == MAX_ENTRIES
        for entry in context.entries:
            entry.outlet_name = get_label(entry.outlet)
            entry.activity = ACTIVITY_LABELS.get(entry.entry_type, entry.entry_type)
            entry.is_cancellation = (entry.remarks or "").startswith("Cancelled:")
            entry.link = get_activity_link(entry, consignor if context.is_staff else None)
            if entry.original_invoice:
                original = frappe._dict(reference_doctype=entry.reference_doctype, reference_name=entry.original_invoice)
                entry.original_link = get_activity_link(original, consignor if context.is_staff else None)
            # A drop-off's amount is an estimate, not money owed or paid.
            entry.show_amount = entry.entry_type in MONEY_TYPES or (entry.entry_type in LOSS_TYPES and entry.amount)
        if context.entries:
            context.totals["qty_holding"] = context.entries[0].qty_holding or 0
            context.totals["movement_qty"] = sum((e.qty or 0) for e in context.entries)
