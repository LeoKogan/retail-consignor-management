# koganyyc01 portal-experience-v1
import frappe
from frappe.utils import cint, flt
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.email_thread import get_email_thread
from retail_consignor_management.store_credit import get_uses
from retail_consignor_management.permissions import is_manager, is_staff
from retail_consignor_management.portal import require_consignor_user, apply_portal_context

def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.doc = frappe.get_doc("Store Consignor", consignor) if consignor else None
    context.emails = []
    context.can_see_emails = is_manager() or not is_staff()
    if consignor and context.can_see_emails:
        context.emails = get_email_thread(
            consignor, consignor_email=None if is_staff() else (context.doc.email_id or "")
        )
    if not consignor:
        return
    context.store_credit_enabled = cint(
        frappe.db.get_single_value("Consignor Settings", "enable_store_credit")
    )
    context.credit_uses = get_uses(context.doc.customer)
    context.rate = get_consignor_rate(frappe._dict(email_id=consignor))
    products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor},
        fields=["qty_on_hand", "product_sell_price"],
        limit_page_length=0,
    )
    context.stock_qty = sum(cint(p.qty_on_hand) for p in products)
    context.stock_value = sum(cint(p.qty_on_hand) * flt(p.product_sell_price) for p in products)
    website = (context.doc.website or "").strip()
    if website and "://" not in website:
        website = "https://" + website
    context.website_url = website if website.lower().startswith(("https://", "http://")) else None
