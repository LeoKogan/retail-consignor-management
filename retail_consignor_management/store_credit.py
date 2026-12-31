"""A consignor's store credit.

The Retail Store app holds the balance, on the consignor's Customer record, so that credit from a
payout can be spent at the till. Store Consignor.store_credit only shows that balance.
"""

import frappe
from frappe import _
from frappe.utils import flt

ENTRY = "Store Credit Entry"

# Names on the portal, by entry type in the Retail Store app.
USE_LABELS = {
	"Added": "Added",
	"Removed": "Taken back",
	"Sale": "Spent in store",
	"Return": "Refunded to store credit",
	"Reversal": "Correction",
}


def set_choice(doc):
	"""How much of a payout is taken as store credit: nothing, a percentage or all of it.

	All of it always has the payment method Store Credit. For a part, the method pays the rest."""
	percent = flt(doc.get("store_credit_percent"), 2)
	if percent < 0 or percent > 100:
		frappe.throw(_("Store Credit (%) must be between 0 and 100."))
	if doc.payment_method == "Store Credit" or doc.payout_as_store_credit:
		if 0 < percent < 100:
			frappe.throw(_("Choose how to pay the other {0}%, or take all of it as store credit.").format(flt(100 - percent, 2)))
		percent = 100
	doc.store_credit_percent = percent
	doc.payout_as_store_credit = int(percent == 100)
	if percent == 100:
		doc.payment_method = "Store Credit"


def get_split(amount, percent, bonus_percent):
	"""(part taken as store credit, its bonus). Only that part gets the bonus."""
	credit = flt(flt(amount) * flt(percent) / 100, 2)
	return credit, flt(credit * flt(bonus_percent) / 100, 2)


def get_credit_part(payout):
	"""The part taken as store credit, before the bonus. Payouts from before parts existed are all or nothing."""
	return flt(payout.payout_amount if payout.payout_as_store_credit else payout.get("store_credit_amount"), 2)


def get_money_part(payout):
	return flt(flt(payout.payout_amount) - get_credit_part(payout), 2)


def _retail():
	try:
		from retail_store import store_credit
	except ImportError:
		frappe.throw(_("Store credit needs a newer version of the Retail Store app. Update that app first."))
	return store_credit


def ensure_customer(consignor):
	"""The consignor's Customer record. Finds it by email, or makes one."""
	details = frappe.db.get_value(
		"Store Consignor",
		consignor,
		["customer", "brand_name", "first_name", "last_name", "email_id"],
		as_dict=True,
		for_update=True,
	)
	if details.customer:
		return details.customer
	customer = _find_customer(details.email_id) or _make_customer(consignor, details)
	frappe.db.set_value("Store Consignor", consignor, "customer", customer, update_modified=False)
	move_old_credit(consignor, customer)
	return customer


def _find_customer(email):
	"""The one customer with this email, unless it is another consignor's or a till's walk-in customer."""
	if not email:
		return None
	names = frappe.get_all("Customer", filters={"email_id": email, "disabled": 0}, pluck="name")
	if len(names) != 1 or frappe.db.exists("Store Consignor", {"customer": names[0]}):
		return None
	return None if _retail().is_walk_in_customer(names[0]) else names[0]


def _make_customer(consignor, details):
	person = " ".join(part for part in (details.first_name, details.last_name) if part)
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": details.brand_name or person or consignor,
			"customer_type": "Individual",
			"customer_group": _default("Customer Group", "customer_group"),
			"territory": _default("Territory", "territory"),
			"email_id": details.email_id,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _default(doctype, field):
	value = frappe.db.get_single_value("Selling Settings", field) or frappe.db.get_value(
		doctype, {"is_group": 0}, "name", order_by="lft asc"
	)
	if not value:
		frappe.throw(_("Set a default Customer Group and Territory in Selling Settings first."))
	return value


def move_old_credit(consignor, customer):
	"""Credit from before the consignor had a Customer record moves to the shared balance once."""
	old = flt(frappe.db.get_value("Store Consignor", consignor, "store_credit"), 2)
	if old > 0:
		_retail().add_credit(
			customer, old, reference_doctype="Store Consignor", reference_name=consignor,
			remarks=_("Store credit from before the balance was shared with the till"),
		)
	else:
		show_balance(consignor, customer)


