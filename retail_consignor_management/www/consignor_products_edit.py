import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)

    product_name = frappe.form_dict.get("name")
    context.product = None
    context.photos = []

    if not product_name or not consignor:
        return

    # Get product and verify ownership
    product = frappe.db.get_value(
        "Consignor Product",
        {"name": product_name, "email_id": consignor},
        ["name", "product_name", "product_sku", "sale_price", "product_sell_price",
         "description", "product_description", "approval_status"],
        as_dict=True
    )

    if not product:
        return

    context.product = product

    # Get photos
    context.photos = frappe.get_all(
        "Consignor Product Photo",
        filters={"parent": product_name},
        fields=["image", "is_main", "caption"],
        order_by="is_main desc, idx asc"
    )
