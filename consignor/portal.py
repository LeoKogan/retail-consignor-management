# koganyyc01 / 2026-08-22 — consignor portal foundation
# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import nowdate, flt

from consignor.permissions import get_store_consignor_for_user, is_staff


def require_consignor_user():
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/consignor/home"
        raise frappe.Redirect
    if is_staff():
        return get_store_consignor_for_user()
    if "Consignor" not in frappe.get_roles():
        frappe.throw(_("You need the Consignor role to use this portal."), frappe.PermissionError)
    consignor = get_store_consignor_for_user()
    if not consignor:
        frappe.throw(_("No Store Consignor is linked to your login. Ask staff to set portal_user."), frappe.PermissionError)
    return consignor


@frappe.whitelist()
def create_portal_user(store_consignor, email=None, send_welcome=1):
    """Staff helper: create a Website User with role Consignor and link portal_user.

    Does not invent or store a password in code. Welcome email / password reset
    is used so the consignor sets their own password.
    """
    if not is_staff():
        frappe.throw(_("Only staff can create a portal user."), frappe.PermissionError)

    doc = frappe.get_doc("Store Consignor", store_consignor)
    email = (email or doc.email or "").strip()
    if not email:
        frappe.throw(_("Set an email on Store Consignor or pass email."))

    if doc.portal_user:
        frappe.throw(_("This consignor already has portal user {0}.").format(doc.portal_user))

    if frappe.db.exists("User", email):
        user = frappe.get_doc("User", email)
        if user.user_type != "Website User":
            frappe.throw(_("User {0} already exists and is not a Website User.").format(email))
    else:
        first = (doc.consignor_name or email.split("@")[0])[:140]
        user = frappe.get_doc({
            "doctype": "User",
            "email": email,
            "first_name": first,
            "send_welcome_email": 1 if frappe.utils.cint(send_welcome) else 0,
            "user_type": "Website User",
        })
        user.append("roles", {"role": "Consignor"})
        user.insert(ignore_permissions=True)

    if "Consignor" not in [r.role for r in user.roles]:
        user.append("roles", {"role": "Consignor"})
        user.save(ignore_permissions=True)

    if not frappe.utils.cint(send_welcome) and frappe.db.exists("User", email):
        try:
            user.reset_password(send_email=True)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "create_portal_user reset_password")

    doc.db_set("portal_user", user.name)
    return {"user": user.name, "store_consignor": doc.name}


@frappe.whitelist()
def create_product(product_name, product_sku=None, sale_price=None, retail_price=None, description=None):
    consignor = require_consignor_user()
    sku = (product_sku or "").strip() or frappe.generate_hash(length=8).upper()
    price = flt(sale_price if sale_price not in (None, "") else retail_price)
    doc = frappe.get_doc({
        "doctype": "Consignor Product",
        "email_id": consignor,
        "product_name": product_name,
        "product_sku": sku,
        "sale_price": price,
        "retail_price": price,
        "description": description,
        "qty_on_hand": 0,
    })
    doc.insert()
    return {"name": doc.name}


@frappe.whitelist()
def attach_product_photo(product, file_url, caption=None, as_main=0):
    consignor = require_consignor_user()
    doc = frappe.get_doc("Consignor Product", product)
    if not is_staff() and doc.email_id != consignor:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if frappe.utils.cint(as_main) or not doc.product_image:
        doc.product_image = file_url
    doc.append("photos", {"image": file_url, "caption": caption})
    doc.save()
    return {"name": doc.name, "photos": len(doc.photos)}


@frappe.whitelist()
def create_dropoff(items, dropoff_date=None, notes=None, location_name=None):
    consignor = require_consignor_user()
    if isinstance(items, str):
        items = frappe.parse_json(items)
    if not items:
        frappe.throw(_("Add at least one item."))
    doc = frappe.get_doc({
        "doctype": "Consignor Dropoff",
        "consignor": consignor,
        "dropoff_date": dropoff_date or nowdate(),
        "status": "Pending",
        "notes": notes,
        "location_name": location_name,
        "items_section": [
            {
                "item_description": row.get("item_description"),
                "quantity": row.get("quantity") or 1,
                "estimated_value": row.get("estimated_value"),
                "condition": row.get("condition") or "Good",
            }
            for row in items
        ],
    })
    doc.insert()
    return {"name": doc.name}


@frappe.whitelist()
def create_return(items, return_date=None, remarks=None):
    consignor = require_consignor_user()
    if isinstance(items, str):
        items = frappe.parse_json(items)
    if not items:
        frappe.throw(_("Add at least one item."))
    rows = []
    for row in items:
        product = row.get("product")
        product_name = None
        if product and frappe.db.exists("Consignor Product", product):
            prod = frappe.get_doc("Consignor Product", product)
            if not is_staff() and prod.email_id != consignor:
                frappe.throw(_("Product is not yours."), frappe.PermissionError)
            product_name = prod.product_name
        rows.append({
            "product": product,
            "product_name": product_name,
            "qty": row.get("qty") or 1,
            "reason": row.get("reason"),
        })
    doc = frappe.get_doc({
        "doctype": "Consignor Return",
        "consignor": consignor,
        "return_date": return_date or nowdate(),
        "status": "Draft",
        "remarks": remarks,
        "items": rows,
    })
    doc.insert()
    return {"name": doc.name}
