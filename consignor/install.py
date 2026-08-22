# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe


def after_install():
    ensure_consignor_role()


def after_migrate():
    ensure_consignor_role()


def ensure_consignor_role():
    if frappe.db.exists("Role", "Consignor"):
        role = frappe.get_doc("Role", "Consignor")
        if role.desk_access:
            role.desk_access = 0
            role.save(ignore_permissions=True)
        return
    frappe.get_doc({
        "doctype": "Role",
        "role_name": "Consignor",
        "desk_access": 0,
    }).insert(ignore_permissions=True)
