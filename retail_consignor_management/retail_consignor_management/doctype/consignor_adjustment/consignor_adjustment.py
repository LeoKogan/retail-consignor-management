import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from retail_consignor_management.stock import adjust_product_stock, create_ledger_entry, reverse_portal_stock


class ConsignorAdjustment(Document):
	def validate(self):
		for row in self.products or []:
			if cint(row.quantity) <= 0:
				frappe.throw(_("Return quantity must be greater than zero."))
			owner = frappe.db.get_value("Consignor Product", row.product_name, "email_id")
			if owner != self.consignor:
				frappe.throw(
					_("Product {0} does not belong to this consignor").format(row.product_name)
				)
		if self.docstatus == 0:
			self.status = "Prepared"

	def validate_workflow(self):
		# The consignor approved the return itself, and holds no role in this workflow.
		if self.flags.get("approved_by_return") and self.docstatus == 1:
			return
		super().validate_workflow()

	def before_submit(self):
		self.workflow_state = "Approved"
		self.status = "Approved"

	def on_submit(self):
		total = 0
		for row in self.products or []:
			qty = cint(row.quantity)
			adjust_product_stock(row.product_name, -qty)
			total += qty
		create_ledger_entry(
			consignor=self.consignor,
			entry_type="Return",
			qty=-total,
			amount=0,
			reference_doctype=self.doctype,
			reference_name=self.name,
			remarks="Return to consignor approved",
			posting_date=self.date,
		)

	def on_cancel(self):
		self.db_set("status", "Cancelled", update_modified=False)
		reverse_portal_stock(self)
		if self.get("consignor_return"):
			frappe.db.set_value("Consignor Return", self.consignor_return, "status", "Cancelled")


