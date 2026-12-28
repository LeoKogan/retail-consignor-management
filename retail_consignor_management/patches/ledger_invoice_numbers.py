import frappe


def execute():
	"""Give earlier sales in the ledger their invoice or receipt number."""
	frappe.db.sql(
		"""update `tabConsignor Ledger Entry` set invoice_number = reference_name
		where reference_doctype in ('POS Invoice', 'Sales Invoice') and ifnull(invoice_number, '') = ''"""
	)
	frappe.db.sql(
		"""update `tabConsignor Ledger Entry` entry
		join `tabConsignor Product Sale` sale on sale.name = entry.reference_name
		set entry.invoice_number = sale.sale_receipt_number
		where entry.reference_doctype = 'Consignor Product Sale' and ifnull(entry.invoice_number, '') = ''"""
	)
