# koganyyc01 portal-experience-v1
import frappe
from frappe.utils import cint, flt
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.email_thread import get_email_thread
from retail_consignor_management.store_credit import get_uses
from retail_consignor_management.permissions import is_manager, is_staff
from retail_consignor_management.statuses import effective_status, get_status_display
from retail_consignor_management.outlets import apply_warehouse_stock
from retail_consignor_management.portal import require_consignor_user, apply_portal_context, list_store_consignors

def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    if is_staff():
        context.status_filter_enabled = True
        context.show_terminated = str(frappe.form_dict.get("show_terminated") or "") == "1"
        visible = []
        for row in list_store_consignors(include_status=True):
            row["is_terminated"] = effective_status(row) == "Terminated"
            # A direct link to a terminated consignor still opens that consignor.
            # Keep only that current selection visible unless staff show all terminated ones.
            if not row["is_terminated"] or context.show_terminated or row.name == consignor:
                visible.append(row)
        context.consignor_list = visible
    context.doc = frappe.get_doc("Store Consignor", consignor) if consignor else None
    if context.doc:
        context.consignor_status_display = get_status_display(context.doc)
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
        fields=["name", "item", "qty_on_hand", "product_sell_price", "has_variants"],
        limit_page_length=0,
    )
    products = apply_warehouse_stock([p for p in products if not p.has_variants])
    context.stock_qty = sum(cint(p.qty_on_hand) for p in products)
    context.stock_value = sum(cint(p.qty_on_hand) * flt(p.product_sell_price) for p in products)
    website = (context.doc.website or "").strip()
    if website and "://" not in website:
        website = "https://" + website
    context.website_url = website if website.lower().startswith(("https://", "http://")) else None
