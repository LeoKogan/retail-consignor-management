# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


class ConsignorLedgerEntry(Document):
	def before_insert(self):
		# Keep a running on-hand balance per consignor after this movement.
		prev = frappe.db.sql(
			"""
			select qty_holding
			from `tabConsignor Ledger Entry`
			where consignor=%s
			order by posting_date desc, creation desc
			limit 1
			""",
			(self.consignor,),
		)
		prev_holding = flt(prev[0][0]) if prev else 0
		# If older rows lack qty_holding, fall back to sum of movement qty
		if not prev and frappe.db.exists("DocType", "Consignor Ledger Entry"):
			prev_holding = flt(
				frappe.db.sql(
					"select coalesce(sum(qty),0) from `tabConsignor Ledger Entry` where consignor=%s",
					(self.consignor,),
				)[0][0]
			)
		self.qty_holding = prev_holding + flt(self.qty)
