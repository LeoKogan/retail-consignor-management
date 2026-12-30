import json

import frappe


def execute():
	"""The status Replied is now Terms Shared. No email is sent from here.

	Replied used to email the terms at once, through a Notification that each update restored.
	Consignor Settings has that email now, turned off. Applicants who were at Replied are marked
	as having reached the step, so they don't get the terms again by themselves.
	"""
	doctype = "Consignor Applicant"
	frappe.delete_doc("Notification", "Consignor Applicant Replied", ignore_missing=True, force=True)

	frappe.db.sql(
		"""
		update `tabConsignor Applicant`
		set application_status = 'Terms Shared', terms_shared_on = ifnull(terms_shared_on, modified)
		where application_status = 'Replied'
		"""
	)
	for version in frappe.get_all(
		"Version",
		filters={"ref_doctype": doctype, "data": ["like", '%"Replied"%']},
		fields=["docname", "data", "creation"],
		order_by="creation asc",
	):
		changes = (json.loads(version.data or "{}") or {}).get("changed") or []
		if any(change[0] == "application_status" and "Replied" in change[1:] for change in changes):
			frappe.db.set_value(
				doctype,
				{"name": version.docname, "terms_shared_on": ["is", "not set"]},
				"terms_shared_on",
				version.creation,
				update_modified=False,
			)

	# Lists that someone saved with the old name
	for name, filters in frappe.get_all(
		"List Filter",
		filters={"reference_doctype": doctype, "filters": ["like", '%"Replied"%']},
		fields=["name", "filters"],
		as_list=True,
	):
		frappe.db.set_value("List Filter", name, "filters", filters.replace('"Replied"', '"Terms Shared"'))
