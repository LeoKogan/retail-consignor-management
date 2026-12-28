# Copyright (c) 2026, Nardo and contributors
"""Read the product file that Shopify exports. It is a one-time copy, nothing stays connected.

Products that fit are returned, the others are skipped with a reason.
Stock figures are ignored, because stock comes from drop-offs.
"""

import re
from html import unescape

import frappe
from frappe import _
from frappe.utils import cstr

from retail_consignor_management.order_import import _text
from retail_consignor_management.product_import import _price
from retail_consignor_management.sku import with_consignor_code
from retail_consignor_management.variants import MAX_OPTIONS, get_option_list, match_options

# Shopify renamed its columns, and both kinds of file are around.
COLUMNS = {
	"handle": ("url handle", "handle"),
	"title": ("title",),
	"description": ("description", "body (html)", "body html"),
	"status": ("status",),
	"gift_card": ("gift card",),
	"sku": ("sku", "variant sku"),
	"barcode": ("barcodes", "barcode", "variant barcode"),
	"price": ("price", "variant price"),
	"image": ("product image url", "image src"),
	"variant_image": ("variant image url", "variant image"),
	**{f"name{n}": (f"option{n} name",) for n in (1, 2, 3)},
	**{f"value{n}": (f"option{n} value",) for n in (1, 2, 3)},
}
OPTION_NAMES = {"colour": "Color", "fragrance": "Scent", "style": "Design", "pattern": "Design", "print": "Design"}
OPTION_VALUES = {
	"extra small": "XS", "x-small": "XS", "small": "S", "medium": "M", "large": "L", "extra large": "XL",
	"x-large": "XL", "xx-large": "XXL", "2xl": "XXL", "one size fits all": "One Size", "os": "One Size",
	"gray": "Grey", "multicolour": "Multicolor", "multi": "Multicolor",
}
MAX_VARIANTS = 100
MAX_PICTURES = 5
IMAGE_HOST = "cdn.shopify.com"
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def is_shopify_file(rows):
	header = {_text(cell).lower() for cell in (rows[0] if rows else [])}
	return "title" in header and bool(header & {"handle", "url handle"})


def plain_text(html):
	text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", "", cstr(html))
	text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)\s*>", "\n", text)
	text = unescape(re.sub(r"<[^>]*>", "", text)).replace("\xa0", " ")
	# Text such as &lt;b&gt; must not turn into markup again.
	text = text.replace("<", "").replace(">", "")
	return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _sku_part(text):
	return re.sub(r"[^A-Z0-9]+", "-", cstr(text).upper()).strip("-")


class _Skip(Exception):
	pass


def read_shopify(rows, consignor, keep_sku=False):
	"""Return (products, skipped). Each product is ready to create; pictures are web links.

	`keep_sku` leaves the SKUs of the file as written. SKUs that are made here always get the code.
	"""
	header = [_text(cell).lower() for cell in rows[0]]
	columns = {f: next((header.index(h) for h in names if h in header), None) for f, names in COLUMNS.items()}
	groups = {}
	for row in rows[1:]:
		line = {f: _text(row[i]) if i is not None and i < len(row) else "" for f, i in columns.items()}
		if line["handle"] or line["title"]:
			groups.setdefault((line["handle"] or line["title"]).lower(), []).append(line)

	known = {option["name"].lower(): option["name"] for option in get_option_list()}
	products, skipped, used = [], [], {"skus": set(), "barcodes": set()}
	for lines in groups.values():
		title = next((line["title"] for line in lines if line["title"]), lines[0]["handle"])
		try:
			products.append(_read_product(title, lines, consignor, known, used, keep_sku))
		except _Skip as reason:
			skipped.append({"name": title, "reason": str(reason)})
	return products, skipped


def _read_product(title, lines, consignor, known, used, keep_sku):
	first = lines[0]
	status = next((line["status"].lower() for line in lines if line["status"]), "active")
	if status != "active":
		raise _Skip(_("it is not active in Shopify ({0}).").format(status))
	if first["gift_card"].lower() in ("true", "yes", "1"):
		raise _Skip(_("it is a gift card."))
	# Rows with only a picture have no price and no option value.
	sold = [line for line in lines if line["price"] or line["value1"]]
	if not sold:
		raise _Skip(_("it has no price."))
	if len(sold) > MAX_VARIANTS:
		raise _Skip(_("it has more than {0} variants.").format(MAX_VARIANTS))

	names, variants, extra = _read_options(first, sold, known)
	base = _sku_part(first["handle"] or title)[:90] or "PRODUCT"
	pictures = list(dict.fromkeys(line["image"] for line in lines if line["image"]))[:MAX_PICTURES]
	description = "\n".join(filter(None, [plain_text(first["description"]) or title, *extra]))
	product = {
		"name": title[:140], "description": description, "options": names, "variants": [], "existing": False,
		"pictures": pictures, "price": None, "barcode": "", "notes": [],
	}
	own_skus = [line["sku"].lstrip("'") for line in sold]
	taken = set()

	def write_sku(sku, own):
		sku = re.sub(r'[<>"\s]+', " ", sku).strip()
		return sku[:140] if own and keep_sku else with_consignor_code(sku, consignor)

	def take_sku(sku, own=False):
		sku = write_sku(sku, own)
		if sku.lower() in used["skus"] or sku.lower() in taken:
			raise _Skip(_("SKU {0} is in the file more than once.").format(sku))
		if frappe.db.exists("Consignor Product", sku):
			raise _Skip(_("SKU {0} is already here.").format(sku))
		taken.add(sku.lower())
		return sku

	def read_line(line, sku, own):
		price = _price(line["price"])
		if price is None:
			raise _Skip(_("the price '{0}' is not a number above zero.").format(line["price"]))
		return {"sku": take_sku(sku, own), "price": price, "barcode": _barcode(line["barcode"], used, product["notes"])}

	if not names:
		sku = own_skus[0]
		if not sku:
			sku = base
			product["notes"].append(_("had no SKU, so we made one"))
		product.update(read_line(sold[0], sku, own=bool(own_skus[0])))
	else:
		product["sku"] = take_sku(base)
		made = False
		for line, sku, values in zip(sold, own_skus, variants, strict=True):
			own = True
			# Shopify allows the same SKU, or none, on several variants.
			if not sku or own_skus.count(sku) > 1 or write_sku(sku, True).lower() in taken:
				own, sku = False, "-".join([sku or base, *map(_sku_part, values)])
			made = made or not own
			variant = {**read_line(line, sku, own), "values": values}
			if line["variant_image"] and line["variant_image"] != (pictures or [None])[0]:
				variant["pictures"] = [line["variant_image"]]
			product["variants"].append(variant)
		product["price"] = min(variant["price"] for variant in product["variants"])
		if made:
			product["notes"].append(_("some variants had no SKU of their own, so we made one"))
	used["skus"] |= taken
	return product


