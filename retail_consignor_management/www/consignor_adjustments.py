# koganyyc01 portal-experience-v1 — manager inventory adjustments
import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.products = []
    context.products_json = "[]"
    context.recent_adjustments = []

    if not consignor:
        return

    context.products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor},
        fields=["name", "product_name", "product_sku", "qty_on_hand", "quantity_in_stock"],
        order_by="product_name asc",
        limit_page_length=500,
    )
    context.products_json = frappe.as_json(context.products).replace("<", "\\u003c")

    if frappe.db.exists("DocType", "Consignor Ledger Entry"):
        context.recent_adjustments = frappe.get_all(
            "Consignor Ledger Entry",
            filters={"consignor": consignor, "entry_type": ("in", ["Add", "Lost", "Damage", "Sale", "Return"])},
            fields=["name", "posting_date", "entry_type", "qty", "qty_holding", "amount", "reference_name", "remarks", "creation"],
            order_by="creation desc",
            limit_page_length=50,
        )
