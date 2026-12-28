# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors

import frappe
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.permissions import is_staff


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    name = frappe.form_dict.get("name")
    context.view = None
    if name:
        doc = frappe.get_doc("Consignor Return", name)
        if not is_staff() and doc.consignor != consignor:
            frappe.throw("Not permitted", frappe.PermissionError)
        context.view = doc
    else:
        filters = {"consignor": consignor} if consignor else {}
        context.returns = frappe.get_all(
            "Consignor Return",
            filters=filters,
            fields=["name", "return_date", "status", "modified"],
            order_by="modified desc",
            limit_page_length=200,
        ) if consignor else []
        context.products = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor} if consignor else {},
            fields=["name", "product_name", "product_sku"],
            limit_page_length=200,
        ) if consignor else []
    context.show_sidebar = False
