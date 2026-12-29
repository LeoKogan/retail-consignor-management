import frappe


def execute():
	"""Align existing draft Consignor Dropoff records so status and workflow_state match."""
	if not frappe.db.exists("DocType", "Consignor Dropoff"):
		return

	has_workflow = bool(
		frappe.db.exists("Workflow", {"document_type": "Consignor Dropoff", "is_active": 1})
	)
	drafts = frappe.get_all(
		"Consignor Dropoff",
		filters={"docstatus": 0},
		fields=["name", "status", "workflow_state"],
	)
	for row in drafts:
		state = row.workflow_state
		if state in ("Received", "Processing"):
			if row.status != state:
				frappe.db.set_value("Consignor Dropoff", row.name, "status", state, update_modified=False)
		elif not state and has_workflow and row.status in (None, "", "Pending", "Received"):
			frappe.db.set_value(
				"Consignor Dropoff",
				row.name,
				{"workflow_state": "Received", "status": "Received"},
				update_modified=False,
			)
