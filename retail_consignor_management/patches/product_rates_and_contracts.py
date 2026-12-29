import frappe
from frappe.utils import flt

from retail_consignor_management.consignment_dropoff import _normalise_rate
from retail_consignor_management.contract import make_private


def execute():
	"""Products used to hold a copy of the consignor's rate. Clear the copies, so only real exceptions
	are left as a product's own rate. A copy that differs is kept: it is what its sales use today."""
	rates = {
		c.name: _normalise_rate(c.consignor_rate)
		for c in frappe.get_all("Store Consignor", fields=["name", "consignor_rate"])
	}
	for product in frappe.get_all(
		"Consignor Product", filters={"consignor_rate": [">", 0]}, fields=["name", "email_id", "consignor_rate"]
	):
		if _normalise_rate(product.consignor_rate) == flt(rates.get(product.email_id)):
			frappe.db.set_value("Consignor Product", product.name, "consignor_rate", 0, update_modified=False)

	for consignor in frappe.get_all(
		"Store Consignor", filters={"contract": ["like", "/files/%"]}, fields=["name", "contract"]
	):
		try:
			file_url = make_private(consignor.name, consignor.contract)
		except Exception:
			frappe.log_error(title=f"Contract of {consignor.name} is still public", message=frappe.get_traceback())
			continue
		frappe.db.set_value("Store Consignor", consignor.name, "contract", file_url, update_modified=False)
