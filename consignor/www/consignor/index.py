# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors

import frappe


def get_context(context):
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/consignor/home"
        raise frappe.Redirect
    frappe.local.flags.redirect_location = "/consignor/home"
    raise frappe.Redirect