def show_balance(consignor, customer):
	frappe.db.set_value(
		"Store Consignor", consignor, "store_credit", _retail().get_balance(customer), update_modified=False
	)


def on_credit_entry(doc, method=None):
	"""Store Credit Entry on_submit: every change of the balance shows on the consignor."""
	for consignor in frappe.get_all("Store Consignor", filters={"customer": doc.customer}, pluck="name"):
		show_balance(consignor, doc.customer)


def set_balance_field(doc):
	"""Store Consignor validate: the balance is worked out, never typed."""
	before = None if doc.is_new() else doc.get_doc_before_save()
	old_customer = before.customer if before else None
	old_credit = flt(before.store_credit) if before else 0
	if doc.customer == old_customer:
		doc.store_credit = _retail().get_balance(doc.customer) if doc.customer else old_credit
		return
	if doc.customer:
		if _retail().is_walk_in_customer(doc.customer):
			frappe.throw(_("{0} is a till's walk-in customer. Choose the consignor's own customer.").format(doc.customer))
		other = frappe.db.get_value(
			"Store Consignor", {"customer": doc.customer, "name": ["!=", doc.name or ""]}, "name"
		)
		if other:
			frappe.throw(_("Customer {0} already belongs to consignor {1}.").format(doc.customer, other))
	# on_update moves credit that was never on a customer, or shows the new customer's balance.
	doc.store_credit = 0 if old_customer else old_credit
	doc.flags.customer_changed = bool(doc.customer)


def after_consignor_saved(doc):
	if doc.flags.pop("customer_changed", None):
		move_old_credit(doc.name, doc.customer)
		doc.store_credit = frappe.db.get_value("Store Consignor", doc.name, "store_credit")


def add_payout(payout):
	from retail_consignor_management.accounting import get_company, get_payout_debit_account, is_recorded

	if is_recorded(payout):
		company = get_company()
		payout.credit_debit_account = get_payout_debit_account(company)
		frappe.db.set_value(
			payout.doctype, payout.name, "credit_debit_account", payout.credit_debit_account, update_modified=False
		)
		accounts = {"company": company, "offset_account": payout.credit_debit_account}
	else:
		accounts = {}  # Retail Store uses its own default account
	_retail().add_credit(
		ensure_customer(payout.consignor),
		flt(payout.total_credit_applied, 2),
		reference_doctype=payout.doctype,
		reference_name=payout.name,
		remarks=_("Consignor payout {0}").format(payout.name),
		**accounts,
	)


def take_back_payout(payout, amount=None):
	"""Undo add_payout. Stops with a message when the credit is already spent."""
	entry = frappe.db.get_value(
		ENTRY,
		{"reference_doctype": payout.doctype, "reference_name": payout.name, "entry_type": "Added", "docstatus": 1},
		["customer", "company"],
		as_dict=True,
	)
	# The credit entry keeps pointing at the cancelled payout.
	payout.ignore_linked_doctypes = [*(payout.get("ignore_linked_doctypes") or []), ENTRY]
	_retail().add_credit(
		entry.customer if entry else ensure_customer(payout.consignor),
		-flt(payout.total_credit_applied if amount is None else amount, 2),
		reference_doctype=payout.doctype,
		reference_name=payout.name,
		remarks=_("Consignor payout {0} was cancelled").format(payout.name),
		company=entry.company if entry else None,
		offset_account=payout.get("credit_debit_account"),
	)


def get_uses(customer, limit=20):
	"""The latest changes of the balance, for the portal. Staff remarks are left out."""
	if not customer or not frappe.db.exists("DocType", ENTRY):
		return []
	rows = frappe.get_all(
		ENTRY,
		filters={"customer": customer, "docstatus": 1},
		fields=["posting_date", "entry_type", "amount", "reference_doctype", "reference_name"],
		order_by="posting_date desc, creation desc",
		limit_page_length=limit,
	)
	for row in rows:
		row.label = USE_LABELS.get(row.entry_type, row.entry_type)
		if row.reference_doctype == "Consignor Payout":
			row.label = "Payout" if flt(row.amount) > 0 else "Payout cancelled"
		elif row.reference_doctype == "Store Consignor":
			row.label = "Earlier balance"
			row.reference_name = None
	return rows
