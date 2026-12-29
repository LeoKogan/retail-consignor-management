import frappe

from retail_consignor_management.portal import apply_portal_context, require_consignor_user
from retail_consignor_management.store_credit import get_money_part


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.focus_name = (frappe.form_dict.get("name") or "").strip()
    context.payouts = []
    if not consignor or not context.can_see_ledger:
        return
    # Drafts are not payments yet. Bank details stay out of the portal.
    context.payouts = frappe.get_all(
        "Consignor Payout",
        filters={
            "consignor": consignor,
            "docstatus": ["in", [1, 2]],
            **({"name": context.focus_name} if context.focus_name else {}),
        },
        fields=["name", "docstatus", "payout_date", "payout_amount", "fees_deducted", "amount_before_fees", "payment_method", "status", "cheque_number", "payout_as_store_credit", "store_credit_amount", "store_credit_bonus", "total_credit_applied"],
        order_by="payout_date desc, creation desc",
        limit_page_length=100,
    )
    for payout in context.payouts:
        payout.money = get_money_part(payout)
