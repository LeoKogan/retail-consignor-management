import frappe

NEW_STATUSES = ("Created", "Sent", "Received", "Received Adjusted", "On Hold", "Rejected")
LEGACY_STATUSES = {
	"Pending": "Created",
	"Received": "Sent",  # a draft used to be saved as Received when it was waiting for review
	"Processing": "On Hold",
	"Completed": "Received",
	"Accepted": "Received",
	"Approved": "Received",
	"Rejected": "Rejected",
	"Cancelled": "Rejected",
}


def map_status(status, workflow_state, docstatus):
	"""Translate one existing drop-off into the new status flow."""
	if docstatus == 2:
		return "Rejected"
	if docstatus == 1:
		if workflow_state == "Rejected" or (not workflow_state and status == "Rejected"):
			return "Rejected"
		if workflow_state == "Received Adjusted" or (not workflow_state and status == "Received Adjusted"):
			return "Received Adjusted"
		if workflow_state in ("Approved", "Received") or not workflow_state and status in (
			"Approved", "Accepted", "Completed", "Received"
		):
			return "Received"
		if status == "Rejected":
			return "Rejected"
		return "Received"

	# Drafts: the old controller copied a Received or Processing workflow state into status.
	if workflow_state == "Processing" and status in (None, "", "Pending", "Received", "Processing"):
		return "On Hold"
	if status in ("Created", "Sent", "On Hold", "Received Adjusted"):
		return status
	if status in LEGACY_STATUSES:
		mapped = LEGACY_STATUSES[status]
		# A draft never posted stock. Leave unusual legacy outcomes waiting for staff review.
		return "Sent" if mapped in ("Received", "Received Adjusted") else mapped
	return "Created"


def execute():
	"""Move existing Consignor Dropoff records and their workflow to the new statuses."""
	if not frappe.db.exists("DocType", "Consignor Dropoff"):
		return

	from retail_consignor_management.consignment_dropoff import replace_dropoff_workflow

	replace_dropoff_workflow()
	has_workflow = bool(
		frappe.db.exists("Workflow", {"document_type": "Consignor Dropoff", "is_active": 1})
	)
	rows = frappe.get_all(
		"Consignor Dropoff",
		fields=["name", "docstatus", "status", "workflow_state", "dropoff_date", "delivery_date"],
		limit_page_length=0,
	)
	for row in rows:
		status = map_status(row.status, row.workflow_state, row.docstatus or 0)
		values = {}
		if row.status != status:
			values["status"] = status
		if has_workflow:
			state = "Cancelled" if row.docstatus == 2 else status
			if row.workflow_state != state:
				values["workflow_state"] = state
		if not row.delivery_date and row.dropoff_date:
			values["delivery_date"] = str(row.dropoff_date)[:10]
		if values:
			# Direct update: migrating a status must not move stock or rewrite the ledger.
			frappe.db.set_value("Consignor Dropoff", row.name, values, update_modified=False)

	frappe.clear_cache(doctype="Consignor Dropoff")
