# Copyright (c) 2026, Nardo and contributors
"""Read drop-off and return lines from a CSV or Excel file with SKU and Qty columns."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import cint

from retail_consignor_management.outlets import get_holdings
from retail_consignor_management.sku import add_code, get_consignor_code

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
QTY_HEADERS = ("qty", "quantity")


def read_rows(filename, stream, max_bytes=MAX_BYTES, max_rows=MAX_ROWS):
	"""Return (rows, error). Each row is a list of cell values."""
	content = stream.read(max_bytes + 1)
	if len(content) > max_bytes:
		return [], _("The file is larger than {0} MB.").format(max_bytes // (1024 * 1024))
	extension = (filename or "").rsplit(".", 1)[-1].lower()
	if extension == "xlsx":
		from frappe.utils.xlsxutils import read_xlsx_file_from_attached_file

		try:
			rows = read_xlsx_file_from_attached_file(fcontent=content, read_only=True)
		except Exception:
			return [], _("The Excel file could not be read. Save it again, or save it as CSV.")
	elif extension == "csv":
		try:
			text = content.decode("utf-8-sig")
		except UnicodeDecodeError:
			text = content.decode("cp1252", errors="replace")
		header = text.split("\n", 1)[0]
		delimiter = max(",;\t", key=header.count)
		try:
			rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
		except csv.Error:
			return [], _("The CSV file could not be read. Export or save it again.")
	else:
		return [], _("Use a CSV or Excel (.xlsx) file.")
	if len(rows or []) > max_rows + 1:
		return [], _("The file has more than {0} rows.").format(max_rows)
	return rows or [], None


def _text(value):
	# Excel stores a numeric SKU such as 1001 as a number.
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	return "" if value is None else str(value).strip()


def _whole_number(value):
	"""A positive whole number, or None."""
	try:
		number = float(_text(value))
	except ValueError:
		return None
	return int(number) if 0 < number < 1_000_000 and number.is_integer() else None


def match_rows(rows, consignor, order_type, outlet=None):
	"""Return (items, errors). Repeated SKUs are added together. A return is checked against the outlet's stock."""
	header = [_text(cell).lower() for cell in (rows[0] if rows else [])]
	qty_header = next((h for h in header if h in QTY_HEADERS), None)
	if "sku" not in header or not qty_header:
		return [], [_("The first row must have the column names SKU and Qty.")]
	sku_column, qty_column = header.index("sku"), header.index(qty_header)

	products = {
		_text(p.product_sku).lower(): p
		for p in frappe.get_all(
			"Consignor Product",
			filters={"email_id": consignor},
			fields=["name", "product_sku", "product_name", "approval_status", "qty_on_hand", "has_variants"],
			limit_page_length=0,
		)
	}
	code = get_consignor_code(consignor)

	def find(sku):
		"""The SKU as written, else with the consignor's code added, else without it."""
		found = products.get(sku.lower()) or products.get(add_code(sku, code).lower())
		if not found and code and sku.lower().startswith(code.lower() + "-"):
			found = products.get(sku[len(code) + 1 :].lower())
		return found

	quantities, errors = {}, []
	for number, row in enumerate(rows[1:], start=2):
		cells = [_text(cell) for cell in row]
		if not any(cells):
			continue
		sku = cells[sku_column] if sku_column < len(cells) else ""
		raw_qty = cells[qty_column] if qty_column < len(cells) else ""
		if not sku:
			errors.append(_("Row {0}: the SKU is missing.").format(number))
			continue
		product = find(sku)
		if not product:
			errors.append(_("Row {0}: SKU {1} is not one of this consignor's products.").format(number, sku))
			continue
		if product.has_variants:
			errors.append(_("Row {0}: {1} has variants. Use the SKU of the variant.").format(number, sku))
			continue
		if order_type == "Dropoff" and product.approval_status != "Approved":
			errors.append(_("Row {0}: SKU {1} is not approved yet.").format(number, sku))
			continue
		qty = _whole_number(raw_qty)
		if qty is None:
			errors.append(
				_("Row {0}: quantity '{1}' for SKU {2} must be a whole number above zero.").format(number, raw_qty, sku)
			)
			continue
		quantities[product.name] = quantities.get(product.name, 0) + qty

	if order_type == "Return":
		holdings = get_holdings(quantities) if outlet else {}
		for product in products.values():
			wanted, held = quantities.get(product.name, 0), cint(product.qty_on_hand)
			if outlet:
				held = holdings.get(product.name, {}).get(outlet, 0)
			if wanted > held:
				errors.append(
					_("SKU {0}: {1} to return, but only {2} on hand.").format(product.product_sku, wanted, held)
				)
	if not quantities and not errors:
		errors.append(_("The file has no products."))
	return [{"product": name, "qty": qty} for name, qty in quantities.items()], errors
