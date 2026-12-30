import frappe

from retail_consignor_management import portal_lists as lists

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
        fields=["name", "docstatus", "payout_date", "payout_amount", "fees_deducted", "amount_before_fees", "payment_method", "status", "cheque_number", "payout_as_store_credit", "store_credit_amount", "store_credit_bonus", "total_credit_applied", "batch_payout", "source_report"],
        order_by="payout_date desc, creation desc",
        limit_page_length=0,
    )
    for payout in context.payouts:
        payout.money = get_money_part(payout)

    for payout in context.payouts:
        payout.portal_status = "Cancelled" if payout.docstatus == 2 else (payout.status or "Pending")
        payout.sales_share = (payout.amount_before_fees if payout.fees_deducted else payout.payout_amount) or 0
        payout.paid_by = payment_details(payout)

    statuses = [s for s in lists.options("Consignor Payout", "status") if s != "Draft"]
    methods = lists.options("Consignor Payout", "payment_method")
    for payout in context.payouts:
        if payout.portal_status not in statuses:
            statuses.append(payout.portal_status)
        if payout.payment_method and payout.payment_method not in methods:
            methods.append(payout.payment_method)

    columns = [
        lists.column("reference", "Payout", lambda p: p.name),
        lists.column("date", "Date", lambda p: str(p.payout_date or "")),
        lists.column("status", "Status", lambda p: p.portal_status),
        lists.column("paid_by", "Paid by", lambda p: p.paid_by),
        lists.column("sales_share", "Sales share", lambda p: p.sales_share, numeric=True),
        lists.column("fees", "Less rent and fees", lambda p: p.fees_deducted if p.fees_deducted else None, numeric=True),
        lists.column("amount", "Payout", lambda p: p.payout_amount or 0, numeric=True),
    ]
    context.payouts, filtered = lists.apply(
        context, context.payouts, path="/consignor-payout", kind="payouts", consignor=consignor,
        filters=lists.dates(lambda p: p.payout_date) + [
            lists.choice("status", "Status", statuses, lambda p: p.portal_status),
            lists.choice("payment_method", "Paid by", methods, lambda p: p.payment_method),
            lists.search("reference", "Reference", lambda p: [p.name, p.cheque_number, p.batch_payout, p.source_report],
                         "Payout, cheque or report"),
        ],
        columns=columns, default_sort=("date", "desc"),
        preserved={"name": context.focus_name} if context.focus_name else {},
    )
    context.payout_total = round(sum(p.payout_amount or 0 for p in filtered if p.docstatus == 1), 2)


def payment_details(p):
    value = p.payment_method or ""
    if p.payment_method == "Cheque" and p.cheque_number:
        value += " " + str(p.cheque_number)
    if p.total_credit_applied:
        if p.money > 0:
            value += " ${:,.2f}".format(p.money)
        value += "; " if value else ""
        if p.money > 0:
            value += "and store credit "
        value += "${:,.2f}".format(p.total_credit_applied)
        if p.store_credit_bonus:
            value += ", with a ${:,.2f} bonus".format(p.store_credit_bonus)
    return value
