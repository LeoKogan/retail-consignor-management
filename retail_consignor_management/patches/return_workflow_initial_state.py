import frappe

from retail_consignor_management.consignment_dropoff import update_workflow_roles


def execute():
	"""An earlier update could leave Approved as the first state of the return workflow, so new returns
	could not be saved in Desk, or were saved as drafts that were already marked Approved."""
	update_workflow_roles()
	for name in frappe.get_all(
		"Consignor Adjustment", filters={"docstatus": 0, "workflow_state": "Approved"}, pluck="name"
	):
		frappe.db.set_value("Consignor Adjustment", name, "workflow_state", "Prepared", update_modified=False)
