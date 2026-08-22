# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors

import frappe
from consignor.portal import require_consignor_user
from consignor.permissions import is_staff


def get_context(context):
    context.no_cache = 1
    consignor = require_consignor_user()
    context.consignor_name = consignor
    context.is_staff = is_staff()
    name = frappe.form_dict.get("name")
    context.view = None
    if name:
        doc = frappe.get_doc("Consignor Product", name)
        if not is_staff() and doc.email_id != consignor:
            frappe.throw("Not permitted", frappe.PermissionError)
        context.view = doc
    else:
        filters = {"email_id": consignor} if consignor else {}
        context.products = frappe.get_all(
            "Consignor Product",
            filters=filters,
            fields=["name", "product_name", "product_sku", "retail_price", "sale_price", "quantity_in_stock", "qty_on_hand", "product_image", "modified"],
            order_by="modified desc",
            limit_page_length=200,
        ) if consignor else []
    context.show_sidebar = False
