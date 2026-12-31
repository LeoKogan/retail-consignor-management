# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate

from retail_consignor_management.accounting import cancel_entry, record_fee
from retail_consignor_management.rent import get_overlapping_rent
from retail_consignor_management.stock import change_account_balance, create_ledger_entry, reverse_balance_postings


class ConsignorFee(Document):
	def validate(self):
		self.set_totals()
		if self.fee_type == "Rent" and not (self.period_start and self.period_end):
			frappe.throw(_("Rent needs the first and last day of the period it is for."))
		if self.period_start and self.period_end and getdate(self.period_end) < getdate(self.period_start):
			frappe.throw(_("The last day of the period is before the first day."))

	def set_totals(self):
		for row in self.get("items"):
			if flt(row.qty) <= 0 or flt(row.rate) < 0:
				frappe.throw(_("{0}: the quantity must be above zero and the price can't be negative.").format(row.description))
			row.amount = flt(flt(row.qty) * flt(row.rate), 2)
		if flt(self.gst_percent) < 0:
			frappe.throw(_("{0} can't be negative.").format(_("GST (%)")))
		self.net_amount = flt(sum(row.amount for row in self.get("items")), 2)
		self.gst_amount = flt(self.net_amount * flt(self.gst_percent) / 100, 2)
		self.total_amount = flt(self.net_amount + self.gst_amount, 2)

	def on_submit(self):
		if flt(self.total_amount) <= 0:
			frappe.throw(_("The total must be above zero."))
		# Locks the consignor before the check, so the same period can't be charged twice at once.
		change_account_balance(self.consignor, -flt(self.total_amount))
		if self.fee_type == "Rent":
			other = get_overlapping_rent(self.consignor, self.period_start, self.period_end, exclude=self.name)
			if other:
				frappe.throw(_("{0} already charges rent for part of this period. Cancel it first.").format(other))
		self.create_ledger_entry()
		record_fee(self)
		balance = flt(frappe.db.get_value("Store Consignor", self.consignor, "account_balance"), 2)
		if balance < 0:
			frappe.msgprint(
				_("The consignor's balance is now {0}. The rest is carried forward and deducted from later sales. The consignor is not billed.").format(
					f"-${-balance:,.2f}"
				)
			)

	def on_cancel(self):
		"""Give back only the fee that was posted. The ledger keeps both the charge and its reversal."""
		reverse_balance_postings(self, lambda entry_type: f"Cancelled: {self.get_description()}")
		# The journal entry is checked on its own; cancelling an already cancelled one does nothing.
		cancel_entry(self)

	def create_ledger_entry(self, cancelled=False):
		remarks = self.get_description()
		amount = flt(self.total_amount)
		create_ledger_entry(
			consignor=self.consignor,
			entry_type="Fee",
			amount=amount if cancelled else -amount,
			reference_doctype=self.doctype,
			reference_name=self.name,
			remarks=f"Cancelled: {remarks}" if cancelled else remarks,
			posting_date=None if cancelled else self.posting_date,
		)

	def get_description(self):
		text = "Rent" if self.fee_type == "Rent" else ", ".join(row.description for row in self.get("items"))
		if self.period_start and self.period_end:
			text += f", {self.period_start} to {self.period_end}"
		return text


def get_fees_since_last_payout(consignor, payout=None):
	"""Fees taken off the balance after the previous payout, less the ones given back."""
	paid = set(
		frappe.get_all(
			"Consignor Payout", filters={"consignor": consignor, "docstatus": 1}, pluck="name", limit_page_length=0
		)
	) - {payout}
	entries = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "entry_type": ["in", ["Payout", "Store Credit", "Fee"]]},
		fields=["entry_type", "amount", "creation", "reference_name"],
		limit_page_length=0,
	)
	# A payout counts from the moment it was submitted, which is when its ledger entry was made.
	since = max((e.creation for e in entries if e.entry_type != "Fee" and e.reference_name in paid), default=None)
	taken = sum(flt(e.amount) for e in entries if e.entry_type == "Fee" and (since is None or e.creation > since))
	return flt(-taken, 2) or 0
