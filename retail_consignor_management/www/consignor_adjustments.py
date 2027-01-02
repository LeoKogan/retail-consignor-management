# koganyyc01 portal-experience-v1 — manager inventory adjustments
import frappe
from retail_consignor_management import portal_lists as lists
from retail_consignor_management import portal_stock_lists as stock_lists
from retail_consignor_management import stock_movements as movements
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.losses import get_loss_value
from retail_consignor_management.outlets import add_holdings, add_outlets
from retail_consignor_management.pricing import PRICE_FIELDS
from retail_consignor_management.portal import require_consignor_user, apply_portal_context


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

    load_movements(context, consignor)


def load_movements(context, consignor):
    """One row per transfer, adjustment or count, with its products inside."""
    if context.transfer_page:
        rows = movements.get_transfers(consignor)
    else:
        rows = movements.get_adjustments(consignor)
    if context.focus_entry and not lists.is_export(context):
        context.recent_adjustments = movements.containing(rows, context.focus_entry)
        if not context.recent_adjustments and not context.transfer_page:
            # Ledger links used to open transfers here too.
            context.recent_adjustments = movements.containing(movements.get_transfers(consignor), context.focus_entry)
            context.transfer_page = bool(context.recent_adjustments)
        return
    kind = "transfers" if context.transfer_page else "adjustments"
    context.recent_adjustments = stock_lists.apply(
        context, rows, path="/consignor-transfer" if context.transfer_page else "/consignor-adjustments",
        kind=kind, consignor=consignor,
        date=lambda row: row.posting_date,
        outlet=lambda row: row.outlets,
        lines=lambda row: row.line_items,
        extra_label="Reason",
        extra=lambda row, line: line["remarks"],
        date_sort=lambda row: row.sort_key,
        status_label="Status" if context.transfer_page else "Type",
        route=context.transfer_page,
    )
