import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from retail_consignor_management.consignment_dropoff import posting_enabled
from retail_consignor_management.outlets import check_available
from retail_consignor_management.stock import (
	adjust_product_stock,
	create_ledger_entry,
	is_historical,
	reverse_portal_stock,
)


class ConsignorAdjustment(Document):
	def validate(self):
		for row in self.products or []:
			if cint(row.quantity) <= 0:
				frappe.throw(_("Stock return quantity must be greater than zero."))
			owner = frappe.db.get_value("Consignor Product", row.product_name, "email_id")
			if owner != self.consignor:
				frappe.throw(
					_("Product {0} does not belong to this consignor").format(row.product_name)
				)
		if self.docstatus == 0:
			self.status = "Prepared"
			self._check_store_stock()

	def _check_store_stock(self):
		if posting_enabled() and not is_historical(self):
			wanted = {}
			for row in self.products or []:
				wanted[row.product_name] = wanted.get(row.product_name, 0) + cint(row.quantity)
			check_available(wanted, self.get("custom_source_warehouse"))

	def before_submit(self):
		self._check_store_stock()  # stock may have moved since the draft was saved
		self.workflow_state = "Approved"
		self.status = "Approved"

	def on_submit(self):
		if is_historical(self):
			return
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
			remarks="Stock return approved",
			posting_date=self.date,
			outlet=self.get("custom_source_warehouse"),
		)

	def on_cancel(self):
		self.db_set("status", "Cancelled", update_modified=False)
		reverse_portal_stock(self)
		if self.get("consignor_return"):
			frappe.db.set_value("Consignor Return", self.consignor_return, "status", "Cancelled")


