# Copyright (c) 2026, Nardo and contributors
"""Payouts and rent in the ERPNext accounts.

Rent is not income. It lowers what the store pays the consignor, so it lowers the cost of their goods.

With stock posting on, a sale already books the consignor's share as cost, and the store owes it on the
Consignment Stock Clearing account:
    payout: clearing account to bank or cash
    rent:   clearing account to cost, so the cost goes down
    loss adjustment (paid):   cost to clearing account (offsetting the Material Issue's debit to clearing)
    gain adjustment (clawback): clearing account to cost (offsetting the Material Receipt's credit to clearing)
Store credit: the Retail Store app moves the credit with its bonus out of the same account, and the bonus is
then moved to cost, because the store pays it.
With stock posting off, a sale books no cost. The payout is the cost, and it is already lower by the rent:
    payout: cost to bank or cash
    rent:   no entry
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.consignment_dropoff import _require_clearing_account, get_company, posting_enabled
from retail_consignor_management.stock import is_historical
from retail_consignor_management.store_credit import get_money_part

SETTINGS = "Consignor Settings"


def is_recorded(doc):
	return bool(cint(frappe.db.get_single_value(SETTINGS, "record_in_accounts"))) and not is_historical(doc)


def _account(company, setting, company_field, label):
	account = frappe.db.get_single_value(SETTINGS, setting) or frappe.db.get_value("Company", company, company_field)
	if not account:
		frappe.throw(
			_("Choose the {0} in Consignor Settings first, so this can be recorded in the accounts.").format(label),
			title=_("Account missing"),
		)
	return account


def get_cost_account(company):
	return _account(company, "consignment_cost_account", "default_expense_account", _("Consignment Cost Account"))


def get_paid_from_account(company, payment_method):
	if payment_method == "Cash":
		return _account(company, "payout_cash_account", "default_cash_account", _("Cash Account for Payouts"))
	bank_account = frappe.db.get_single_value(SETTINGS, "default_payout_bank_account")
	if bank_account:
		ledger = frappe.db.get_value("Bank Account", bank_account, "account")
		if ledger and frappe.db.get_value("Account", ledger, "company") == company:
			return ledger
	return _account(company, "payout_bank_account", "default_bank_account", _("Bank Account for Payouts"))


def get_payout_debit_account(company):
	return _require_clearing_account(company) if posting_enabled() else get_cost_account(company)


def record_payout(payout):
	"""The money part and the bonus. The store credit itself gets its entry from the Retail Store app, against the same account."""
	if not is_recorded(payout):
		return
	company = get_company()
	debit, money, bonus = get_payout_debit_account(company), get_money_part(payout), flt(payout.store_credit_bonus, 2)
	lines = []
	if money > 0:
		lines.append((debit, get_paid_from_account(company, payout.payment_method), money))
	if bonus > 0:
		# The store credit entry took the bonus from the debit account too, but the bonus is the store's cost.
		cost = get_cost_account(company)
		if cost != debit:
			lines.append((cost, debit, bonus))
	remark = _("Consignor payout {0} to {1}") if money > 0 else _("Store credit bonus of consignor payout {0} to {1}")
	_link(payout, _post_lines(company, lines, payout.payout_date, remark.format(payout.name, payout.consignor)))


def record_fee(fee):
	"""Rent and fees lower the cost of the consignor's goods. No income and no invoice."""
	if not is_recorded(fee) or not posting_enabled():
		return
	if flt(fee.gst_amount):
		frappe.throw(_("A fee with GST can't be recorded in the accounts. Set GST (%) to 0."))
	company = get_company()
	_link(
		fee,
		_post(
			company, _require_clearing_account(company), get_cost_account(company), fee.total_amount, fee.posting_date,
			_("Rent or fee {0} deducted from {1}").format(fee.name, fee.consignor),
		),
	)


