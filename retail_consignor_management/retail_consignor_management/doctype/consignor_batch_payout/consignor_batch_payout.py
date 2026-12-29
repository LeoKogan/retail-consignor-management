import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, today


# Payment methods of a consignor -> the ones payouts and the bank files use.
PAYOUT_METHODS = {"e-transfer": "e-Transfer", "EFT": "Direct Deposit", "CASH": "Cash"}


def get_payout_method(method):
	return PAYOUT_METHODS.get(method, method) or "e-Transfer"


class ConsignorBatchPayout(Document):
	def validate(self):
		self.set_payment_methods()
		self.calculate_totals()

	def set_payment_methods(self):
		"""An empty method is the consignor's own. Store Credit always means the credit is added."""
		for row in self.consignors:
			row.payment_method = get_payout_method(
				row.payment_method or frappe.db.get_value("Store Consignor", row.consignor, "payment_method")
			)
			if row.payment_method == "Store Credit":
				row.payout_as_store_credit = 1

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

			if row.payout_as_store_credit:
				bonus = payout * bonus_percent / 100
				row.store_credit_bonus = bonus
				row.total_credit_amount = payout + bonus
				row.payment_method = "Store Credit"
				total_credit += payout
				total_bonus += bonus
			else:
				row.store_credit_bonus = 0
				row.total_credit_amount = 0
				total_cash += payout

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
			"batch_payout": self.name,
		})

		if row.payout_as_store_credit:
			payout.payout_as_store_credit = 1
			payout.store_credit_bonus = row.store_credit_bonus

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
		fields=["name", "brand_name", "account_balance", "payment_method"],
		order_by="account_balance desc",
	)

	return [{
		"consignor": c.name,
		"consignor_name": c.brand_name,
		"account_balance": c.account_balance,
		"payout_amount": c.account_balance,
		"payment_method": get_payout_method(c.payment_method),
		"payout_as_store_credit": int(c.payment_method == "Store Credit"),
	} for c in consignors]
