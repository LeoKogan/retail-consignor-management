# Copyright (c) 2026, Nardo and contributors
"""Products with variants.

Each variant is a Consignor Product of its own, linked to the main product, so drop-offs, returns,
stock, sales and the ledger treat it like any other product. The main product only groups them: it
becomes an ERPNext template Item, which can't be stocked or sold.
"""

import re

import frappe
from frappe import _
from frappe.utils import cstr


MAX_OPTIONS = 2
# Created once. After that, consignor managers keep the list in Consignor Variant Option.
DEFAULT_OPTIONS = (
	("Size", ("XS", "S", "M", "L", "XL", "XXL", "One Size")),
	("Color", ("Black", "White", "Grey", "Brown", "Beige", "Red", "Pink", "Orange", "Yellow", "Green", "Blue",
	           "Purple", "Gold", "Silver", "Multicolor")),
	("Design", ()),
	("Scent", ()),
)
SPELLINGS = {"color": "Colour"}  # ERPNext's setup already creates the attribute Colour


def ensure_variant_options():
	if frappe.db.exists("Consignor Variant Option", {}):
		return
	for order, (name, values) in enumerate(DEFAULT_OPTIONS, start=1):
		frappe.get_doc(
			{
				"doctype": "Consignor Variant Option",
				"option_name": name,
				"enabled": 1,
				"sort_order": order * 10,
				"allowed_values": "\n".join(values),
			}
		).insert(ignore_permissions=True)


def get_option_list():
	"""The options to choose from. An option without values takes any value."""
	return [
		{"name": o.option_name, "values": [v.strip() for v in (o.allowed_values or "").splitlines() if v.strip()]}
		for o in frappe.get_all(
			"Consignor Variant Option",
			filters={"enabled": 1},
			fields=["option_name", "allowed_values"],
			order_by="sort_order asc, option_name asc",
		)
	]


def match_options(options, names_only=False, known=()):
	"""Write options and values the way the list does. Returns (options, error).

	`known` are the options of an existing product, which may have left the list since.
	"""
	listed, matched = {o["name"].lower(): o for o in get_option_list()}, {}
	known = {name.lower() for name in known}
	if len(options) > MAX_OPTIONS and not known:
		return None, _("A product can have up to {0} options.").format(MAX_OPTIONS)
	for name, value in options.items():
		option = listed.get(name.lower())
		if not option and name.lower() in known:
			matched[name] = value
			continue
		if not option:
			return None, _("{0} is not an option. Choose from: {1}.").format(name, ", ".join(o["name"] for o in listed.values()))
		if not names_only and option["values"]:
			found = next((v for v in option["values"] if v.lower() == value.lower()), None)
			if not found:
				return None, _("{0} is not a {1}. Choose from: {2}.").format(value, option["name"], ", ".join(option["values"]))
			value = found
		matched[option["name"]] = value
	return matched, None


def get_variants(product, **filters):
	return [
		frappe.get_doc("Consignor Product", name)
		for name in frappe.get_all(
			"Consignor Product",
			filters={"variant_of": product, **filters},
			order_by="creation asc, name asc",
			pluck="name",
		)
	]


def get_options(doc):
	return {cstr(r.option_name).strip(): cstr(r.option_value).strip() for r in doc.get("variant_options") or []}


def _same(options):
	return {name.lower(): value.lower() for name, value in options.items()}


def validate_variants(doc):
	rows, options = doc.get("variant_options") or [], get_options(doc)
	if len({name.lower() for name in options}) != len(rows) or not all(options):
		frappe.throw(_("Give each option a different name, such as Size or Color."))
	before = doc.get_doc_before_save()
	if before:
		if (before.variant_of or None) != (doc.variant_of or None):
			frappe.throw(_("A variant can't be moved to another product. Create a new one."))
		if bool(before.has_variants) != bool(doc.has_variants) and (
			before.get("item") or before.qty_on_hand or frappe.db.exists("Consignor Product", {"variant_of": doc.name})
		):
			frappe.throw(_("Has Variants can't be changed once the product is approved, stocked or has variants."))
		if before.get("item") and _same(get_options(before)) != _same(options):
			frappe.throw(_("The options can't be changed after approval. Create a new variant."))

	# Products made before an option left the list keep it.
	if options and (doc.has_variants or doc.variant_of) and not (before and _same(get_options(before)) == _same(options)):
		known = get_options(frappe.get_doc("Consignor Product", doc.variant_of)) if doc.variant_of else ()
		options, error = match_options(options, names_only=bool(doc.has_variants), known=known)
		if error:
			frappe.throw(error)
		for row, (name, value) in zip(rows, options.items(), strict=True):
			row.option_name, row.option_value = name, value

	if doc.has_variants:
		if doc.variant_of:
			frappe.throw(_("A variant can't have variants of its own."))
		if not options:
			frappe.throw(_("Add at least one option, such as Size or Color, for a product with variants."))
		for row in rows:
			row.option_name, row.option_value = cstr(row.option_name).strip(), None
	elif doc.variant_of:
		validate_variant(doc, options)
	elif rows:
		doc.set("variant_options", [])


