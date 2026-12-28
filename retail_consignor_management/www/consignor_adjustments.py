# koganyyc01 portal-experience-v1 — manager inventory adjustments
import frappe
from retail_consignor_management.consignment_dropoff import get_allowed_warehouses, get_default_store_warehouse, posting_enabled
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.stock import ACTIVITY_LABELS


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.products = []
    context.products_json = "[]"
    context.recent_adjustments = []
    context.warehouses = get_allowed_warehouses() if context.can_adjust and posting_enabled() else []
    context.default_warehouse = get_default_store_warehouse() if context.warehouses else None

    context.focus_entry = (frappe.form_dict.get("entry") or "").strip()

    if not consignor:
        return

    context.products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor, "has_variants": 0},
        fields=["name", "product_name", "product_sku", "qty_on_hand", "quantity_in_stock"],
        order_by="product_name asc",
        limit_page_length=500,
    )
    context.products_json = frappe.as_json(context.products).replace("<", "\\u003c")

    if frappe.db.exists("DocType", "Consignor Ledger Entry"):
        context.recent_adjustments = frappe.get_all(
            "Consignor Ledger Entry",
            filters={
                "consignor": consignor,
                "reference_doctype": "Consignor Product",
                **({"name": context.focus_entry} if context.focus_entry else {}),
            },
            fields=["name", "posting_date", "entry_type", "qty", "qty_holding", "amount", "reference_name", "remarks", "creation"],
            order_by="creation desc",
            limit_page_length=50,
        )
        for entry in context.recent_adjustments:
            entry.activity = ACTIVITY_LABELS.get(entry.entry_type, entry.entry_type)
