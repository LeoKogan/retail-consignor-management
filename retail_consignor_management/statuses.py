"""Consignor statuses and compatibility with the former contract_status field."""

import colorsys
import re

import frappe
from frappe import _

# The names are stable because rent, filtering and existing integrations compare them.
DEFAULT_STATUSES = {
	"New": ("New consignor who has not started doing business yet.", "#2563eb"),
	"Doing Business": ("The consignor is currently selling products with the store.", "#16a34a"),
	"Leaving Selling Stock": ("The consignor is leaving, and the store is selling their remaining stock.", "#d97706"),
	"Leaving Return Stock": ("The consignor is leaving, and their remaining stock will be returned.", "#9333ea"),
	"On Hold": ("The consignor's business with the store is paused.", "#0891b2"),
	"Terminated": ("The consignor no longer works with the store.", "#dc2626"),
}


def valid_colour(value):
	return bool(isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value))


def effective_status(doc):
	"""Bulk imports written directly to the database may only have the former field."""
	return doc.get("consignor_status") or doc.get("contract_status") or ""


def unused_colour():
	used = {
		(c or "").lower()
		for c in frappe.get_all("Consignor Status", pluck="colour", limit_page_length=0)
	}
	used.update(c.lower() for _, c in DEFAULT_STATUSES.values())
	index = 0
	while True:
		hue = (index * 0.61803398875) % 1
		rgb = colorsys.hsv_to_rgb(hue, 0.65, 0.75)
		colour = "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)
		if colour not in used:
			return colour
		index += 1


def create_status(name, historical=False):
	if name in DEFAULT_STATUSES:
		description, colour = DEFAULT_STATUSES[name]
	else:
		description = "Imported from the consignor's previous status." if historical else ""
		colour = unused_colour()
	frappe.get_doc(
		{"doctype": "Consignor Status", "status_name": name, "description": description, "colour": colour}
	).insert(ignore_permissions=True)


def seed_statuses():
	"""Create missing starting statuses without changing descriptions or colours edited by managers."""
	for name in DEFAULT_STATUSES:
		if not frappe.db.exists("Consignor Status", name):
			create_status(name)


def migrate_statuses(initial=False):
	"""Copy former status values to the linked field without changing the former values."""
	seed_statuses()
	rows = frappe.get_all(
		"Store Consignor",
		fields=["name", "contract_status", "consignor_status"],
		limit_page_length=0,
	)
	known = set(frappe.get_all("Consignor Status", pluck="name", limit_page_length=0))
	for row in rows:
		legacy = row.get("contract_status")
		current = row.get("consignor_status")
		# The upgrade patch copies every existing value. Later migrations only fill
		# records that were inserted directly by integrations.
		if not legacy or (current and not initial):
			if current and current not in known:
				create_status(current, historical=True)
				known.add(current)
			continue
		if legacy not in known:
			create_status(legacy, historical=True)
			known.add(legacy)
		if current != legacy:
			frappe.db.set_value("Store Consignor", row.name, "consignor_status", legacy, update_modified=False)


def sync_status(doc):
	"""Keep both fields equal whichever one a manager or an integration changes."""
	new = doc.get("consignor_status") or ""
	legacy = doc.get("contract_status") or ""

	if doc.is_new():
		if not new:
			chosen = legacy or "New"
		elif not legacy or new == legacy:
			chosen = new
		elif new == "New":
			# The linked field contains only its default; legacy integrations set the other field.
			chosen = legacy
		elif legacy == "New":
			chosen = new
		else:
			frappe.throw(_("Consignor Status and the previous Contract Status must match."))
	else:
		before = doc.get_doc_before_save()
		if not before:
			chosen = new or legacy
		else:
			previous_new = before.get("consignor_status") or ""
			previous_legacy = before.get("contract_status") or ""
			new_changed = new != previous_new
			legacy_changed = legacy != previous_legacy

			automatic = doc.flags.get("consignor_status_automatic_fields")
			if automatic is not None:
				# Already synchronized during this save.
				return

			if new_changed and legacy_changed and new != legacy:
				frappe.throw(_("Consignor Status and the previous Contract Status must match."))
			if new_changed:
				# Clearing the main field is left to mandatory validation.
				if not new:
					doc.flags.consignor_status_automatic_fields = []
					return
				chosen = new
			elif legacy_changed:
				if not legacy:
					# The compatibility field cannot erase the main status.
					chosen = new or previous_legacy
				else:
					chosen = legacy
			elif not new:
				chosen = legacy
			elif not legacy:
				chosen = new
			else:
				chosen = new

			automatic = []
			if not new_changed and chosen != new:
				automatic.append("consignor_status")
			if not legacy_changed and chosen != legacy:
				automatic.append("contract_status")
			if legacy_changed and not legacy:
				automatic.append("contract_status")
			doc.flags.consignor_status_automatic_fields = automatic

	doc.consignor_status = chosen or None
	doc.contract_status = chosen or None


def get_status_display(doc):
	name = effective_status(doc)
	record = (
		frappe.db.get_value("Consignor Status", name, ["description", "colour"], as_dict=True)
		if name else None
	)
	colour = record.get("colour") if record else None
	return frappe._dict(
		name=name,
		description=(record.get("description") or "") if record else "",
		colour=colour if valid_colour(colour) else "",
	)
