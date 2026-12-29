# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


INVOICES = ("POS Invoice", "Sales Invoice")


def get_invoice_number(doctype, name):
	"""The number on the customer's receipt. Closing a till merges its POS Invoices, but each keeps its own."""
	if doctype in INVOICES:
		return name
	if doctype == "Consignor Product Sale" and name:
		return frappe.db.get_value(doctype, name, "sale_receipt_number")
	return None


class ConsignorLedgerEntry(Document):
	def before_insert(self):
		self.invoice_number = get_invoice_number(self.reference_doctype, self.reference_name)

	def after_insert(self):
		# Bulk backfill recalculates running quantities once per consignor at the end,
		# instead of rereading the whole ledger after every inserted entry.
		if frappe.flags.get("consignor_backfill"):
			return
		# An entry can be backdated, which changes the balance of every later entry.
		self.qty_holding = recalculate_holdings(self.consignor).get(self.name)


def recalculate_holdings(consignor):
	"""Set the running quantity on each of a consignor's entries, in posting order."""
	holding = 0
	holdings = {}
	for entry in frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor},
		fields=["name", "qty", "qty_holding"],
		order_by="posting_date asc, creation asc",
		limit_page_length=0,
	):
		holding += flt(entry.qty)
		holdings[entry.name] = holding
		if entry.qty_holding is None or flt(entry.qty_holding) != holding:
			frappe.db.set_value(
				"Consignor Ledger Entry", entry.name, "qty_holding", holding, update_modified=False
			)
	return holdings
