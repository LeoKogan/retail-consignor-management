# Copyright (c) 2026, Nardo and contributors
"""Every new product's SKU starts with its consignor's code, as in FS-RING01."""

import hashlib
import re

import frappe
from frappe import _

SEPARATOR = "-"


def get_consignor_code(consignor):
	return (frappe.db.get_value("Store Consignor", consignor, "prefix") or "").strip()


def get_link_code(consignor, code=None):
	"""What stands for a consignor in page addresses: records are named by email address, which must not show there."""
	# An older record may have no code yet.
	return (code or "").strip() or "ref-" + hashlib.sha256(consignor.encode()).hexdigest()[:12]


def get_link_codes():
	rows = frappe.get_all("Store Consignor", fields=["name", "prefix"], limit_page_length=0)
	return {row.name: get_link_code(row.name, row.prefix) for row in rows}


def get_display_names():
	"""Brand names, for pages where the record name would show an email address."""
	rows = frappe.get_all("Store Consignor", fields=["name", "brand_name", "prefix"], limit_page_length=0)
	return {row.name: row.brand_name or get_link_code(row.name, row.prefix) for row in rows}


def find_consignor(value):
	"""The Store Consignor for a code from a page address. Older links have the email address, which still works."""
	value = (value or "").strip()
	if not value:
		return None
	if frappe.db.exists("Store Consignor", value):
		return value
	found = frappe.db.get_value("Store Consignor", {"prefix": value}, "name")
	if not found and value.startswith("ref-"):
		found = next((name for name, code in get_link_codes().items() if code == value), None)
	return found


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
