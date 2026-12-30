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
# Legacy portal role. Treated exactly like Consignor in every access check.
CONSIGNOR_ROLES = ("Consignor", "Consignor User")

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
    "Consignor Payout": "consignor",
}

# Personal data that only staff may read. Consignors never list these.
STAFF_ONLY_DOCTYPES = (
    "Consignor Applicant",
    "Consignor Batch Payout",
)

BANK_PERMLEVEL = 1
BANK_FIELDS = {
    "Store Consignor": ("bank_account_number", "bank_institution_number", "bank_transit_number"),
    "Consignor Applicant": ("bank_account_number", "bank_institution_number", "bank_transit_number"),
    "Consignor Payout": ("bank_account", "bank_institution", "bank_transit"),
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


def is_consignor(user=None):
    """True for the Consignor role and the legacy Consignor User role."""
    user = user or frappe.session.user
    if not user or user in ("Guest", "Administrator"):
        return False
    if is_staff(user):
        return False
    return bool(_roles(user).intersection(CONSIGNOR_ROLES))


def check_app_permission():
    """Show the Desk app to staff only, so consignors are not sent to Desk after login."""
    user = frappe.session.user
    return is_staff(user) and frappe.db.get_value("User", user, "user_type") == "System User"


def get_website_user_home_page(user):
    if is_consignor(user) and frappe.db.get_value("User", user, "user_type") == "Website User":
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


def _doc_doctype(doc):
    if doc is None:
        return None
    if isinstance(doc, str):
        return doc
    if hasattr(doc, "doctype"):
        return doc.doctype
    if hasattr(doc, "get"):
        return doc.get("doctype")
    return None


def _doc_value(doc, field):
    if hasattr(doc, "get"):
        return doc.get(field)
    return getattr(doc, field, None)


def _pqc(doctype, user):
    """List filter. Staff see every row. A consignor sees only their own. Everyone else sees none."""
    user = user or frappe.session.user
    if is_staff(user):
        return ""
    if doctype in STAFF_ONLY_DOCTYPES or not is_consignor(user):
        return "1=0"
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


def pqc_payout(user):
    return _pqc("Consignor Payout", user)


def pqc_applicant(user):
    return _pqc("Consignor Applicant", user)


def pqc_batch_payout(user):
    return _pqc("Consignor Batch Payout", user)


def has_permission(doc, user=None, ptype=None):
    """Single-document check. Staff keep today's access. Everyone else is denied unless they own the row."""
    user = user or frappe.session.user
    if is_staff(user):
        return True
    doctype = _doc_doctype(doc)
    if doctype in STAFF_ONLY_DOCTYPES or not is_consignor(user):
        return False
    consignor = get_store_consignor_for_user(user)
    if not consignor:
        return False
    field = CONSIGNOR_FIELD.get(doctype)
    if not field:
        return False
    if doctype == "Store Consignor":
        name = doc.name if hasattr(doc, "name") else _doc_value(doc, "name")
        portal = _doc_value(doc, "portal_user")
        owner = _doc_value(doc, "owner")
        return name == consignor or portal == user or owner == user
    return _doc_value(doc, field) == consignor


def can_read_bank_details(doctype, doc=None, user=None):
    """Bank account, transit and institution numbers: staff, or the owning consignor."""
    user = user or frappe.session.user
    if is_staff(user):
        return True
    if doctype == "Consignor Applicant" or doctype == "Consignor Batch Payout":
        return False
    if not is_consignor(user) or doc is None:
        return False
    return has_permission(doc, user=user, ptype="read")
