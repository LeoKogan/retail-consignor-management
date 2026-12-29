# koganyyc01 portal-experience-v1 — manager inventory adjustments
import frappe
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.losses import get_loss_value
from retail_consignor_management.outlets import add_holdings, add_outlets, get_label
from retail_consignor_management.pricing import PRICE_FIELDS
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.stock import ACTIVITY_LABELS


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    # /consignor-transfer shows the same page for transfers only.
    context.transfer_page = frappe.local.request.path.rstrip("/").endswith("/consignor-transfer")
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
            entry.activity = ACTIVITY_LABELS.get(entry.entry_type, entry.entry_type)
