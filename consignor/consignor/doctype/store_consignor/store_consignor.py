# Copyright (c) 2025, Nardo and contributors
# koganyyc01 / 2026-08-22 — portal_user helper
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class StoreConsignor(Document):
    def validate(self):
        if self.portal_user:
            other = frappe.db.get_value(
                "Store Consignor",
                {"portal_user": self.portal_user, "name": ["!=", self.name]},
                "name",
            )
            if other:
                frappe.throw("Portal user {0} is already linked to {1}".format(self.portal_user, other))
