import frappe


def execute():
	"""Contracts that were sent or signed before the rent text changed keep the text the person read."""
	for name in frappe.get_all(
		"Consignor Applicant",
		or_filters={
			"application_status": ["in", ["Contract Sent", "Contract Signed", "Consignor Created"]],
			"contract_signed_on": ["is", "set"],
			"signed_contract": ["is", "set"],
		},
		pluck="name",
		limit_page_length=0,
	):
		frappe.db.set_value("Consignor Applicant", name, "contract_has_old_rent", 1, update_modified=False)
