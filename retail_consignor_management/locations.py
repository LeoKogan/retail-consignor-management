# Copyright (c) 2026, Nardo and contributors
"""The stores where a consignor sells. The consignor chooses one or more of them, and pays rent for each."""

import re

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit

from retail_consignor_management.consignment_dropoff import get_allowed_warehouses
from retail_consignor_management.outlets import get_label


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=60, seconds=60)
def get_location_names():
	"""Store names for the public application form. Only names, no other details."""
	return [get_label(warehouse) for warehouse in get_allowed_warehouses()]


@frappe.whitelist()
def get_location_warehouses():
	"""The stores that staff can choose on the application and the consignor."""
	frappe.has_permission("Consignor Applicant", "write", throw=True)
	return get_allowed_warehouses()


def validate_locations(doc):
	"""Drop repeated stores, and keep the name of each one with the document."""
	before = {row.location for row in (doc.get_doc_before_save() or {}).get("locations") or []}
	seen = set()
	rows = []
	allowed = None
	for row in doc.get("locations") or []:
		if not row.location or row.location in seen:
			continue
		seen.add(row.location)
		if row.location not in before:
			# A store that closes later must not stop other changes.
			allowed = get_allowed_warehouses() if allowed is None else allowed
			if row.location not in allowed:
				frappe.throw(_("{0} is not one of the stores.").format(get_label(row.location)))
		row.location_name = get_label(row.location)
		rows.append(row)
	if len(rows) != len(doc.get("locations") or []):
		doc.set("locations", rows)


def set_chosen_locations(doc):
	"""A new application: the names that the applicant ticked become its locations. Staff can change them."""
	if doc.get("locations") or not doc.get("location_choices"):
		return
	wanted = {name.strip().lower() for name in re.split(r"[\n,;]", doc.location_choices) if name.strip()}
	for warehouse in get_allowed_warehouses():
		if get_label(warehouse).lower() in wanted:
			doc.append("locations", {"location": warehouse})
