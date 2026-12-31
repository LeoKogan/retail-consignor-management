# koganyyc01 / 2026-09-05 — portal experience v1
# Copyright (c) 2026, Nardo and contributors

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from retail_consignor_management.consignment_dropoff import check_store, get_default_store_warehouse, posting_enabled
from retail_consignor_management.outlets import check_available
from retail_consignor_management.stock import PENDING_RETURN_STATUSES, is_historical
from retail_consignor_management.permissions import is_staff


class ConsignorReturn(Document):
	def validate(self):
		self._validate_items()
		prev = self.get_doc_before_save()
		if self.status in PENDING_RETURN_STATUSES:
			self._validate_stock()
		if prev and prev.status in ("Approved", "Rejected", "Cancelled"):
			if self.status != prev.status or self.get("consignor_adjustment") != prev.get("consignor_adjustment"):
				frappe.throw(_("This consignor stock return is already {0}.").format(_(prev.status)))
		if self.is_new() and not is_staff() and self.status not in ("Draft", "Pending Approval"):
			frappe.throw(_("A new consignor stock return must be pending approval."))

	def before_insert(self):
		if is_staff() and self.status == "Draft":
			self.status = "Pending Approval"

	def on_update(self):
		prev = self.get_doc_before_save()
		prev_status = prev.status if prev else None
		if self.status == "Approved" and prev_status != "Approved":
			if not self.flags.get("stock_applied") and not is_historical(self):
				self.flags.stock_applied = True
				self._create_adjustment()

	def _validate_stock(self):
		"""The store has to hold what goes back. Approval checks again, because stock may have moved since."""
		if is_historical(self) or not posting_enabled():
			return
		self.return_warehouse = self.get("return_warehouse") or get_default_store_warehouse()
		if not self.return_warehouse:
			frappe.throw(_("Choose the store that the products leave."))
		check_store(self, "return_warehouse", _("Return From Store"))
		wanted = {}
		for row in self.items or []:
			if row.product:
				wanted[row.product] = wanted.get(row.product, 0) + cint(row.qty)
		check_available(wanted, self.return_warehouse)

	def _create_adjustment(self):
		# Create and approve the Consignor Adjustment that returns the stock.
		existing = frappe.db.get_value(
			"Consignor Adjustment", {"consignor_return": self.name, "docstatus": ["<", 2]}, "name"
		)
		if existing:
			self.db_set("consignor_adjustment", existing, update_modified=False)
			return
		adj = frappe.get_doc(
			{
				"doctype": "Consignor Adjustment",
				"date": self.return_date,
				"consignor": self.consignor,
				"consignor_return": self.name,
				# Products go back to the consignor; this remains a consignor stock return with no payment.
				"responsibility": "Consignor",
				"comments": self.remarks,
				"custom_source_warehouse": self.get("return_warehouse"),
				"products": [
					{"product_name": row.product, "quantity": row.qty, "notes": row.reason}
					for row in (self.items or [])
				],
			}
		)
		adj.flags.ignore_permissions = True
		adj.insert(ignore_permissions=True)
		adj.workflow_state = "Approved"
		adj.submit()
		self.db_set("consignor_adjustment", adj.name, update_modified=False)

	def _validate_items(self):
		for row in self.items or []:
			if not row.product:
				continue
			if cint(row.qty) <= 0:
				frappe.throw(_("Consignor Stock Return quantity must be greater than zero."))
			prod = frappe.db.get_value(
				"Consignor Product",
				row.product,
				["email_id", "product_name", "has_variants"],
				as_dict=True,
			)
			if not prod:
				frappe.throw(_("Product {0} not found").format(row.product))
			if prod.email_id != self.consignor:
				frappe.throw(_("Product {0} does not belong to this consignor").format(row.product))
			if prod.has_variants:
				frappe.throw(_("{0} has variants. Choose one of its variants instead.").format(row.product))
			row.product_name = prod.product_name or row.product_name
