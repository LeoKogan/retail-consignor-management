import frappe


def execute():
	"""Give products that customers brought back their own name in the ledger. They were recorded as sales."""
	for doctype in ("POS Invoice", "Sales Invoice"):
		# The remark is how the sales report finds the recorded share, so it changes along.
		frappe.db.sql(
			f"""update `tabConsignor Ledger Entry` entry join `tab{doctype}` invoice on invoice.name = entry.reference_name
			set entry.entry_type = 'Sale Return', entry.original_invoice = invoice.return_against,
				entry.remarks = replace(replace(entry.remarks, 'Sale of ', 'Sale return of '), ' x -', ' x ')
			where entry.reference_doctype = %s and entry.entry_type = 'Sale' and invoice.is_return = 1""",
			doctype,
		)
	frappe.db.sql(
		"""update `tabConsignor Ledger Entry` entry
		join `tabConsignor Product Sale` sale on sale.name = entry.reference_name
		set entry.entry_type = 'Sale Return'
		where entry.reference_doctype = 'Consignor Product Sale' and entry.entry_type = 'Sale' and sale.quantity < 0"""
	)
