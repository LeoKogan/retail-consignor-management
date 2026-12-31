"""Consignor statuses and compatibility with the former contract_status field."""

import colorsys
import hashlib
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


# Shared by the portal picker and the Desk indicators.
# Custom statuses keep the colour saved on their Consignor Status record.
STATUS_COLOURS = {name: colour for name, (_, colour) in DEFAULT_STATUSES.items()}
STATUS_COLOURS.update({
	"Doing Business": "#16a34a",
	"Terminated": "#e57373",  # Pale red, shown in italics.
})

# Nearest Desk themes, used alongside the exact colour applied by the app.
STATUS_DESK_THEMES = {
	"New": "blue",
	"Doing Business": "green",
	"On Hold": "cyan",
	"Leaving Selling Stock": "orange",
	"Leaving Return Stock": "purple",
	"Terminated": "red",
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


def desk_status_theme(name, colour):
	if name in STATUS_DESK_THEMES:
		return STATUS_DESK_THEMES[name]
	rgb = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
	palette = {
		"blue": (37, 99, 235),
		"green": (22, 163, 74),
		"cyan": (8, 145, 178),
		"orange": (217, 119, 6),
		"purple": (147, 51, 234),
		"pink": (219, 39, 119),
		"red": (220, 38, 38),
	}
	return min(palette, key=lambda theme: sum((a - b) ** 2 for a, b in zip(rgb, palette[theme])))


def build_status_colours(records, statuses=()):
	"""Return one colour per status, including custom and imported legacy values."""
	saved = {r.get("name"): r.get("colour") for r in records}
	colours = dict(STATUS_COLOURS)
	for name, colour in saved.items():
		if name and valid_colour(colour):
			colours[name] = colour.lower()
	# Keep these 2 colours consistent with the picker's display requirements.
	for name in ("Doing Business", "Terminated"):
		colours[name] = STATUS_COLOURS[name]

	used = set(colours.values())
	for name in sorted({n for n in list(saved) + list(statuses) if n}):
		if name in colours:
			continue
		# Generate a stable, distinct colour without writing to the database.
		seed = int.from_bytes(hashlib.sha256(str(name).encode("utf-8")).digest()[:4], "big")
		# Choose the candidate furthest from existing colours so statuses remain distinct.
		existing = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in used]
		best = None
		best_distance = -1
		for attempt in range(24):
			hue = ((seed % 360) + attempt * 15) % 360 / 360
			rgb = tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, 0.40, 0.72))
			distance = min((sum((x - y) ** 2 for x, y in zip(rgb, old)) for old in existing), default=0)
			if distance > best_distance:
				best_distance = distance
				best = rgb
		colour = "#" + "".join(f"{c:02x}" for c in best)
		attempt = 0
		while colour in used:
			attempt += 1
			rgb = colorsys.hls_to_rgb(((seed + attempt) % 360) / 360, 0.35 + (attempt % 7) * 0.02, 0.75)
			colour = "#" + "".join(f"{round(c * 255):02x}" for c in rgb)
		colours[name] = colour
		used.add(colour)
	return colours


def get_status_colours():
	records = frappe.get_all("Consignor Status", fields=["name", "colour"], limit_page_length=0)
	rows = frappe.get_all(
		"Store Consignor", fields=["consignor_status", "contract_status"], limit_page_length=0
	)
	return build_status_colours(records, [effective_status(row) for row in rows])


def desk_status_colours():
	return {
		name: {"colour": colour, "theme": desk_status_theme(name, colour)}
		for name, colour in get_status_colours().items()
	}


@frappe.whitelist(methods=["GET"])
def get_desk_status_colours():
	from retail_consignor_management.permissions import is_staff

	if not is_staff():
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return desk_status_colours()


def extend_bootinfo(bootinfo):
	from retail_consignor_management.permissions import is_staff

	if is_staff() and frappe.db.table_exists("Consignor Status") and frappe.db.table_exists("Store Consignor"):
		bootinfo["consignor_status_colours"] = desk_status_colours()
