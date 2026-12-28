# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from retail_consignor_management.validation import validate_document


class StoreConsignor(Document):
	def validate(self):
		validate_document(self)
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
