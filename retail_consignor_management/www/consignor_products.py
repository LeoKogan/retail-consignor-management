# koganyyc01 portal-experience-v1
import frappe
from frappe.utils import flt
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.permissions import is_staff


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    name = frappe.form_dict.get("name")
    context.view = None
    context.photos = []
    if name:
        doc = frappe.get_doc("Consignor Product", name)
        if not is_staff() and doc.email_id != consignor:
            frappe.throw("Not permitted", frappe.PermissionError)
        context.view = doc
        context.rate = get_consignor_rate(doc)
        context.overall_rate = get_consignor_rate(frappe._dict(email_id=doc.email_id))
        context.full_price = flt(doc.original_price) or flt(doc.product_sell_price) or flt(doc.sale_price)
        context.can_discount = context.is_manager or not context.is_staff
        photos = []
        seen = set()
        if doc.product_image:
            photos.append({"image": doc.product_image, "caption": "Main", "is_main": True})
            seen.add(doc.product_image)
        for row in doc.get("photos") or []:
            url = row.image
            if not url or url in seen:
                continue
            photos.append({"image": url, "caption": row.caption or "", "is_main": False})
            seen.add(url)
        context.photos = photos
    else:
        filters = {"email_id": consignor} if consignor else {}
        context.products = (
            frappe.get_all(
                "Consignor Product",
                filters=filters,
                fields=[
                    "name",
                    "email_id",
                    "consignor_rate",
                    "product_name",
                    "product_sku",
                    "sale_price",
                    "product_sell_price",
                    "original_price",
                    "discount_percent",
                    "discount_request",
                    "qty_on_hand",
                    "quantity_in_stock",
                    "approval_status",
                    "product_image",
                    "modified",
                ],
                order_by="modified desc",
                limit_page_length=200,
            )
            if consignor
            else []
        )
        for product in context.products:
            product.rate = get_consignor_rate(product)
