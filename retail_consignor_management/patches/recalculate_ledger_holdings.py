import frappe

from retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry import (
	recalculate_holdings,
)


def execute():
	for consignor in frappe.get_all("Consignor Ledger Entry", distinct=True, pluck="consignor"):
		recalculate_holdings(consignor)
