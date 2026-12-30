import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from retail_consignor_management.consignment_dropoff import posting_enabled
from retail_consignor_management.outlets import check_available
from retail_consignor_management.pos_integration import get_current_price_share
from retail_consignor_management.stock import (
	DAMAGED_NOT_PAID,
	DAMAGED_PAID,
	adjust_product_stock,
	change_account_balance,
	create_ledger_entry,
	is_historical,
	reverse_portal_stock,
)


def check_store_stock(doc):
	if not posting_enabled() or is_historical(doc):
		return
	wanted = {}
	for row in doc.products or []:
		wanted[row.product_name] = wanted.get(row.product_name, 0) + cint(row.quantity)
	check_available(wanted, doc.get("custom_source_warehouse"))


def is_stock_return(doc):
	"""Adjustments from before this change, and products handed back through the portal."""
	return bool(doc.get("legacy_stock_return") or doc.get("consignor_return"))


def get_consignor_amount(doc):
	"""The amount the whole adjustment credits to the consignor at today's prices."""
	if is_stock_return(doc) or is_historical(doc) or doc.get("responsibility") != "Store":
		return 0
	amount = 0
	for row in doc.products or []:
		product = frappe.get_doc("Consignor Product", row.product_name)
		# Each line is rounded the same way as a separate sale line.
		amount += get_current_price_share(product, cint(row.quantity))
	return flt(amount, 2)


class ConsignorAdjustment(Document):
	def validate(self):
		for row in self.products or []:
			if cint(row.quantity) <= 0:
				frappe.throw(_("Consignor Stock Return quantity must be greater than zero."))
			owner = frappe.db.get_value("Consignor Product", row.product_name, "email_id")
			if owner != self.consignor:
				frappe.throw(
					_("Product {0} does not belong to this consignor").format(row.product_name)
				)

		# Only the migration patch marks an adjustment as an earlier consignor stock return.
		before = self.get_doc_before_save()
		self.legacy_stock_return = cint(before.get("legacy_stock_return")) if before else 0

		if is_stock_return(self) or is_historical(self):
			# These never credit the consignor, as before.
			self.responsibility = "Consignor"
		elif self.get("responsibility") not in ("Store", "Consignor"):
			frappe.throw(_("Choose who is responsible: Store or Consignor."))

		# Always calculate on the server; the amount on the form is only a preview until submission.
		self.consignor_amount = get_consignor_amount(self)

		if self.docstatus == 0:
			self.status = "Prepared"
			check_store_stock(self)

	def before_submit(self):
		check_store_stock(self)  # stock may have moved since the draft was saved
		self.workflow_state = "Approved"
		self.status = "Approved"

	def on_submit(self):
		if is_historical(self):
			return

		legacy = is_stock_return(self)
		if not legacy and self.get("responsibility") not in ("Store", "Consignor"):
			frappe.throw(_("Choose who is responsible: Store or Consignor."))
		# Recalculate at submission: the price or the consignor's rate may have changed since saving.
		amount = get_consignor_amount(self)

		total = 0
		for row in self.products or []:
			qty = cint(row.quantity)
			adjust_product_stock(row.product_name, -qty)
			total += qty

		if legacy:
			entry_type = "Return"
			remarks = "Consignor Stock Return approved"
		else:
			entry_type = "Damage"
			remarks = DAMAGED_PAID if self.responsibility == "Store" else DAMAGED_NOT_PAID

		create_ledger_entry(
			consignor=self.consignor,
			entry_type=entry_type,
			qty=-total,
			amount=amount,
			reference_doctype=self.doctype,
			reference_name=self.name,
			remarks=remarks,
			posting_date=self.date,
			outlet=self.get("custom_source_warehouse"),
		)
		if amount:
			change_account_balance(self.consignor, amount)
		if not legacy or flt(self.get("consignor_amount")):
			self.db_set("consignor_amount", amount, update_modified=False)

	def on_cancel(self):
		self.db_set("status", "Cancelled", update_modified=False)
		credited = []
		if not is_historical(self):
			remark = "Cancelled: " + self.doctype + " " + self.name
			entries = frappe.get_all(
				"Consignor Ledger Entry",
				filters={"reference_doctype": self.doctype, "reference_name": self.name},
				fields=["entry_type", "consignor", "amount", "remarks"],
				limit_page_length=0,
			)
			# Reverse only what was actually credited, once, regardless of later price changes.
			if not any(e.remarks == remark for e in entries):
				credited = [e for e in entries if e.entry_type == "Damage" and flt(e.amount)]
		reverse_portal_stock(self)
		for entry in credited:
			change_account_balance(entry.consignor, -flt(entry.amount))
		if self.get("consignor_return"):
			frappe.db.set_value("Consignor Return", self.consignor_return, "status", "Cancelled")
