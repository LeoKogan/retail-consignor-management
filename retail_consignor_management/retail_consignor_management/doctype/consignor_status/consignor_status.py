# Copyright (c) 2026, Nardo and contributors
import frappe
from frappe import _
from frappe.model.document import Document

from retail_consignor_management.statuses import DEFAULT_STATUSES, valid_colour


class ConsignorStatus(Document):
	def validate(self):
		if not valid_colour(self.colour):
			frappe.throw(_("Colour must be a hex colour code like #dc2626."))
		self.colour = self.colour.lower()
		for row in frappe.get_all("Consignor Status", fields=["name", "colour"], limit_page_length=0):
			if row.name != self.name and (row.colour or "").lower() == self.colour:
				frappe.throw(_("The status {0} already uses this colour. Choose a different colour.").format(row.name))

	def on_trash(self):
		if self.name in DEFAULT_STATUSES:
			frappe.throw(_("The starting status {0} cannot be deleted. You can edit its description and colour.").format(self.name))

	def before_rename(self, old, new, merge=False):
		frappe.throw(_("Consignor Status names cannot be changed. Edit the description or colour instead."))
