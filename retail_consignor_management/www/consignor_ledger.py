# koganyyc01 portal — movement history ledger
import frappe
from retail_consignor_management import portal_lists as lists
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry import (
	LEDGER_ORDER_DESC,
	ledger_sort_key,
	sort_ledger_entries,
)
from retail_consignor_management.stock import ACTIVITY_LABELS, get_activity_label, get_activity_link
from retail_consignor_management.outlets import get_consignor_holding, get_label

MONEY_TYPES = ("Sale", "Sale Return", "Payout", "Store Credit", "Fee")
# These only change the balance when the entry has an amount, such as a lost product that the store pays for.
SOMETIMES_MONEY = ("Adjustment", "Add", "Lost", "Damage", "Inventory Count")

LINK_LABELS = {
    "Consignor Dropoff": "Consignor Stock Drop-off",
    "Consignor Return": "Consignor Stock Return",
    "Consignor Adjustment": "Consignor Stock Return",
    "Consignor Payout": "Payout",
    "Consignor Fee": "Fee",
    "POS Invoice": "Sale",
    "Sales Invoice": "Sale",
    "Consignor Product Sale": "Sale",
}


def details(e):
    if e.link and e.reference_doctype == "Consignor Product":
        return e.remarks or e.reference_name or ""
    if e.link:
        label = (
            "Sale return" if e.entry_type == "Sale Return"
            else "Stock adjustment" if e.reference_doctype == "Consignor Adjustment" and e.entry_type in ("Damage", "Inventory Count")
            else LINK_LABELS[e.reference_doctype]
        )
        parts = [f"{label} {e.invoice_number or e.reference_name or ''}".strip()]
        if e.original_link:
            parts.append(f"From sale {e.original_invoice}")
        if e.is_cancellation:
            parts.append("Cancelled")
        return "; ".join(parts)
    if e.reference_name and e.reference_doctype:
        parts = [f"{e.reference_doctype} {e.reference_name}"]
        if e.remarks:
            parts.append(e.remarks)
        return "; ".join(parts)
    return e.remarks or ""


def activity(e):
    return str(e.activity or "") + (" (cancelled)" if e.is_cancellation else "")


def quantity(e):
    if e.qty:
        return int(e.qty)
    return 0 if e.entry_type == "Inventory Count" else None


def shown_amount(e):
    return e.amount if e.show_amount and e.amount is not None else None


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.entries = []
    context.totals = {"movement_qty": 0, "qty_holding": 0, "amount": 0}
    # Older callers may supply a context without portal rights; real pages always include them.
    if "can_see_ledger" in context and not context.can_see_ledger:
        return
    if not consignor or not frappe.db.exists("DocType", "Consignor Ledger Entry"):
        return

    entries = frappe.get_all(
        "Consignor Ledger Entry",
        filters={"consignor": consignor},
        fields=[
            "name", "consignor", "posting_date", "posting_time", "creation", "entry_type",
            "qty", "qty_holding", "amount", "reference_doctype", "reference_name",
            "invoice_number", "original_invoice", "remarks", "outlet",
        ],
        order_by=LEDGER_ORDER_DESC,
        limit_page_length=0,
    )
    entries = sort_ledger_entries([e for e in entries if e.consignor == consignor], reverse=True)
    known = {
        doctype for doctype in {e.reference_doctype for e in entries if e.reference_doctype}
        if frappe.db.exists("DocType", doctype)
    }
    outlets = {}
    for entry in entries:
        if entry.reference_doctype not in known:  # from an import: the remarks say what it is
            entry.reference_doctype = None
        if entry.outlet and entry.outlet not in outlets:
            outlets[entry.outlet] = get_label(entry.outlet)
        entry.outlet_name = outlets.get(entry.outlet, "")
        entry.activity = get_activity_label(entry)
        entry.is_cancellation = (entry.remarks or "").startswith("Cancelled:")
        entry.link = get_activity_link(entry, context.link_code if context.is_staff else None)
        if entry.original_invoice:
            original = frappe._dict(reference_doctype=entry.reference_doctype, reference_name=entry.original_invoice)
            entry.original_link = get_activity_link(original, context.link_code if context.is_staff else None)
        # A drop-off's amount is an estimate, not money owed or paid.
        entry.show_amount = (
            entry.entry_type in MONEY_TYPES
            or (entry.entry_type in SOMETIMES_MONEY and entry.amount)
            or entry.entry_type == "Damage"
        )

    types = lists.options("Consignor Ledger Entry", "entry_type")
    for entry in entries:
        if entry.entry_type and entry.entry_type not in types:
            types.append(entry.entry_type)
    filters = lists.dates(lambda e: e.posting_date) + [
        lists.choice("entry_type", "Activity", [(t, ACTIVITY_LABELS.get(t, t)) for t in types], lambda e: e.entry_type),
        lists.choice("outlet", "Outlet", sorted(outlets.items(), key=lambda p: str(p[1]).casefold()), lambda e: e.outlet),
        lists.search(
            "reference", "Reference, SKU or details",
            lambda e: [e.name, e.reference_name, e.invoice_number, e.original_invoice, e.remarks,
                       e.reference_doctype, e.details],
            "Invoice, document, SKU or note",
        ),
    ]
    for entry in entries:
        entry.details = details(entry)

    columns = [
        lists.column("date", "Date", lambda e: ledger_sort_key(e) if e.posting_date else None,
                     csv_value=lambda e: str(e.posting_date or "")),
        lists.column("activity", "Activity", activity),
        lists.column("outlet", "Outlet", lambda e: e.outlet_name),
        lists.column("qty", "Qty change", quantity, numeric=True),
        lists.column("holding", "Total Stock Holding",
                     lambda e: int(e.qty_holding) if e.qty_holding is not None else None, numeric=True),
        lists.column("amount", "Amount", shown_amount, numeric=True),
        lists.column("details", "Details", lambda e: e.details),
    ]
    context.entries, filtered = lists.apply(
        context, entries, path="/consignor-ledger", kind="ledger", consignor=consignor,
        filters=filters, columns=columns, default_sort=("date", "desc"),
    )
    context.is_truncated = False
    context.totals["qty_holding"] = get_consignor_holding(consignor)
    context.totals["movement_qty"] = sum((e.qty or 0) for e in filtered)
    context.totals["amount"] = round(sum(e.amount or 0 for e in filtered if e.show_amount), 2)