def record_adjustment(adjustment):
	"""Book shrinkage/loss cost when the store pays for missing or damaged stock, or reverse cost on a count gain clawback.

	With stock posting on, the Stock Entry moves inventory against Consignment Stock Clearing (2220):
	    loss (amount > 0): Material Issue Dr 2220 / Cr Inventory, plus JE Dr Cost / Cr 2220
	                       -> net Dr Cost / Cr Inventory; 2220 keeps the liability owed to the consignor ($0 revenue, $0 GST).
	    gain (amount < 0): Material Receipt Dr Inventory / Cr 2220, plus JE Dr 2220 / Cr Cost
	                       -> net Dr Inventory / Cr Cost; 2220 stays net 0, matching the clawback from their balance.
	With stock posting off, the consignor's balance already reflects the credit or deduction and the payout books the cost.
	"""
	if not is_recorded(adjustment) or not posting_enabled():
		return
	amount = flt(adjustment.get("consignor_amount"), 2)
	if not amount:
		return
	company = get_company()
	clearing, cost = _require_clearing_account(company), get_cost_account(company)
	if amount > 0:
		debit, credit = cost, clearing
		remark = (
			_("Inventory count loss {0} for {1}")
			if adjustment.get("inventory_count")
			else _("Damaged consignment stock {0} for {1}")
		)
	else:
		debit, credit = clearing, cost
		remark = _("Inventory count gain clawback {0} for {1}")
	_link(
		adjustment,
		_post(
			company,
			debit,
			credit,
			abs(amount),
			adjustment.date,
			remark.format(adjustment.name, adjustment.consignor),
		),
	)


def cancel_entry(doc):
	"""Documents from before this was recorded have no entry."""
	if doc.get("journal_entry") and frappe.db.get_value("Journal Entry", doc.journal_entry, "docstatus") == 1:
		entry = frappe.get_doc("Journal Entry", doc.journal_entry)
		entry.flags.ignore_permissions = True
		entry.cancel()


def _post(company, debit, credit, amount, date, remark):
	return _post_lines(company, [(debit, credit, flt(amount, 2))], date, remark)


def _post_lines(company, lines, date, remark):
	"""One Journal Entry for (debit account, credit account, amount) lines, so that one cancellation undoes all."""
	accounts, cost_center = [], frappe.db.get_value("Company", company, "cost_center")
	for debit, credit, amount in lines:
		if amount > 0:
			accounts.append({"account": debit, "debit_in_account_currency": amount, "cost_center": cost_center})
			accounts.append({"account": credit, "credit_in_account_currency": amount, "cost_center": cost_center})
	if not accounts:
		return None
	entry = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": company,
			"posting_date": date,
			"user_remark": remark,
			"accounts": accounts,
		}
	)
	entry.flags.ignore_permissions = True
	entry.insert(ignore_permissions=True)
	entry.submit()
	return entry.name


def _link(doc, entry):
	if entry:
		doc.journal_entry = entry
		frappe.db.set_value(doc.doctype, doc.name, "journal_entry", entry, update_modified=False)


def validate_accounts(settings, company):
	"""Consignor Settings validate."""
	# Retail Store's Store Credit account is also of type Bank, but a liability. Paying from it would add store credit.
	for field, kind, label in (
		("payout_bank_account", {"root_type": "Asset", "account_type": "Bank"}, _("Bank Account for Payouts")),
		("payout_cash_account", {"root_type": "Asset"}, _("Cash Account for Payouts")),
		("consignment_cost_account", {"root_type": "Expense"}, _("Consignment Cost Account")),
	):
		if not settings.get(field):
			continue
		account = frappe.db.get_value("Account", settings.get(field), ["company", "is_group", "root_type", "account_type", "disabled"], as_dict=True)
		if not account or account.company != company or account.is_group or account.disabled or any(account.get(key) != value for key, value in kind.items()):
			frappe.throw(_("{0} must be an enabled {1} account of company {2}, and not a group.").format(label, " ".join(_(value) for value in kind.values()), company))
