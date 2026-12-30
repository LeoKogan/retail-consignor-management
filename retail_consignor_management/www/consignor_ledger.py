# koganyyc01 portal — movement history ledger
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry import (
	LEDGER_ORDER_DESC,
	sort_ledger_entries,
)
from retail_consignor_management.stock import get_activity_label, get_activity_link
from retail_consignor_management.outlets import get_consignor_holding, get_label

MAX_ENTRIES = 500
MONEY_TYPES = ("Sale", "Sale Return", "Payout", "Store Credit", "Fee")
# These only change the balance when the entry has an amount, such as a lost product that the store pays for.
SOMETIMES_MONEY = ("Adjustment", "Add", "Lost", "Damage", "Inventory Count")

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
                "posting_time",
                "creation",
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
            order_by=LEDGER_ORDER_DESC,
            limit_page_length=MAX_ENTRIES,
        )
        context.entries = sort_ledger_entries(context.entries, reverse=True)
        context.is_truncated = len(context.entries) == MAX_ENTRIES
        known = {
            doctype for doctype in {entry.reference_doctype for entry in context.entries if entry.reference_doctype}
            if frappe.db.exists("DocType", doctype)
        }
        for entry in context.entries:
            if entry.reference_doctype not in known:  # from an import: the remarks say what it is
                entry.reference_doctype = None
            entry.outlet_name = get_label(entry.outlet)
            entry.activity = get_activity_label(entry)
            entry.is_cancellation = (entry.remarks or "").startswith("Cancelled:")
            entry.link = get_activity_link(entry, context.link_code if context.is_staff else None)
            if entry.original_invoice:
                original = frappe._dict(reference_doctype=entry.reference_doctype, reference_name=entry.original_invoice)
                entry.original_link = get_activity_link(original, context.link_code if context.is_staff else None)
            # A drop-off's amount is an estimate, not money owed or paid.
            entry.show_amount = entry.entry_type in MONEY_TYPES or (entry.entry_type in SOMETIMES_MONEY and entry.amount) or entry.entry_type == "Damage"
        context.totals["qty_holding"] = get_consignor_holding(consignor)
        if context.entries:
            context.totals["movement_qty"] = sum((e.qty or 0) for e in context.entries)
