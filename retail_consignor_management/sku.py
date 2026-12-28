# Copyright (c) 2026, Nardo and contributors
"""Every new product's SKU starts with its consignor's code, as in FS-RING01."""

import re

import frappe
from frappe import _

SEPARATOR = "-"


def get_consignor_code(consignor):
	return (frappe.db.get_value("Store Consignor", consignor, "prefix") or "").strip()


def add_code(sku, code):
	"""Put the code in front, unless it is there already. fs_ring and FS RING become FS-ring and FS-RING."""
	sku = (sku or "").strip()
	if not sku or not code:
		return sku
	written = re.match(re.escape(code) + r"\s*[-_/. ]\s*(?=\S)", sku, re.IGNORECASE)
	return code + SEPARATOR + (sku[written.end():] if written else sku)


def with_consignor_code(sku, consignor):
	code = get_consignor_code(consignor)
	if not code:
		frappe.throw(
			_("{0} has no consignor code yet. Set the Consignor Prefix on their Store Consignor record first.").format(consignor)
		)
	sku = add_code(sku, code)
	if len(sku) > 140:
		frappe.throw(_("SKU {0} is too long.").format(sku))
	return sku
