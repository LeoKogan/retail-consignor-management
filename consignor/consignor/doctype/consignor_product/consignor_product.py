# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class ConsignorProduct(Document):
	def before_insert(self):
		if not self.approval_status:
			self.approval_status = "Pending Manager Approval"
		if not self.status:
			self.status = self.approval_status

	def validate(self):
		# Default units come from ERPNext's setup wizard; drop them if the site lacks them.
		for fieldname in ("weight_unit", "dimensions_unit"):
			unit = self.get(fieldname)
			if unit and not frappe.db.exists("UOM", unit):
				self.set(fieldname, None)
		if self.email_id and not self.consignor_code:
			code = frappe.db.get_value("Store Consignor", self.email_id, "prefix")
			self.consignor_code = code or self.email_id
		if self.sale_price and not self.product_sell_price:
			self.product_sell_price = self.sale_price
		if self.product_sell_price and not self.sale_price:
			self.sale_price = self.product_sell_price
		if not self.product_description and self.description:
			self.product_description = self.description
		elif not self.description and self.product_description:
			self.description = self.product_description
