# koganyyc01 portal-experience-v1 — multi-product return orders
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.returns = []
    context.products = []
    context.products_json = "[]"
    context.detail_mode = False
    context.focus_name = (frappe.form_dict.get("name") or "").strip()

    if not consignor:
        return

    filters = {"consignor": consignor}
    if context.focus_name:
        filters["name"] = context.focus_name
        context.detail_mode = True

    context.returns = frappe.get_all(
        "Consignor Return",
        filters=filters,
        fields=["name", "return_date", "status", "remarks", "modified"],
        order_by="modified desc",
        limit_page_length=1 if context.detail_mode else 100,
    )
    for r in context.returns:
        r["line_items"] = frappe.get_all(
            "Consignor Return Item",
            filters={"parent": r.name},
            fields=["product", "product_name", "qty", "reason"],
        )

    if not context.detail_mode:
        context.products = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor},
            fields=["name", "product_name", "product_sku", "qty_on_hand"],
            order_by="product_name asc",
            limit_page_length=200,
        )
        context.products_json = frappe.as_json(context.products).replace("<", "\\u003c")