def _read_options(first, sold, known):
	"""Return (option names, the values of each variant, lines for the description)."""
	options = []
	for n in (1, 2, 3):
		name, values = first[f"name{n}"], [line[f"value{n}"] for line in sold]
		if name and any(values) and {v.lower() for v in values} != {"default title"}:
			options.append((OPTION_NAMES.get(name.lower(), known.get(name.lower(), name)), values))
	# An option with one value tells nothing apart, so it goes to the description.
	extra = []
	for option in list(options):
		name, values = option
		same = len({v.lower() for v in values}) == 1
		if same and (len(sold) == 1 or name.lower() not in known or len(options) > MAX_OPTIONS):
			options.remove(option)
			extra.append(f"{name}: {values[0]}")
	if len(sold) > 1 and not options:
		raise _Skip(_("its variants have no options that tell them apart."))
	if len(options) > MAX_OPTIONS:
		raise _Skip(
			_("it has {0} options ({1}), and we allow {2}.").format(len(options), ", ".join(o[0] for o in options), MAX_OPTIONS)
		)
	names = [name for name, _values in options]
	if len({name.lower() for name in names}) != len(names):
		raise _Skip(_("two of its options are both a {0} here.").format(names[0]))
	variants = []
	for row in zip(*(values for _name, values in options), strict=True) if options else []:
		row = [OPTION_VALUES.get(v.lower(), v) for v in row]
		if not all(row) or any(v.startswith("gid:") for v in row):
			raise _Skip(_("a variant has no readable value for {0}.").format(", ".join(names)))
		matched, error = match_options(dict(zip(names, row, strict=True)))
		if error:
			raise _Skip(error)
		values = [plain_text(v)[:60] for v in matched.values()]
		if [v.lower() for v in values] in [[v.lower() for v in other] for other in variants]:
			raise _Skip(_("it has the variant {0} twice.").format(" / ".join(values)))
		variants.append(values)
	return names, variants, [plain_text(line) for line in extra]


def _barcode(text, used, notes):
	"""The first barcode, or nothing if another product has it. A barcode is optional."""
	barcode = re.split(r"[,;|\s]+", text.strip().lstrip("'").strip())[0]
	if not barcode:
		return ""
	if (
		barcode.lower() in used["barcodes"]
		or frappe.db.exists("Consignor Product", {"product_barcode": barcode})
		or frappe.db.exists("Item Barcode", {"barcode": barcode})
	):
		notes.append(_("barcode {0} is already used, so it was left out").format(barcode))
		return ""
	used["barcodes"].add(barcode.lower())
	return barcode


def download_picture(url):
	"""Return (file name, content) of a picture on Shopify's own server. No other address is opened."""
	from io import BytesIO
	from urllib.parse import urlsplit

	import requests
	from PIL import Image

	parts = urlsplit(cstr(url).strip())
	if parts.scheme != "https" or parts.netloc.lower() != IMAGE_HOST:
		frappe.throw(_("Only pictures stored by Shopify can be copied."))
	query = "&".join(filter(None, [parts.query, "width=1600"]))
	content = b""
	try:
		with requests.get(
			f"https://{IMAGE_HOST}{parts.path}?{query}", timeout=(5, 20), stream=True, allow_redirects=False
		) as response:
			if response.status_code != 200:
				raise ValueError("no picture")
			for chunk in response.iter_content(64 * 1024):
				content += chunk
				if len(content) > MAX_IMAGE_BYTES:
					raise ValueError("too large")
		image = Image.open(BytesIO(content))
		extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}[image.format]
		image.verify()
	except Exception:
		frappe.throw(_("The picture could not be copied from Shopify."))
	stem = re.sub(r"[^A-Za-z0-9_-]+", "-", parts.path.rsplit("/", 1)[-1].rsplit(".", 1)[0])[:80] or "picture"
	return f"{stem}.{extension}", content
