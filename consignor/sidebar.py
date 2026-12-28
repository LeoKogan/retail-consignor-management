"""Consignors menu section for the Selling, Stock and Buying desk sidebars.

Crafted Goods / consignor app.

Frappe 16 (16.63) no longer renders the old "Workspace Sidebar" doctype: it is kept only as an
archive. The desk now draws the "Sidebar" doctype, whose standard rows ERPNext ships as files
(erpnext/<module>/sidebar/<name>/<name>.json) and re-imports on every `bench migrate`. Editing
those rows in the database would therefore be undone by the next migrate or ERPNext upgrade.

Frappe 16 layers customizations on top of an app's sidebar instead:
    app base (files)  ->  site layer ("Custom Sidebar", user = "")  ->  each user's own layer
The site layer stores only its differences from the base, as anchored rows, so items ERPNext
adds or reorders later still come through.

This module keeps a collapsible "Consignors" section, listing every top-level Consignor
DocType, in the SITE layer of the Selling, Stock and Buying sidebars. It runs from
`after_migrate` (see consignor/install.py), is idempotent, and only writes when something is
missing or out of date. It never removes anything the site or a user arranged.

DocTypes are discovered at migrate time, so this works whether the Consignor DocTypes are the
custom DocTypes in the CRAFTED module (a copy of production) or this app's own DocTypes in the
"Consignor" module. Child tables (istable = 1) are skipped because they have no list view.
"""

import frappe

# Desk sidebars that get the Consignors section (Sidebar document names).
TARGET_SIDEBARS = ("Selling", "Stock", "Buying")

SECTION_LABEL = "Consignors"
SECTION_ICON = "users"  # lucide icon name, same icon set ERPNext uses for its sections


def get_consignor_doctypes() -> list[str]:
	"""Top-level Consignor DocTypes on this site, alphabetical, child tables excluded."""
	rows = frappe.get_all(
		"DocType",
		filters={"istable": 0, "module": "Consignor"},
		fields=["name"],
		order_by="name asc",
	)
	# "Store Consignor" and every "Consignor ..." DocType match on "consignor".
	return [r.name for r in rows if "consignor" in r.name.lower()]


def _section_row() -> dict:
	"""The collapsible section header, shaped like ERPNext's own sections (Reports, Setup...)."""
	return {
		"type": "Section Break",
		"label": SECTION_LABEL,
		"link_type": "DocType",
		"icon": SECTION_ICON,
		"indent": 1,  # marks a collapsible section header
		"collapsible": 1,
		"keep_closed": 1,  # collapsed until the user opens it
		"child": 0,
		"added": 1,  # a row this layer adds
	}


def _link_row(doctype: str) -> dict:
	"""One DocType link inside the Consignors section."""
	return {
		"type": "Link",
		"label": doctype,
		"link_type": "DocType",
		"link_to": doctype,
		"child": 1,  # belongs to the nearest section above
		"indent": 0,
		"collapsible": 1,
		"keep_closed": 0,
		"added": 1,
	}


def _is_consignor_section(item: dict) -> bool:
	return item.get("type") == "Section Break" and item.get("label") == SECTION_LABEL


def _section_bounds(items: list[dict]) -> tuple[int, int] | None:
	"""(start, end) indexes of the Consignors section including its child rows, or None."""
	for i, item in enumerate(items):
		if _is_consignor_section(item):
			end = i + 1
			while end < len(items) and items[end].get("child") and items[end].get("type") != "Section Break":
				end += 1
			return i, end
	return None


def _desired_arrangement(current: list[dict], doctypes: list[str]) -> list[dict] | None:
	"""Return the arrangement with an up-to-date Consignors section, or None if nothing changes.

	Existing rows are kept exactly as they are (including `added` flags), so the site's other
	customizations are preserved. Only the Consignors section and its links are added.
	"""
	wanted = [_link_row(dt) for dt in doctypes]
	bounds = _section_bounds(current)

	if bounds is None:
		# Append after everything, like a new section at the bottom of the sidebar.
		return [*current, _section_row(), *wanted]

	start, end = bounds
	present = {
		item.get("link_to")
		for item in current[start + 1 : end]
		if item.get("link_type") == "DocType"
	}
	missing = [row for row in wanted if row["link_to"] not in present]
	if not missing:
		return None
	# Add only the DocTypes that are not listed yet, at the end of the section.
	return [*current[:end], *missing, *current[end:]]


def sync_consignor_sidebar_sections() -> dict:
	"""Ensure the Consignors section exists on each target sidebar's site layer.

	Safe to run repeatedly. Returns a per-sidebar summary for logging / verification.
	"""
	# Earlier Frappe 16 releases use Workspace Sidebar and have no Custom Sidebar.
	if not frappe.db.exists("DocType", "Custom Sidebar") or not frappe.db.exists("DocType", "Sidebar"):
		return {"doctypes": [], "sidebars": {}}
	try:
		from frappe.desk.doctype.custom_sidebar.address import SidebarAddress
		from frappe.desk.doctype.custom_sidebar.custom_sidebar import arrangement_of, write_layer
	except ImportError:
		return {"doctypes": [], "sidebars": {}}

	doctypes = get_consignor_doctypes()
	result = {"doctypes": doctypes, "sidebars": {}}
	if not doctypes:
		return result

	for sidebar in TARGET_SIDEBARS:
		if not frappe.db.exists("Sidebar", sidebar):
			result["sidebars"][sidebar] = "missing"
			continue

		address = SidebarAddress.of(sidebar=sidebar)
		# The site layer as it stands (base + site layer), hidden rows included.
		current = arrangement_of(address, None)
		desired = _desired_arrangement(current, doctypes)
		if desired is None:
			result["sidebars"][sidebar] = "unchanged"
			continue

		# Store through Frappe's own layer writer, so the rows are reduced to an anchored
		# delta exactly as if a Workspace Manager had added the section in the sidebar editor.
		write_layer(address, None, desired)
		result["sidebars"][sidebar] = "updated"

	if any(v == "updated" for v in result["sidebars"].values()):
		frappe.clear_cache()
	return result

