# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class ConsignorProduct(Document):
    def validate(self):
        """Validate product data and calculate totals."""
        self.validate_duplicate_outlets()
        self.calculate_total_quantity()
        self.build_product_sku()

    def validate_duplicate_outlets(self):
        """Check for duplicate outlet entries in quantity_per_outlet."""
        seen_outlets = set()

        for row in self.quantity_per_outlet or []:
            if row.outlet_id:
                if row.outlet_id in seen_outlets:
                    frappe.throw(
                        _("There is more than one stock entry for Outlet: {0}").format(row.outlet_id)
                    )
                seen_outlets.add(row.outlet_id)

    def calculate_total_quantity(self):
        """Sum quantities from all outlets."""
        total_qty = 0

        for row in self.quantity_per_outlet or []:
            total_qty += flt(row.quantity_in_stock)

        self.quantity_in_stock = total_qty

    def build_product_sku(self):
        """Build product_sku from prefix and code."""
        prefix = (self.consignor_prefix or "").strip()
        code = (self.consignor_code or "").strip()

        if prefix and code:
            self.product_sku = f"{prefix}-{code}"
