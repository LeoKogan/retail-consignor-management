# koganyyc01 portal-experience-v1 — multi-product dropoff orders
import frappe
from frappe.utils import flt
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.outlets import add_outlets, get_label


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.title = "Consignor Stock Drop-offs"
    context.dropoffs = []
    context.approved_products = []
    context.approved_products_json = "[]"
    context.detail_mode = False
    context.focus_name = (frappe.form_dict.get("name") or "").strip()

    if not consignor:
        return
    add_outlets(context)

    filters = {"consignor": consignor}
    if context.focus_name:
        filters["name"] = context.focus_name
        context.detail_mode = True

    context.dropoffs = frappe.get_all(
        "Consignor Dropoff",
        filters=filters,
        fields=["name", "docstatus", "dropoff_date", "delivery_date", "status", "total_items", "estimated_value", "notes", "modified", "custom_target_warehouse"],
        order_by="delivery_date desc, dropoff_date desc, modified desc",
        limit_page_length=1 if context.detail_mode else 100,
    )
    for d in context.dropoffs:
        d["outlet"] = get_label(d.custom_target_warehouse)
        d["line_items"] = frappe.get_all(
            "Consignor Dropoff Item",
            filters={"parent": d.name},
            fields=["product", "item_description", "quantity", "estimated_value", "condition"],
        )
        for it in d["line_items"]:
            retail = None
            if it.get("product"):
                prod = frappe.db.get_value(
                    "Consignor Product",
                    it["product"],
                    ["product_name", "product_sell_price", "sale_price"],
                    as_dict=True,
                )
                if prod:
                    it["product_name"] = prod.product_name or it.get("product_name")
                    retail = prod.product_sell_price
                    if retail is None:
                        retail = prod.sale_price
            it["retail_price"] = flt(retail) if retail is not None else None

    if not context.detail_mode:
        context.approved_products = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor, "approval_status": "Approved", "has_variants": 0},
            fields=["name", "product_name", "product_sku", "sale_price", "product_sell_price"],
            order_by="product_name asc",
            limit_page_length=0,
        )
        context.approved_products_json = frappe.as_json(context.approved_products).replace("<", "\\u003c")
