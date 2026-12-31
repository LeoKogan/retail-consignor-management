# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from retail_consignor_management.contract import make_private
from retail_consignor_management.locations import validate_locations
from retail_consignor_management.permissions import is_manager
from retail_consignor_management.statuses import sync_status
from retail_consignor_management.rent import validate_consignor_rent
from retail_consignor_management.store_credit import after_consignor_saved, set_balance_field
from retail_consignor_management.validation import normalize_province, validate_document

# What consignors may change on their own record. Everything else, such as the
# balance, store credit, rate and contract, is for managers.
CONSIGNOR_FIELDS = {
	"first_name", "last_name", "company_name", "mobile_number", "phone_number", "instagram", "website",
	"etsy", "facebook", "tiktok",
	"address", "city", "province", "postal_code", "brand_description", "payment_method", "store_credit_percent", "e_transfer_email",
	"bank_institution_number", "bank_transit_number", "bank_account_number", "gst", "gst_number",
}


class StoreConsignor(Document):
	def _validate_links(self):
		# Frappe checks links before before_validate, so synchronize first.
		self.flags.consignor_status_automatic_fields = None
		sync_status(self)
		return super()._validate_links()

	def before_validate(self):
		sync_status(self)
		self.province = normalize_province(self.province)

	def validate(self):
		if self.payment_method == "CASH":  # as the old system wrote it
			self.payment_method = "Cash"
		if self.payment_method == "Store Credit":
			self.store_credit_percent = 0  # all of it already
		if not 0 <= flt(self.store_credit_percent) <= 100:
			frappe.throw(_("Take as Store Credit (%) must be between 0 and 100."))
		check_manager_fields(self)
		self.validate_prefix()
		validate_document(self)
		set_balance_field(self)
		validate_locations(self)
		validate_consignor_rent(self)
		self.contract = make_private(self.name, self.contract)
		if self.portal_user:
			other = frappe.db.get_value(
				"Store Consignor",
				{"portal_user": self.portal_user, "name": ["!=", self.name or ""]},
				"name",
			)
			if other:
				frappe.throw(
					_("Portal user {0} is already linked to {1}").format(self.portal_user, other)
				)

	def validate_prefix(self):
		from retail_consignor_management.consignor_prefix import prefix_owner, validate_prefix_format

		if not (self.prefix or "").strip():
			return
		self.prefix = validate_prefix_format(self.prefix)
		owner = prefix_owner(self.prefix, ignore_consignor=self.name)
		if owner and owner[0] == "Store Consignor":
			frappe.throw(
				_("Consignor Prefix {0} is already used by {1} {2}.").format(self.prefix, owner[0], owner[1])
			)

	def on_update(self):
		after_consignor_saved(self)


def has_changed(doc, df):
	if df.fieldtype not in ("Table", "Table MultiSelect"):
		return doc.has_value_changed(df.fieldname)
	# Rows are read again on every save, so compare what is in them.
	fields = [f.fieldname for f in frappe.get_meta(df.options).fields]

	def values(source):
		return [[str(row.get(f) or "") for f in fields] for row in source.get(df.fieldname) or []]

	return values(doc) != values(doc.get_doc_before_save() or {})


def check_manager_fields(doc):
	if doc.is_new() or is_manager():
		return
	for df in doc.meta.fields:
		# Filling in the matching status automatically is not a change made by the user.
		auto = (getattr(doc, "flags", None) or {}).get("consignor_status_automatic_fields") or []
		if df.fieldname in auto:
			continue
		if df.fieldname not in CONSIGNOR_FIELDS and has_changed(doc, df):
			frappe.throw(_("Only managers can change {0}.").format(_(df.label or df.fieldname)), frappe.PermissionError)
