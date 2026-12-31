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
         "description", "product_description", "approval_status", "product_image", "has_variants"],
        as_dict=True
    )

    if not product:
        return

    context.product = product

    from retail_consignor_management.product_photos import ordered_photos

    # The main picture is on the product; the photo table can list it again.
    rows = frappe.get_all(
        "Consignor Product Photo",
        filters={"parent": product.name, "parenttype": "Consignor Product", "parentfield": "photos"},
        fields=["image", "caption"],
        order_by="idx asc",
        limit_page_length=0,
    )
    context.photos = [
        {"image": ph["image"], "is_main": idx == 0}
        for idx, ph in enumerate(ordered_photos(product.product_image, rows))
    ]
