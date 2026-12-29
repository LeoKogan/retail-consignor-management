# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from retail_consignor_management.contract import make_private
from retail_consignor_management.permissions import is_manager
from retail_consignor_management.store_credit import after_consignor_saved, set_balance_field
from retail_consignor_management.validation import normalize_province, validate_document

# What consignors may change on their own record. Everything else, such as the
# balance, store credit, rate and contract, is for managers.
CONSIGNOR_FIELDS = {
	"first_name", "last_name", "company_name", "mobile_number", "phone_number", "instagram", "website",
	"address", "city", "province", "postal_code", "brand_description", "payment_method", "e_transfer_email",
	"bank_institution_number", "bank_transit_number", "bank_account_number", "gst", "gst_number",
}


class StoreConsignor(Document):
	def before_validate(self):
		self.province = normalize_province(self.province)

	def validate(self):
		if self.payment_method == "CASH":  # as the old system wrote it
			self.payment_method = "Cash"
		check_manager_fields(self)
		validate_document(self)
		set_balance_field(self)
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

	def on_update(self):
		after_consignor_saved(self)


def check_manager_fields(doc):
	if doc.is_new() or is_manager():
		return
	for df in doc.meta.fields:
		if df.fieldname not in CONSIGNOR_FIELDS and doc.has_value_changed(df.fieldname):
			frappe.throw(_("Only managers can change {0}.").format(_(df.label or df.fieldname)), frappe.PermissionError)
