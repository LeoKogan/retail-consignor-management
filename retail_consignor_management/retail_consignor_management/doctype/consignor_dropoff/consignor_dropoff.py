# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import datetime
import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from retail_consignor_management.permissions import can_move_stock, get_store_consignor_for_user, is_staff
from retail_consignor_management.stock import (
	assert_no_pending_returns,
	apply_dropoff_stock,
	is_historical,
	reverse_portal_stock,
)

STATUSES = ("Created", "Sent", "Received", "Received Adjusted", "On Hold", "Rejected")
REVIEW_STATUSES = ("Received", "Received Adjusted", "On Hold", "Rejected")
RECEIVED_STATUSES = ("Received", "Received Adjusted")


def _pairs(rows, key):
	return [(r.get(key), cint(r.get("quantity"))) for r in (rows or [])]


def _initial_workflow_state(doctype):
	from frappe.model.workflow import get_workflow, get_workflow_name

	if not get_workflow_name(doctype):
		return None
	return get_workflow(doctype).states[0].state


def parse_delivery_date(value):
	"""Return the delivery date, refusing a missing or invalid one."""
	if value is None or (isinstance(value, str) and not value.strip()):
		frappe.throw(_("Enter the date you will deliver this consignor stock drop-off."))
	try:
		if isinstance(value, datetime.datetime):
			return value.date()
		if isinstance(value, datetime.date):
			return value
		text = str(value).strip()
		if not re.fullmatch(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?", text):
			raise ValueError(text)
		return datetime.date.fromisoformat(text[:10])
	except (TypeError, ValueError):
		frappe.throw(_("Enter a valid delivery date for this consignor stock drop-off."))


def _deny(message=None):
	frappe.throw(
		message or _("Only store staff can review a consignor stock drop-off and set it to Received, Received Adjusted, On Hold or Rejected."),
		frappe.PermissionError,
	)


class ConsignorDropoff(Document):
	def validate(self):
		self._validate_status()
		self._validate_delivery_date()
		self._sync_items()
		self._validate_products()
		if self.is_new() or self.docstatus == 1 and self.workflow_state != "Rejected" and self.status != "Rejected":
			assert_no_pending_returns(self.consignor)

	def _set_status(self, status, has_workflow):
		self.status = status
		# Frappe sets the first workflow state after validate, so keep both equal here.
		if has_workflow:
			self.workflow_state = status

	def _validate_status(self):
		staff = is_staff()
		if not staff:
			consignor = get_store_consignor_for_user()
			if not consignor or consignor != self.consignor:
				_deny(_("You can only change your own consignor stock drop-offs."))

		has_workflow = bool(_initial_workflow_state(self.doctype))
		before = None if self.is_new() else self.get_doc_before_save()

		if not before:
			if staff and is_historical(self):
				# Historical imports keep their recorded outcome.
				if self.docstatus == 1:
					if self.workflow_state == "Approved":
						self.workflow_state = "Received"
					final = self.workflow_state if self.workflow_state in ("Received", "Received Adjusted", "Rejected") else (
						self.status if self.status in ("Received", "Received Adjusted", "Rejected") else "Received"
					)
					self._set_status(final, has_workflow)
				else:
					self._set_status("Created", has_workflow)
				return
			if not staff:
				if (
					self.docstatus
					or self.status not in (None, "", "Created")
					or self.get("workflow_state") not in (None, "", "Created")
				):
					_deny()
			elif (
				self.docstatus
				or self.status not in (None, "", "Created")
				or self.get("workflow_state") not in (None, "", "Created")
			):
				frappe.throw(_("A new consignor stock drop-off must start as Created."))
			self._set_status("Created", has_workflow)
			return

		previous = before.get("status") or "Created"
		old_workflow = before.get("workflow_state")
		workflow = self.get("workflow_state")
		if workflow == "Approved":
			workflow = "Received"  # managers approving through older integrations

		if workflow and workflow != old_workflow:
			target = workflow
		elif self.status != previous:
			target = self.status
		else:
			target = previous

		if not staff:
			if previous != "Created" or before.get("docstatus") != 0:
				_deny(_("This consignor stock drop-off has already been sent and can no longer be changed."))
			if before.get("consignor") != self.consignor:
				_deny(_("You can only change your own consignor stock drop-offs."))
			if self.docstatus != 0 or target not in ("Created", "Sent"):
				_deny()

		if self.docstatus == 1:
			# Older direct submissions didn't name a final status; they receive the stock.
			if target == previous and previous in ("Sent", "On Hold"):
				target = "Received"
			if target not in ("Received", "Received Adjusted", "Rejected"):
				frappe.throw(_("Submit a consignor stock drop-off as Received, Received Adjusted or Rejected."))
			if previous not in ("Sent", "On Hold"):
				if not (staff and is_historical(self)):
					frappe.throw(_("Only a Sent or On Hold consignor stock drop-off can be reviewed."))
		else:
			if target in ("Received", "Received Adjusted", "Rejected"):
				frappe.throw(_("Use the Actions menu in Desk to mark this consignor stock drop-off as Received, Received Adjusted or Rejected."))
			allowed = {
				"Created": ("Created", "Sent"),
				"Sent": ("Sent", "On Hold"),
				"On Hold": ("On Hold",),
			}
			if target not in allowed.get(previous, ()):
				frappe.throw(_("A consignor stock drop-off cannot change from {0} to {1}.").format(previous, target or ""))

		self._set_status(target, has_workflow)

	def _validate_delivery_date(self):
		value = self.get("delivery_date")
		if not value and is_historical(self) and is_staff() and self.dropoff_date:
			value = self.dropoff_date
		if (
			not value and not self.is_new() and is_staff() and self.dropoff_date
			and self.get_doc_before_save() and not self.get_doc_before_save().get("delivery_date")
		):
			# Records saved before delivery dates were introduced.
			value = self.dropoff_date
		self.delivery_date = parse_delivery_date(value)

	def before_save(self):
		self.total_items = sum(int(r.quantity or 0) for r in (self.items_section or []))

	def before_submit(self):
		# Reviewing a drop-off finally can add stock; only store managers and consignor managers may do it.
		if not can_move_stock():
			frappe.throw(_("Only store managers and consignor managers can approve consignor stock drop-offs."), frappe.PermissionError)
		self.total_items = sum(int(r.quantity or 0) for r in (self.items_section or []))
		if self.status not in ("Received", "Received Adjusted", "Rejected"):
			frappe.throw(_("Submit a consignor stock drop-off as Received, Received Adjusted or Rejected."))
		if self.status in RECEIVED_STATUSES:
			self.received_by = self.received_by or frappe.session.user

	def before_update_after_submit(self):
		before = self.get_doc_before_save()
		if before and (
			self.status != before.get("status") or self.get("workflow_state") != before.get("workflow_state")
		):
			if not is_staff():
				_deny()
			frappe.throw(_("The status of a completed consignor stock drop-off cannot be changed."))
		if not is_staff():
			_deny(_("This consignor stock drop-off has already been sent and can no longer be changed."))

	def on_submit(self):
		if (self.workflow_state in RECEIVED_STATUSES or self.workflow_state == "Approved"
				or (not self.workflow_state and self.status in RECEIVED_STATUSES)) and not self.flags.get("stock_applied"):
			apply_dropoff_stock(self)
			self.flags.stock_applied = True

	def before_cancel(self):
		if not can_move_stock():
			frappe.throw(_("Only store managers and consignor managers can cancel consignor stock drop-offs."), frappe.PermissionError)

	def on_cancel(self):
		# A cancelled drop-off is closed without keeping its stock; docstatus 2 still records the cancellation.
		self.db_set("status", "Rejected", update_modified=False)
		reverse_portal_stock(self)

	def on_trash(self):
		if not is_staff() and self.status != "Created":
			_deny(_("This consignor stock drop-off has already been sent and can no longer be changed."))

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
				frappe.throw(_("Consignor Stock Drop-off quantity cannot be negative."))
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
