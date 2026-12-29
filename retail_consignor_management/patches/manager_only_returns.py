import frappe

from retail_consignor_management.consignment_dropoff import update_workflow_roles


def execute():
	"""Returns and adjustments are now approved by consignor managers, not by the consignor."""
	for name in frappe.get_all("Consignor Return", filters={"status": "Pending Consignor Approval"}, pluck="name"):
		frappe.db.set_value("Consignor Return", name, "status", "Pending Approval", update_modified=False)
	update_workflow_roles()
