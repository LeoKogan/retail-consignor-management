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


LEDGER_ORDER = "posting_date asc, posting_time asc, creation asc"
LEDGER_ORDER_DESC = "posting_date desc, posting_time desc, creation desc"


def ledger_sort_key(entry):
	"""Same-day rows follow posting time, then creation."""
	return (
		str(entry.get("posting_date") or ""),
		str(entry.get("posting_time") or ""),
		str(entry.get("creation") or ""),
	)


def sort_ledger_entries(entries, reverse=False):
	return sorted(entries, key=ledger_sort_key, reverse=reverse)


def get_opening_holding(consignor):
	"""Stock that was already on hand before the ledger started, such as migrated opening stock.

	The running holding is current stock minus later movements, so the newest row matches
	what the consignor still has, even when opening stock never wrote a ledger entry.
	"""
	from retail_consignor_management.outlets import get_consignor_holding

	current = get_consignor_holding(consignor)
	moved = sum(
		flt(row.qty)
		for row in frappe.get_all(
			"Consignor Ledger Entry",
			filters={"consignor": consignor},
			fields=["qty"],
			limit_page_length=0,
		)
	)
	return flt(current) - moved


def recalculate_holdings(consignor):
	"""Set the running quantity on each of a consignor's entries, in posting order."""
	holding = get_opening_holding(consignor)
	holdings = {}
	entries = sort_ledger_entries(
		frappe.get_all(
			"Consignor Ledger Entry",
			filters={"consignor": consignor},
			fields=["name", "qty", "qty_holding", "posting_date", "posting_time", "creation"],
			order_by=LEDGER_ORDER,
			limit_page_length=0,
		)
	)
	for entry in entries:
		holding += flt(entry.qty)
		holdings[entry.name] = holding
		if entry.qty_holding is None or flt(entry.qty_holding) != holding:
			frappe.db.set_value(
				"Consignor Ledger Entry", entry.name, "qty_holding", holding, update_modified=False
			)
	return holdings
