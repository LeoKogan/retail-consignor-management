import frappe

from retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry import (
	recalculate_holdings,
)


def execute():
	"""Fill posting time from creation, then rebuild holdings so opening stock is included."""
	if frappe.db.has_column("Consignor Ledger Entry", "posting_time"):
		for entry in frappe.get_all(
			"Consignor Ledger Entry",
			filters={"posting_time": ["is", "not set"]},
			fields=["name", "creation"],
			limit_page_length=0,
		):
			created = str(entry.creation or "")
			time = created[11:19] if len(created) >= 19 else "00:00:00"
			frappe.db.set_value("Consignor Ledger Entry", entry.name, "posting_time", time, update_modified=False)
	for consignor in frappe.get_all("Consignor Ledger Entry", distinct=True, pluck="consignor"):
		recalculate_holdings(consignor)
