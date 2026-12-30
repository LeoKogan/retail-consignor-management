# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from retail_consignor_management.stock import (
	assert_no_pending_returns,
	apply_dropoff_stock,
	reverse_portal_stock,
)


def _pairs(rows, key):
	return [(r.get(key), cint(r.get("quantity"))) for r in (rows or [])]


def _initial_workflow_state(doctype):
	from frappe.model.workflow import get_workflow, get_workflow_name

	if not get_workflow_name(doctype):
		return None
	return get_workflow(doctype).states[0].state


class ConsignorDropoff(Document):
	def validate(self):
		self._sync_items()
		self._validate_products()
		if self.docstatus == 0:
			# Frappe sets the first workflow state after validate, so set it here
			# to keep status and workflow_state equal from the first save.
			if not self.get("workflow_state"):
				self.workflow_state = _initial_workflow_state(self.doctype)
			if self.workflow_state in ("Received", "Processing"):
				self.status = self.workflow_state
			elif self.status not in ("Pending", "Received", "Processing"):
				self.status = "Pending"
		if self.is_new() or self.docstatus == 1 and self.workflow_state != "Rejected":
			assert_no_pending_returns(self.consignor)

	def before_save(self):
		self.total_items = sum(int(r.quantity or 0) for r in (self.items_section or []))

	def before_submit(self):
		# Approving a drop-off adds stock; only store managers and consignor managers may do it.
		from retail_consignor_management.permissions import can_move_stock

		if not can_move_stock():
			frappe.throw(_("Only store managers and consignor managers can approve stock drop-offs."), frappe.PermissionError)
		self.total_items = sum(int(r.quantity or 0) for r in (self.items_section or []))
		if not self.workflow_state or self.workflow_state == "Received":
			self.workflow_state = "Approved"
		if self.workflow_state == "Rejected":
			self.status = "Rejected"
		else:
			self.status = "Approved"
			self.received_by = self.received_by or frappe.session.user

	def on_submit(self):
		if self.workflow_state == "Approved" and not self.flags.get("stock_applied"):
			apply_dropoff_stock(self)
			self.flags.stock_applied = True

	def on_cancel(self):
		self.db_set("status", "Cancelled", update_modified=False)
		reverse_portal_stock(self)

	def _sync_items(self):
		"""Keep the portal item table and the compatible product_name table aligned."""
		prev = self.get_doc_before_save()
		items = _pairs(self.get("items_section"), "product")
		products = _pairs(self.get("product_name"), "product_name")
		if items == products:
			return

		use_products = False
		if prev:
			prev_items = _pairs(prev.get("items_section"), "product")
			prev_products = _pairs(prev.get("product_name"), "product_name")
			if items == prev_items and products != prev_products:
				use_products = True
		elif not items and products:
			use_products = True

		if use_products:
			self.set("items_section", [])
			for row in self.get("product_name") or []:
				name = frappe.db.get_value("Consignor Product", row.product_name, "product_name")
				self.append(
					"items_section",
					{
						"product": row.product_name,
						"item_description": name or row.product_name,
						"quantity": row.quantity,
						"condition": "Good",
					},
				)
		else:
			self.set("product_name", [])
			for row in self.get("items_section") or []:
				if row.product:
					self.append("product_name", {"product_name": row.product, "quantity": row.quantity})

	def _validate_products(self):
		for row in self.items_section or []:
			if cint(row.quantity) < 0:
				frappe.throw(_("Stock drop-off quantity cannot be negative."))
			if not row.product:
				continue
			prod = frappe.db.get_value(
				"Consignor Product",
				row.product,
				["email_id", "approval_status", "product_name", "has_variants"],
				as_dict=True,
			)
			if not prod:
				frappe.throw(_("Product {0} not found").format(row.product))
			if prod.email_id != self.consignor:
				frappe.throw(_("Product {0} does not belong to this consignor").format(row.product))
			if prod.has_variants:
				frappe.throw(_("{0} has variants. Choose one of its variants instead.").format(row.product))
			if (prod.approval_status or "") != "Approved":
				frappe.throw(
					_("Only Approved products can be dropped off. {0} is {1}.").format(
						row.product, prod.approval_status or "unset"
					)
				)
			if not row.item_description:
				row.item_description = prod.product_name or row.product