def validate_variant(doc, options):
	main = frappe.get_doc("Consignor Product", doc.variant_of)
	if not main.has_variants or main.email_id != doc.email_id:
		frappe.throw(_("{0} is not a product with variants of this consignor.").format(main.name))
	names = list(get_options(main))
	if set(_same(options)) != {name.lower() for name in names} or not all(options.values()):
		frappe.throw(_("Give the variant a value for: {0}.").format(", ".join(names)))
	values = {name.lower(): value for name, value in options.items()}
	doc.set("variant_options", [])
	for name in names:
		doc.append("variant_options", {"option_name": name, "option_value": values[name.lower()]})
	for other in get_variants(main.name):
		if other.name != doc.name and _same(get_options(other)) == _same(options):
			frappe.throw(
				_("{0} already has the variant {1}.").format(main.product_name, " / ".join(get_options(other).values()))
			)


def create_variant(main, values, sku, price, barcode=None, keep_sku=False):
	"""Add one variant to a main product. It waits for approval like any new product."""
	names, values = list(get_options(main)), [cstr(v).strip() for v in values or []]
	if len(names) != len(values):
		frappe.throw(_("Give the variant a value for: {0}.").format(", ".join(names)))
	variant = frappe.get_doc(
		{
			"doctype": "Consignor Product",
			"variant_of": main.name,
			"variant_options": [
				{"option_name": name, "option_value": value} for name, value in zip(names, values, strict=True)
			],
			"product_name": f"{main.product_name} - {' / '.join(values)}"[:140],
			"product_sku": sku,
			"product_barcode": barcode or None,
			"product_sell_price": price,
			"sale_price": price,
			"approval_status": "Pending Manager Approval",
			"status": "Pending Manager Approval",
			"active": 0,
			"qty_on_hand": 0,
			"quantity_in_stock": 0,
			**{
				f: main.get(f)
				for f in ("email_id", "consignor_code", "consignor_prefix", "brand", "description", "product_description")
			},
		}
	)
	variant.flags.keep_sku = keep_sku
	return variant.insert()


def decide_waiting_variants(main):
	"""Approving or rejecting a main product also decides the variants that are waiting with it."""
	for variant in get_variants(main.name, approval_status="Pending Manager Approval"):
		variant.approval_status = variant.status = main.approval_status
		variant.save(ignore_permissions=True)


# ERPNext Items ---------------------------------------------------------------


def get_item_attributes(doc):
	"""Rows for the Attributes table of the ERPNext Item, creating missing Item Attributes and values."""
	rows = []
	for name, value in get_options(doc).items():
		attribute = frappe.db.get_value("Item Attribute", {"attribute_name": name}, "name")
		if not attribute and name.lower() in SPELLINGS:
			attribute = frappe.db.get_value("Item Attribute", {"attribute_name": SPELLINGS[name.lower()]}, "name")
		if attribute:
			attribute = frappe.get_doc("Item Attribute", attribute)
		else:
			attribute = frappe.get_doc({"doctype": "Item Attribute", "attribute_name": name})
			attribute.insert(ignore_permissions=True)
		if attribute.get("numeric_values") or attribute.get("disabled"):
			frappe.throw(
				_("ERPNext already uses the attribute {0} for numbers, or has it disabled. Name the option differently.").format(name)
			)
		row = {"attribute": attribute.name}
		if doc.variant_of:
			row["attribute_value"] = _get_attribute_value(attribute, value)
		rows.append(row)
	return rows


def _get_attribute_value(attribute, value):
	"""The shop's own name for a value: S is found as Small when that is its abbreviation."""
	existing = attribute.get("item_attribute_values") or []
	for field in ("attribute_value", "abbr"):
		for row in existing:
			if cstr(row.get(field)).strip().lower() == value.lower():
				return row.attribute_value
	attribute.append("item_attribute_values", {"attribute_value": value, "abbr": value})
	attribute.save(ignore_permissions=True)
	return value


def get_barcode(product):
	"""The code itself. Desk's Barcode field stores a drawing that contains it."""
	value = cstr(product.get("product_barcode")).strip()
	if value.startswith("<"):
		found = re.search(r'data-barcode-value="([^"]*)"', value)
		value = found.group(1).strip() if found else ""
	return value


def is_ean(code):
	"""Whether the check digit is right. ERPNext refuses an EAN barcode whose check digit is wrong."""
	if not (code.isascii() and code.isdigit() and len(code) in (8, 13)):
		return False
	total = sum(int(digit) * (3 if i % 2 else 1) for i, digit in enumerate(reversed(code)))
	return total % 10 == 0
