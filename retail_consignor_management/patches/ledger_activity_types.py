import frappe


def execute():
	"""Name earlier ledger entries by activity, and record payouts cancelled before cancellations were logged."""
	ledger = "Consignor Ledger Entry"
	for name in frappe.get_all(ledger, filters={"reference_doctype": "Consignor Dropoff"}, pluck="name"):
		frappe.db.set_value(ledger, name, "entry_type", "Drop-off", update_modified=False)
	cancelled_sales = frappe.get_all(
		ledger,
		filters={
			"reference_doctype": ["in", ["POS Invoice", "Sales Invoice"]],
			"entry_type": "Return",
			"remarks": ["like", "Cancelled:%"],
		},
		pluck="name",
	)
	for name in cancelled_sales:
		frappe.db.set_value(ledger, name, "entry_type", "Sale", update_modified=False)

	for name in frappe.get_all("Consignor Payout", filters={"docstatus": 2}, pluck="name"):
		reference = {"reference_doctype": "Consignor Payout", "reference_name": name}
		if frappe.db.exists(ledger, reference) and not frappe.db.exists(
			ledger, {**reference, "remarks": ["like", "Cancelled:%"]}
		):
			frappe.get_doc("Consignor Payout", name).create_ledger_entry(cancelled=True)
