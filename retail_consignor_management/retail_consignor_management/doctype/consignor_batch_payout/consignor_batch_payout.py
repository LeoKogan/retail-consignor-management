import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout import (
	validate_payout_allowed,
)
from retail_consignor_management.store_credit import get_split, set_choice


# Payment methods of a consignor -> the ones payouts and the bank files use.
PAYOUT_METHODS = {"e-transfer": "e-Transfer", "EFT": "Direct Deposit", "CASH": "Cash"}


def get_payout_method(method):
	return PAYOUT_METHODS.get(method, method) or "e-Transfer"


def get_own_choice(consignor):
	"""The consignor's payment method, and the part of a payout they want as store credit."""
	own = frappe.db.get_value("Store Consignor", consignor, ["payment_method", "store_credit_percent"], as_dict=True)
	return as_payout_choice(own)


def as_payout_choice(consignor):
	method = get_payout_method(consignor.payment_method)
	if method == "Store Credit":
		percent = 100
	elif cint(frappe.db.get_single_value("Consignor Settings", "enable_store_credit")):
		percent = flt(consignor.store_credit_percent)
	else:
		percent = 0  # paid in money until store credit payouts are on again
	return frappe._dict(
		payment_method="Store Credit" if percent == 100 else method,
		store_credit_percent=percent,
		payout_as_store_credit=int(percent == 100),
	)


@frappe.whitelist()
def get_payout_choice(consignor):
	"""Fills in a new payout."""
	frappe.has_permission("Consignor Payout", "create", throw=True)
	return get_own_choice(consignor)


class ConsignorBatchPayout(Document):
	def validate(self):
		self.set_payment_methods()
		self.validate_payout_lines()
		self.calculate_totals()

	def validate_payout_lines(self):
		"""Every line, including lines added by hand, must be a real payout (issue #40).

		The automatic list only picks enabled consignors with a balance of at least $0.01, but a
		hand-added line skipped the amount checks. Each line is checked again on submit, because the
		balance may have changed since the batch was saved. A hand-added line can still pay the
		final positive balance of a consignor who has left.
		"""
		paid = {}
		for row in self.consignors:
			validate_payout_allowed(row.consignor, row.payout_amount, paid.get(row.consignor, 0))
			paid[row.consignor] = flt(paid.get(row.consignor, 0)) + flt(row.payout_amount)

	def set_payment_methods(self):
		"""An empty method is the consignor's own. Store Credit always means the credit is added."""
		for row in self.consignors:
			if not row.payment_method and not row.payout_as_store_credit:
				own = get_own_choice(row.consignor)
				row.payment_method = own.payment_method
				if not flt(row.store_credit_percent):
					row.store_credit_percent = own.store_credit_percent
			row.payment_method = get_payout_method(row.payment_method)
			set_choice(row)

	def calculate_totals(self):
		"""Calculate batch totals from child table."""
		settings = frappe.get_single("Consignor Settings")
		bonus_percent = flt(settings.store_credit_bonus_percent) if settings.enable_store_credit else 0

		total_cash = 0
		total_credit = 0
		total_bonus = 0
		total_payout = 0

		for row in self.consignors:
			payout = flt(row.payout_amount)

			credit, bonus = get_split(payout, row.store_credit_percent, bonus_percent)
			row.store_credit_amount = credit
			row.store_credit_bonus = bonus
			row.total_credit_amount = credit + bonus
			total_credit += credit
			total_bonus += bonus
			total_cash += payout - credit

			total_payout += payout

		self.total_cash_payout = total_cash
		self.total_store_credit = total_credit
		self.total_bonus_amount = total_bonus
		self.total_payout_amount = total_payout
		self.total_consignors = len(self.consignors)

	def on_submit(self):
		"""Create individual payouts for each consignor."""
		self.status = "Pending"

		for row in self.consignors:
			self.create_payout(row)

		self.status = "Processed"
		frappe.db.set_value("Consignor Batch Payout", self.name, "status", "Processed")

	def create_payout(self, row):
		"""Create individual Consignor Payout from batch item."""
		payout = frappe.get_doc({
			"doctype": "Consignor Payout",
			"consignor": row.consignor,
			"payout_amount": row.payout_amount,
			"payout_date": self.posting_date,
			"payment_method": get_payout_method(row.payment_method),
			"payout_as_store_credit": row.payout_as_store_credit,
			"store_credit_percent": row.store_credit_percent,
			"batch_payout": self.name,
		})

		payout.insert(ignore_permissions=True)
		payout.submit()

		row.payout_reference = payout.name
		frappe.db.set_value(
			"Consignor Batch Payout Item",
			row.name,
			"payout_reference",
			payout.name,
		)

	def on_cancel(self):
		"""Cancel all associated payouts."""
		for row in self.consignors:
			if row.payout_reference:
				payout = frappe.get_doc("Consignor Payout", row.payout_reference)
				if payout.docstatus == 1:
					payout.cancel()

		self.db_set("status", "Cancelled")


@frappe.whitelist()
def fetch_eligible_consignors(minimum_balance=0):
	"""Consignors with a balance above zero that reaches the minimum."""
	if not frappe.has_permission("Consignor Batch Payout", "create"):
		frappe.throw("Not permitted", frappe.PermissionError)

	minimum_balance = flt(minimum_balance)

	consignors = frappe.get_all(
		"Store Consignor",
		filters={
			"enabled": 1,
			"account_balance": [">=", max(minimum_balance, 0.01)],
		},
		fields=["name", "brand_name", "account_balance", "payment_method", "store_credit_percent"],
		order_by="account_balance desc",
	)

	return [{
		"consignor": c.name,
		"consignor_name": c.brand_name,
		"account_balance": c.account_balance,
		"payout_amount": c.account_balance,
		**as_payout_choice(c),
	} for c in consignors]
