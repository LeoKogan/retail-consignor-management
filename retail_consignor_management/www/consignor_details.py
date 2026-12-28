# koganyyc01 portal-experience-v1
import frappe
from retail_consignor_management.email_thread import get_email_thread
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
