# koganyyc01 portal-experience-v1 — manager inventory adjustments
import frappe
from retail_consignor_management import portal_lists as lists
from retail_consignor_management import portal_stock_lists as stock_lists
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.losses import get_loss_value
from retail_consignor_management.outlets import add_holdings, add_outlets, get_label
from retail_consignor_management.pricing import PRICE_FIELDS
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.stock import get_activity_label


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    # /consignor-transfer shows the same page for transfers only.
    context.transfer_page = bool(context.get("_transfer_export")) or frappe.local.request.path.rstrip("/").endswith("/consignor-transfer")
    if context.transfer_page:
        # Store managers can transfer too; adjustments stay with consignor managers.
        context.can_adjust = context.can_transfer
    context.products = []
    context.products_json = "[]"
    context.recent_adjustments = []
    add_outlets(context)

    context.focus_entry = (frappe.form_dict.get("entry") or "").strip()

    if not consignor:
        return

    context.products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor, "has_variants": 0},
        fields=["name", "product_name", "product_sku", "qty_on_hand", "quantity_in_stock", "item", "email_id",
                "consignor_rate", "variant_of", *PRICE_FIELDS],
        order_by="product_name asc",
        limit_page_length=0,
    )
    if context.can_adjust and not context.focus_entry:
        overall = get_consignor_rate(frappe._dict(email_id=consignor))
        for product in context.products:
            own = product.consignor_rate or product.variant_of
            product.loss_value = get_loss_value(product, get_consignor_rate(product) if own else overall)
    context.products_json = frappe.as_json(add_holdings(context.products)).replace("<", "\\u003c")

    if context.transfer_page:
        load_transfers(context, consignor)
        return

    if frappe.db.exists("DocType", "Consignor Ledger Entry"):
        context.recent_adjustments = frappe.get_all(
            "Consignor Ledger Entry",
            filters={
                "consignor": consignor,
                "reference_doctype": "Consignor Product",
                **({"entry_type": "Transfer"} if context.transfer_page else {}),
                **({"name": context.focus_entry} if context.focus_entry else {}),
            },
            fields=["name", "posting_date", "entry_type", "qty", "qty_holding", "amount", "reference_name", "remarks", "creation", "outlet"],
            order_by="creation desc",
            limit_page_length=50,
        )
        for entry in context.recent_adjustments:
            entry.outlet_name = get_label(entry.outlet)
            entry.activity = get_activity_label(entry)

def transfer_status(entry):
    """Transfers happen at once; cancelling one writes reversing ledger entries."""
    if entry.get("docstatus") == 2 or str(entry.get("remarks") or "").startswith("Cancelled: "):
        return "Cancelled"
    return "Completed"


def load_transfers(context, consignor):
    """Live and imported transfers are recorded as Consignor Ledger Entry rows."""
    if not frappe.db.exists("DocType", "Consignor Ledger Entry"):
        entries = []
    else:
        entries = frappe.get_all(
            "Consignor Ledger Entry",
            filters={
                "consignor": consignor,
                "reference_doctype": "Consignor Product",
                "entry_type": "Transfer",
                **({"name": context.focus_entry} if context.focus_entry else {}),
            },
            fields=["name", "posting_date", "entry_type", "qty", "qty_holding", "amount", "reference_name",
                    "remarks", "creation", "outlet", "docstatus"],
            order_by="posting_date desc, creation desc, name desc",
            limit_page_length=0,
        )
    products = stock_lists.products(consignor, [entry.reference_name for entry in entries])
    label = stock_lists.outlet_labels()
    for entry in entries:
        product = products.get(entry.reference_name) or {}
        entry.outlet_name = label(entry.outlet)
        entry.activity = get_activity_label(entry)
        # Historical imports are created later; always order by the transfer's own date.
        entry.status = transfer_status(entry)
        entry.sku = str(entry.reference_name or "").upper()
        entry.product_name = product.get("product_name") or entry.reference_name
        entry.line_items = [dict(
            product=entry.reference_name, product_sku=product.get("product_sku"),
            product_name=product.get("product_name"), qty=entry.qty,
        )]
    entries = sorted(entries, key=lambda e: (str(e.posting_date or ""), str(e.creation or ""), str(e.name or "")),
                     reverse=True)
    if context.focus_entry and not lists.is_export(context):
        context.recent_adjustments = entries
        return
    context.recent_adjustments = stock_lists.apply(
        context, entries, path="/consignor-transfer", kind="transfers", consignor=consignor,
        date=lambda e: e.posting_date,
        outlet=lambda e: e.get("outlet"),
        lines=lambda e: e.line_items,
        extra_label="Reason",
        extra=lambda e, line: e.get("remarks") or "",
        date_sort=lambda e: (str(e.posting_date or ""), str(e.creation or ""), str(e.name or "")),
    )
