# Copyright (c) 2026, Nardo and contributors
"""Read new products, with or without variants, from a CSV or Excel file."""

import frappe
from frappe import _

from retail_consignor_management.order_import import _text
from retail_consignor_management.sku import add_code, get_consignor_code, with_consignor_code
from retail_consignor_management.variants import get_options, get_variants, match_options

MAX_PRODUCTS = 300
COLUMNS = {
	"name": ("name", "product name"),
	"sku": ("sku", "product sku"),
	"price": ("price", "retail price"),
	"description": ("description", "product description"),
	"barcode": ("barcode",),
	"variant_of": ("variant of",),
	"options": ("options",),
	"sell_online": ("sell online",),
}
REQUIRED = {"name": "Name", "sku": "SKU", "price": "Price", "description": "Description"}


def _price(value):
	try:
		price = float(_text(value).replace("$", "").replace(",", ""))
	except ValueError:
		return None
	return round(price, 2) if 0 < price < 10_000_000 else None


def _options(text):
	"""Size: S; Color: Red -> {"Size": "S", "Color": "Red"}, or None if it is written differently."""
	options = {}
	for part in filter(None, (p.strip() for p in text.split(";"))):
		name, colon, value = (s.strip() for s in part.partition(":"))
		if not colon or not name or not value or name.lower() in (o.lower() for o in options):
			return None
		options[name] = value
	return options or None


def match_products(rows, consignor, keep_sku=False):
	"""Return (products, errors). Each product holds its variants. `keep_sku` leaves the SKUs as written."""
	header = [_text(cell).lower() for cell in (rows[0] if rows else [])]
	columns = {
		field: next((header.index(h) for h in headers if h in header), None) for field, headers in COLUMNS.items()
	}
	if any(columns[field] is None for field in REQUIRED):
		return [], [_("The first row must have the column names Name, SKU, Price and Description.")]

	in_file = {
		_text(row[columns["sku"]]).lower() for row in rows[1:] if columns["sku"] < len(row)
	}

	def write_sku(sku):
		return sku[:140] if keep_sku else with_consignor_code(sku, consignor)

	def find_main(sku):
		"""The product a variant belongs to, which may have the code although the file leaves it out."""
		if keep_sku and sku.lower() not in in_file and not _get_existing(sku, consignor):
			with_code = add_code(sku, get_consignor_code(consignor))
			if _get_existing(with_code, consignor):
				return with_code
		return write_sku(sku)

	products, variants, errors, skus, barcodes = {}, [], [], set(), set()
	count = 0
	for number, row in enumerate(rows[1:], start=2):
		cells = [_text(cell) for cell in row]
		if not any(cells):
			continue
		count += 1
		line = {
			field: cells[i] if i is not None and i < len(cells) else "" for field, i in columns.items()
		}

		def fail(message, number=number):
			errors.append(_("Row {0}: {1}").format(number, message))

		if not line["sku"]:
			fail(_("the SKU is missing."))
			continue
		sku = write_sku(line["sku"])
		if sku.lower() in skus:
			fail(_("SKU {0} is in the file twice.").format(sku))
			continue
		skus.add(sku.lower())
		if frappe.db.exists("Consignor Product", sku):
			fail(_("SKU {0} is already used.").format(sku))
			continue
		price = _price(line["price"])
		if price is None:
			fail(_("price '{0}' for SKU {1} must be a number above zero.").format(line["price"], sku))
			continue
		barcode = line["barcode"]
		if barcode:
			if barcode.lower() in barcodes:
				fail(_("barcode {0} is in the file twice.").format(barcode))
				continue
			barcodes.add(barcode.lower())
			if frappe.db.exists("Consignor Product", {"product_barcode": barcode}) or frappe.db.exists(
				"Item Barcode", {"barcode": barcode}
			):
				fail(_("barcode {0} is already used.").format(barcode))
				continue

		if line["variant_of"]:
			options = _options(line["options"])
			if not options:
				fail(_("write the options of a variant as Size: S; Color: Red."))
				continue
			main = find_main(line["variant_of"])
			existing = _get_existing(main, consignor)
			options, error = match_options(options, known=existing["options"] if existing else ())
			if error:
				fail(error)
				continue
			variants.append((fail, main, options, {"sku": sku, "price": price, "barcode": barcode}))
			continue
		missing = [label for field, label in REQUIRED.items() if not line[field]]
		if missing:
			fail(_("{0} is missing.").format(", ".join(missing)))
			continue
		products[sku.lower()] = {
			"name": line["name"][:140], "sku": sku, "price": price, "description": line["description"],
			"barcode": barcode, "options": [], "variants": [], "existing": False,
			"sell_online": int(line["sell_online"].lower() in ("yes", "y", "true", "1", "x")),
		}

	for fail, main, options, variant in variants:
		product = products.get(main.lower()) or _get_existing(main, consignor)
		if not product:
			fail(_("{0} is not a product in this file, or one of this consignor's products with variants.").format(main))
			continue
		products[main.lower()] = product
		product["options"] = product["options"] or list(options)
		values = {name.lower(): value for name, value in options.items()}
		if set(values) != {name.lower() for name in product["options"]}:
			fail(_("the variants of {0} need these options: {1}.").format(main, ", ".join(product["options"])))
			continue
		variant["values"] = [values[name.lower()] for name in product["options"]]
		key = [v.lower() for v in variant["values"]]
		if key in product.setdefault("used", []):
			fail(_("{0} already has the variant {1}.").format(main, " / ".join(variant["values"])))
			continue
		product["used"].append(key)
		product["variants"].append(variant)

	for product in products.values():
		product.pop("used", None)
	if count > MAX_PRODUCTS:
		errors = [_("The file has more than {0} products. Split it into smaller files.").format(MAX_PRODUCTS)]
	elif not count:
		errors.append(_("The file has no products."))
	return list(products.values()), errors


def _get_existing(sku, consignor):
	name = frappe.db.get_value("Consignor Product", {"name": sku, "email_id": consignor, "has_variants": 1}, "name")
	if not name:
		return None
	doc = frappe.get_doc("Consignor Product", name)
	return {
		"name": doc.product_name, "sku": doc.name, "price": None, "description": None, "barcode": None,
		"options": list(get_options(doc)), "variants": [], "existing": True,
		"used": [[v.lower() for v in get_options(variant).values()] for variant in get_variants(doc.name)],
	}
