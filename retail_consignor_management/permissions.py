# koganyyc01 / 2026-09-05 — consignor portal roles
# Copyright (c) 2026, Nardo and contributors

import frappe


# Store Manager = Consignor Manager (Desk/portal staff with full powers)
# Sales Associate = limited floor staff
MANAGER_ROLES = ("System Manager", "Consignor Manager", "Store Manager", "Sales Store Manager")
# Only these roles create and approve returns and inventory adjustments.
CONSIGNMENT_MANAGER_ROLES = ("System Manager", "Consignor Manager")
ASSOCIATE_ROLES = ("Sales Associate", "Store Associate")
STAFF_ROLES = MANAGER_ROLES + ASSOCIATE_ROLES  # anyone who can pick a consignor / work the floor

CONSIGNOR_FIELD = {
    "Store Consignor": "name",
    "Consignor Product": "email_id",
    "Consignor Dropoff": "consignor",
    "Consignor Sales Report": "email_id",
    "Consignor Return": "consignor",
    "Consignor Ledger Entry": "consignor",
    "Consignor Fee": "consignor",
    "Consignor Adjustment": "consignor",
    "Consignor Product Sale": "consignor_external_id",
}


def _roles(user=None):
    user = user or frappe.session.user
    if not user or user == "Guest":
        return set()
    return set(frappe.get_roles(user))


def is_manager(user=None):
    user = user or frappe.session.user
    if user == "Administrator":
        return True
    return bool(_roles(user).intersection(MANAGER_ROLES))


def is_consignment_manager(user=None):
    user = user or frappe.session.user
    return user == "Administrator" or bool(_roles(user).intersection(CONSIGNMENT_MANAGER_ROLES))


def can_move_stock(user=None):
    """Store managers and consignor managers approve drop-offs and make returns and transfers."""
    return is_manager(user)


def is_associate(user=None):
    user = user or frappe.session.user
    if user == "Administrator":
        return False
    roles = _roles(user)
    if roles.intersection(MANAGER_ROLES):
        return False
    return bool(roles.intersection(ASSOCIATE_ROLES))


def is_staff(user=None):
    """Manager or sales associate — can use consignor picker / work on behalf of a consignor."""
    user = user or frappe.session.user
    if user == "Administrator":
        return True
    if user == "Guest":
        return False
    return bool(_roles(user).intersection(STAFF_ROLES))


def check_app_permission():
    """Show the Desk app to staff only, so consignors are not sent to Desk after login."""
    user = frappe.session.user
    return is_staff(user) and frappe.db.get_value("User", user, "user_type") == "System User"


def get_website_user_home_page(user):
    if "Consignor" in _roles(user) and frappe.db.get_value("User", user, "user_type") == "Website User":
        return "consignor/home"
    return None


def send_consignor_to_portal():
    """Hook: before_request. A consignor who follows a Desk link lands on the portal, not on an error page."""
    request = frappe.local.request
    path = request.path.rstrip("/")
    if request.method != "GET" or not (path in ("/desk", "/app", "/apps") or path.startswith(("/desk/", "/app/"))):
        return
    user = frappe.session.user
    if not is_staff(user) and get_website_user_home_page(user):
        from werkzeug.exceptions import HTTPException
        from werkzeug.utils import redirect

        raise HTTPException(response=redirect("/consignor/home"))


def get_store_consignor_for_user(user=None):
    user = user or frappe.session.user
    if not user or user == "Guest":
        return None
    name = frappe.db.get_value("Store Consignor", {"portal_user": user}, "name")
    if name:
        return name
    return frappe.db.get_value("Store Consignor", {"owner": user}, "name")


def _pqc(doctype, user):
    user = user or frappe.session.user
    if is_staff(user):
        return ""
    if "Consignor" not in frappe.get_roles(user):
        return ""
    consignor = get_store_consignor_for_user(user)
    if not consignor:
        return "1=0"
    field = CONSIGNOR_FIELD.get(doctype)
    if not field:
        return "1=0"
    esc_c = frappe.db.escape(consignor)
    esc_u = frappe.db.escape(user)
    if doctype == "Store Consignor":
        return "(`name` = {0} or `portal_user` = {1} or `owner` = {1})".format(esc_c, esc_u)
    return "`{0}` = {1}".format(field, esc_c)


def get_permission_query_conditions(user):
    return _pqc("Store Consignor", user)


def pqc_store_consignor(user):
    return _pqc("Store Consignor", user)


def pqc_product(user):
    return _pqc("Consignor Product", user)


def pqc_dropoff(user):
    return _pqc("Consignor Dropoff", user)


def pqc_sales_report(user):
    return _pqc("Consignor Sales Report", user)


def pqc_return(user):
    return _pqc("Consignor Return", user)


def pqc_ledger(user):
    return _pqc("Consignor Ledger Entry", user)


def pqc_fee(user):
    return _pqc("Consignor Fee", user)


def pqc_product_sale(user):
    return _pqc("Consignor Product Sale", user)


def pqc_adjustment(user):
    return _pqc("Consignor Adjustment", user)


def has_permission(doc, user=None, ptype=None):
    user = user or frappe.session.user
    if is_staff(user):
        return True
    if "Consignor" not in frappe.get_roles(user):
        return True
    consignor = get_store_consignor_for_user(user)
    if not consignor:
        return False
    doctype = doc.doctype if hasattr(doc, "doctype") else doc.get("doctype")
    field = CONSIGNOR_FIELD.get(doctype)
    if not field:
        return False
    if doctype == "Store Consignor":
        name = doc.name if hasattr(doc, "name") else doc.get("name")
        portal = doc.get("portal_user") if hasattr(doc, "get") else getattr(doc, "portal_user", None)
        owner = doc.get("owner") if hasattr(doc, "get") else getattr(doc, "owner", None)
        return name == consignor or portal == user or owner == user
    value = doc.get(field) if hasattr(doc, "get") else getattr(doc, field, None)
    return value == consignor
