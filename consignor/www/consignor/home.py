# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors

import frappe
from consignor.portal import require_consignor_user, apply_portal_context


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    filters = {"email_id": consignor} if consignor else {}
    drop_filters = {"consignor": consignor} if consignor else {}
    context.product_count = frappe.db.count("Consignor Product", filters) if consignor else 0
    context.dropoff_count = frappe.db.count("Consignor Dropoff", drop_filters) if consignor else 0
    if frappe.db.exists("DocType", "Consignor Return"):
        context.return_count = frappe.db.count("Consignor Return", drop_filters) if consignor else 0
    else:
        context.return_count = 0
