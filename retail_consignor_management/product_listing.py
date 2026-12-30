"""Server-side filters and sorting for the displayed consignor product list."""

import re
from decimal import Decimal

FILTER_FIELDS = ("search", "product_name", "sku", "price_min", "price_max", "holding", "holding_status")
SORT_FIELDS = ("photo", "sku", "product_name", "price", "rate", "holding", "status")
SORT_DIRECTIONS = ("asc", "desc")
HOLDING_OPTIONS = (("in_stock", "In stock"), ("no_stock", "No stock"), ("negative", "Negative"))
STATUS_LABELS = {
	"Pending Manager Approval": "In review",
	"Pending Approval": "In review",
	"Pending": "In review",
	"Rejected": "Not accepted",
}
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z")


def parse_filters(args, statuses):
	def value(key):
		raw = args.get(key)
		return raw.strip() if isinstance(raw, str) else ""

	selected = {key: value(key) for key in FILTER_FIELDS}
	errors = []
	for key, label in (("price_min", "Minimum price"), ("price_max", "Maximum price")):
		if selected[key] and not NUMBER.match(selected[key]):
			errors.append(label + " must be a number.")
	if not errors and selected["price_min"] and selected["price_max"]:
		if Decimal(selected["price_min"]) > Decimal(selected["price_max"]):
			errors.append("Minimum price cannot be greater than maximum price.")
	if selected["holding_status"] and selected["holding_status"] not in statuses:
		errors.append("Unknown status.")
	if selected["holding"] and selected["holding"] not in dict(HOLDING_OPTIONS):
		errors.append("Unknown holding filter.")

	sort = value("sort")
	direction = value("direction")
	if sort not in SORT_FIELDS:
		sort = ""
	if sort:
		direction = direction if direction in SORT_DIRECTIONS else "asc"
	else:
		direction = ""
	return selected, sort, direction, errors


def decimal(value):
	return Decimal(str(value or 0))


def prices(product, variants):
	if product.get("has_variants"):
		return [decimal(v.get("product_sell_price")) for v in variants]
	price = product.get("product_sell_price")
	return [decimal(price if price is not None else product.get("sale_price"))]


def status(product):
	return product.get("approval_status") or "Pending Manager Approval"


def status_label(value):
	return STATUS_LABELS.get(value or "Pending", value)


def holding_state(quantity):
	quantity = int(quantity or 0)
	return "in_stock" if quantity > 0 else "negative" if quantity < 0 else "no_stock"


def contains(text, value):
	return text.casefold() in str(value or "").casefold()


def matches(product, variants, selected, holding=0):
	own_variants = [v for v in variants if v.get("email_id") == product.get("email_id")]
	if selected["product_name"]:
		names = [product.get("product_name")] + [v.get("product_name") for v in own_variants]
		if not any(contains(selected["product_name"], n) for n in names):
			return False
	if selected["sku"]:
		skus = [product.get("product_sku") or product.get("name")]
		skus += [v.get("product_sku") or v.get("name") for v in own_variants]
		if not any(contains(selected["sku"], s) for s in skus):
			return False
	if selected["price_min"] or selected["price_max"]:
		low = Decimal(selected["price_min"]) if selected["price_min"] else None
		high = Decimal(selected["price_max"]) if selected["price_max"] else None
		if not any(
			(low is None or price >= low) and (high is None or price <= high)
			for price in prices(product, variants)
		):
			return False
	if selected["holding_status"] and status(product) != selected["holding_status"]:
		return False
	if selected["holding"] and holding_state(holding) != selected["holding"]:
		return False
	return True


def sort_products(products, sort, direction, values):
	"""Sort by a whitelisted field. Ties keep the default order; missing values go last."""
	if sort not in SORT_FIELDS or direction not in SORT_DIRECTIONS:
		return list(products)
	present, missing = [], []
	for product in products:
		(missing if values(product) is None else present).append(product)
	present.sort(key=values, reverse=direction == "desc")
	return present + missing
