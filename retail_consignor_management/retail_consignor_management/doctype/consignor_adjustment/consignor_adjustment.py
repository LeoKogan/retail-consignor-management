import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from retail_consignor_management.accounting import cancel_entry, record_adjustment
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


def adds_stock(doc):
	"""Extra pieces that a store count found. Everything else removes stock."""
	return bool(doc.get("inventory_count")) and doc.get("stock_change") == "Add"


def check_store_stock(doc):
	if not posting_enabled() or is_historical(doc) or adds_stock(doc):
		return
	wanted = {}
	for row in doc.products or []:
		wanted[row.product_name] = wanted.get(row.product_name, 0) + cint(row.quantity)
	check_available(wanted, doc.get("custom_source_warehouse"))


def is_stock_return(doc):
	"""Adjustments from before this change, and products handed back through the portal."""
	return bool(doc.get("legacy_stock_return") or doc.get("consignor_return"))


def get_consignor_amount(doc):
	"""The signed balance change at today's supply price.

	Loss (Remove, Store responsible): positive credit paid to the consignor as lost ($0 revenue, $0 GST).
	Gain (Add, Store responsible): negative clawback deducted from the consignor's balance.
	Consignor-responsible adjustments, consignor stock returns, and historical records change no balance.
	"""
	if is_stock_return(doc) or is_historical(doc) or doc.get("responsibility") != "Store":
		return 0
	amount = 0
	for row in doc.products or []:
		product = frappe.get_doc("Consignor Product", row.product_name)
		# Each line is rounded the same way as a separate sale line.
		amount += get_current_price_share(product, cint(row.quantity))
	return flt(-amount if adds_stock(doc) else amount, 2)


def get_count_remarks(doc):
	if adds_stock(doc):
		found = (
			_("extra pieces found, deducted from balance")
			if doc.responsibility == "Store"
			else _("extra pieces found, not deducted")
		)
	elif doc.responsibility == "Store":
		found = _("missing, paid by the store")
	else:
		found = _("missing, not paid")
	title = frappe.db.get_value("Store Inventory Count", doc.inventory_count, "title") or doc.inventory_count
	return f"{title}: {found}"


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
		try:
			self.consignor_amount = get_consignor_amount(self)
		except frappe.ValidationError:
			# One product without a price must not stop a whole store count. Approving still needs the price.
			if not self.flags.get("from_count"):
				raise
			frappe.clear_last_message()
			self.consignor_amount = 0

		if self.docstatus == 0:
			self.status = "Prepared"
			if not self.flags.get("from_count"):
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
			qty = cint(row.quantity) if adds_stock(self) else -cint(row.quantity)
			adjust_product_stock(row.product_name, qty)
			total += qty

		if legacy:
			entry_type = "Return"
			remarks = "Consignor Stock Return approved"
		elif self.get("inventory_count"):
			entry_type = "Inventory Count"
			remarks = get_count_remarks(self)
		else:
			entry_type = "Damage"
			remarks = DAMAGED_PAID if self.responsibility == "Store" else DAMAGED_NOT_PAID

		create_ledger_entry(
			consignor=self.consignor,
			entry_type=entry_type,
			qty=total,
			amount=amount,
			reference_doctype=self.doctype,
			reference_name=self.name,
			remarks=remarks,
			posting_date=self.date,
			outlet=self.get("custom_source_warehouse"),
		)
		if amount:
			change_account_balance(self.consignor, amount)
		self.consignor_amount = amount
		if not legacy or flt(self.get("consignor_amount")):
			self.db_set("consignor_amount", amount, update_modified=False)
		record_adjustment(self)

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
				credited = [e for e in entries if e.entry_type in ("Damage", "Inventory Count") and flt(e.amount)]
		cancel_entry(self)
		reverse_portal_stock(self)
		for entry in credited:
			change_account_balance(entry.consignor, -flt(entry.amount))
		if self.get("consignor_return"):
			frappe.db.set_value("Consignor Return", self.consignor_return, "status", "Cancelled")
