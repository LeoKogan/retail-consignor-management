"""Products and stock of a Consignor as of the last day of a monthly report."""

import calendar
from datetime import date
import re

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.consignment_dropoff import (
	DEFAULT_CONSIGNOR_RATE,
	get_allowed_warehouses,
	posting_enabled,
)
from retail_consignor_management.permissions import get_store_consignor_for_user, is_consignor, is_staff
from retail_consignor_management.pricing import PRICE_FIELDS, get_consignor_price

DOCTYPE = "Consignor Sales Report"
# The name of the site's existing default print format, which this app now ships as a standard one.
PRINT_FORMAT = "Format for Consignor Monthly Sales Report"


def check_report_access(report):
	user = frappe.session.user
	allowed = False
	if user == "Administrator":
		allowed = True
	elif is_staff(user):
		# Store staff may view any Consignor's monthly report.
		allowed = True
	elif is_consignor(user):
		consignor = get_store_consignor_for_user(user)
		allowed = bool(consignor) and report.get("email_id") == consignor
	if not allowed:
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def month_end(month):
	if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", str(month or "")):
		frappe.throw(_("Month must be in the format YYYY-MM."))
	year, number = (int(part) for part in str(month).split("-"))
	return date(year, number, calendar.monthrange(year, number)[1]).isoformat()


def quantity(value):
	value = round(flt(value), 6)
	return int(value) if value == int(value) else value


def _rate(value):
	value = flt(value)
	return value * 100 if 0 < value <= 1 else value


def _all(doctype, **kwargs):
	return frappe.get_all(doctype, limit_page_length=0, **kwargs)


def _add(target, key, value):
	target[key] = flt(target.get(key)) + flt(value)


def warehouse_stock(items, end):
	"""{item: {warehouse: quantity}} at the end of the given day, in batched queries."""
	items = sorted({item for item in items if item})
	result = {item: {} for item in items}
	if not items:
		return result
	# The last ledger entry holds the balance, also after a Stock Reconciliation.
	rows = frappe.db.sql(
		"""
		SELECT item_code, warehouse, qty_after_transaction
		FROM (
			SELECT item_code, warehouse, qty_after_transaction,
				ROW_NUMBER() OVER (
					PARTITION BY item_code, warehouse
					ORDER BY posting_datetime DESC, creation DESC
				) AS position
			FROM `tabStock Ledger Entry`
			WHERE item_code IN %(items)s
				AND posting_date <= %(end)s
				AND is_cancelled = 0
		) AS latest
		WHERE position = 1
		""",
		{"items": tuple(items), "end": end},
		as_dict=True,
	)
	for row in rows:
		if row.item_code in result:
			_add(result[row.item_code], row.warehouse, row.qty_after_transaction)

	# POS sales move ERPNext stock only when the till closes. Deduct sales that had
	# happened by the end of the month but had not been consolidated by then.
	lines = _all(
		"POS Invoice Item",
		filters={"item_code": ["in", items], "parenttype": "POS Invoice"},
		fields=["parent", "item_code", "warehouse", "qty", "stock_qty"],
	)
	if lines:
		headers = {
			h.name: h
			for h in _all(
				"POS Invoice",
				filters={
					"name": ["in", sorted({line.parent for line in lines})],
					"docstatus": 1,
					"posting_date": ["<=", end],
				},
				fields=["name", "consolidated_invoice", "set_warehouse"],
			)
		}
		consolidated = sorted({h.consolidated_invoice for h in headers.values() if h.consolidated_invoice})
		later = set()
		if consolidated:
			later = set(
				_all(
					"Sales Invoice",
					filters={"name": ["in", consolidated], "posting_date": [">", end]},
					pluck="name",
				)
			)
		for line in lines:
			header = headers.get(line.parent)
			if header and (not header.consolidated_invoice or header.consolidated_invoice in later):
				warehouse = line.warehouse or header.set_warehouse
				_add(result[line.item_code], warehouse, -flt(line.stock_qty or line.qty))
	return {
		item: {warehouse: quantity(qty) for warehouse, qty in held.items() if quantity(qty)}
		for item, held in result.items()
	}


def recorded_stock(consignor, products, end):
	"""Without ERPNext stock: current quantity less every consignor ledger movement after the day."""
	result = {p.name: flt(p.qty_on_hand) for p in products}
	if not products:
		return result
	from retail_consignor_management import ledger_sales

	entries = _all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "posting_date": [">", end]},
		fields=list(ledger_sales.LEDGER_FIELDS),
		order_by="posting_date asc, posting_time asc, creation asc",
	)
	entries = [e for e in entries if flt(e.qty) and e.entry_type not in ("Transfer", "Payout", "Store Credit", "Fee")]
	if not entries:
		return {name: quantity(qty) for name, qty in result.items()}

	documents = {
		"Consignor Dropoff": ("Consignor Dropoff Item", "product", "quantity", 1),
		"Consignor Return": ("Consignor Return Item", "product", "qty", -1),
		"Consignor Adjustment": ("Consignor Dropoff Products", "product_name", "quantity", -1),
	}
	lines = {}
	adjustments = {}
	for doctype, (child, product_field, qty_field, _sign) in documents.items():
		names = sorted({e.reference_name for e in entries if e.reference_doctype == doctype and e.reference_name})
		if not names:
			continue
		for line in _all(
			child,
			filters={"parent": ["in", names], "parenttype": doctype},
			fields=["parent", product_field, qty_field],
		):
			product = line.get(product_field)
			if product:
				_add(lines.setdefault((doctype, line.parent), {}), product, line.get(qty_field))
		if doctype == "Consignor Adjustment":
			adjustments = {
				a.name: a
				for a in _all(
					doctype,
					filters={"name": ["in", names]},
					fields=["name", "inventory_count", "stock_change"],
				)
			}

	sales = [e for e in entries if e.entry_type in ledger_sales.SALE_TYPES]
	sale_products = {}
	if sales:
		sale_lines, _unmatched = ledger_sales.build_ledger_lines(sales)
		by_code = {}
		for p in products:
			for code in (p.name, p.get("product_sku"), p.get("item")):
				if code:
					by_code.setdefault(code, p.name)
		for line in sale_lines:
			sale_products[line.ledger_entry] = (
				line.product if line.product in result else by_code.get(line.sku or "")
			)

	def reverse(product, change):
		if product in result:
			result[product] -= flt(change)

	for entry in entries:
		doctype = entry.reference_doctype
		if entry.entry_type in ledger_sales.SALE_TYPES:
			reverse(sale_products.get(entry.name), entry.qty)
		elif doctype == "Consignor Product":
			reverse(entry.reference_name, entry.qty)
		elif doctype in documents:
			sign = documents[doctype][3]
			if doctype == "Consignor Adjustment":
				adjustment = adjustments.get(entry.reference_name)
				if adjustment and adjustment.get("inventory_count") and adjustment.get("stock_change") == "Add":
					sign = 1
			if (entry.remarks or "").startswith("Cancelled: "):
				sign = -sign
			for product, qty in (lines.get((doctype, entry.reference_name)) or {}).items():
				reverse(product, sign * cint(qty))
	return {name: quantity(qty) for name, qty in result.items()}


def is_active(product):
	# The Active checkbox describes External POS and is off by default for products made here.
	return product.get("approval_status") == "Approved" and (
		product.get("expiry_status") or "Active"
	) in ("Active", "Expiring Soon")


def consignor_report_stock(report):
	"""Jinja helper. Reload the saved report so the caller cannot choose another Consignor."""
	name = report if isinstance(report, str) else report.get("name")
	if not isinstance(report, str) and callable(getattr(report, "is_new", None)) and report.is_new():
		return frappe._dict(rows=[], outlets=[], outlet_totals=[], total_units=0, total_retail_value=0, as_of="")
	doc = frappe.get_doc(DOCTYPE, name)
	check_report_access(doc)
	return get_report_stock(doc)


def get_report_stock(report):
	check_report_access(report)
	consignor = report.get("email_id")
	if not consignor:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	end = month_end(report.get("month_of_sales"))
	products = _all(
		"Consignor Product",
		filters={"email_id": consignor, "has_variants": 0},
		fields=[
			"name", "product_sku", "product_name", "email_id", "item", "variant_of", "consignor_rate",
			"qty_on_hand", "expiry_status", "creation", *PRICE_FIELDS,
		],
	)
	# Never show another Consignor's products.
	products = [p for p in products if p.email_id == consignor]

	posted = posting_enabled()
	warehouses = warehouse_stock([p.item for p in products if p.item], end) if posted else {}
	fallback = [p for p in products if not (posted and p.item)]
	recorded = recorded_stock(consignor, fallback, end)

	held_by_product = {}
	for p in products:
		if posted and p.item:
			held = warehouses.get(p.item) or {}
			total = quantity(sum(held.values()))
		else:
			held = {}
			total = quantity(recorded.get(p.name))
		held_by_product[p.name] = (held, total)

	selected = []
	for p in products:
		held, total = held_by_product[p.name]
		has_stock = bool(total or any(held.values()))
		created = str(p.get("creation") or "")[:10]
		if created and created > end and not has_stock:
			continue
		if is_active(p) or has_stock:
			selected.append(p)

	configured = list(get_allowed_warehouses()) if posted else []
	warehouse_names = list(dict.fromkeys(configured))
	for p in selected:
		for warehouse in held_by_product[p.name][0]:
			if warehouse and warehouse not in warehouse_names:
				warehouse_names.append(warehouse)
	labels = {}
	if warehouse_names:
		labels = {
			w.name: w.warehouse_name or w.name
			for w in _all("Warehouse", filters={"name": ["in", warehouse_names]}, fields=["name", "warehouse_name"])
		}
	outlets = sorted(
		[frappe._dict(name=w, label=labels.get(w) or w) for w in warehouse_names],
		key=lambda o: (str(o.label).casefold(), str(o.name)),
	)

	owner = frappe.db.get_value("Store Consignor", consignor, ["name", "consignor_rate"], as_dict=True)
	if owner:
		overall = 0.0 if flt(owner.consignor_rate) == 0 else _rate(owner.consignor_rate)
	else:
		overall = DEFAULT_CONSIGNOR_RATE
	parents = sorted({p.variant_of for p in selected if p.variant_of})
	parent_rates = {}
	if parents:
		parent_rates = {
			p.name: _rate(p.consignor_rate)
			for p in _all(
				"Consignor Product",
				filters={"name": ["in", parents], "email_id": consignor},
				fields=["name", "consignor_rate"],
			)
		}

	rows = []
	for p in selected:
		held, total = held_by_product[p.name]
		retail = flt(p.product_sell_price) or flt(p.sale_price)
		rate = _rate(p.consignor_rate)
		if rate <= 0:
			rate = parent_rates.get(p.variant_of) or 0
		if rate <= 0:
			rate = overall
		share = flt((get_consignor_price(p) or retail) * rate / 100, 2)
		rows.append(
			frappe._dict(
				sku=p.product_sku or p.name,
				product_name=p.product_name or p.name,
				active=is_active(p),
				retail_price=flt(retail, 2),
				rate=rate,
				consignor_share=share,
				quantities=[quantity(held.get(o.name, 0)) for o in outlets],
				total=total,
				retail_value=flt(max(total, 0) * retail, 2),
			)
		)
	rows.sort(key=lambda r: (str(r.product_name).casefold(), str(r.sku).casefold()))
	return frappe._dict(
		as_of=end,
		rows=rows,
		outlets=outlets,
		outlet_totals=[quantity(sum(flt(r.quantities[i]) for r in rows)) for i in range(len(outlets))],
		total_units=quantity(sum(flt(r.total) for r in rows)),
		total_retail_value=flt(sum(r.retail_value for r in rows), 2),
		total_consignor_share=flt(sum(max(r.total, 0) * r.consignor_share for r in rows), 2),
	)


def consignor_report_money(value):
	value = flt(value, 2)
	return f"{'-' if value < 0 else ''}$" + f"{abs(value):,.2f}"


class permitted_print:
	"""Let an already authorized reader render the report, restoring Frappe's flag afterwards."""

	def __init__(self, report):
		self.report = report

	def __enter__(self):
		check_report_access(self.report)
		self.previous = frappe.flags.get("ignore_print_permissions")
		frappe.flags.ignore_print_permissions = True
		return self.report

	def __exit__(self, *args):
		frappe.flags.ignore_print_permissions = self.previous
		return False


def report_pdf(report):
	"""PDF through Frappe's printer and the site's configured PDF generator."""
	with permitted_print(report):
		return frappe.get_print(DOCTYPE, report.name, PRINT_FORMAT, doc=report, as_pdf=True)


def consignor_report_print(report):
	"""Check access before rendering the sales part of the print format."""
	if not isinstance(report, str) and callable(getattr(report, "is_new", None)) and report.is_new():
		return frappe._dict(summary_of_consignor_sales=[], fees=[])
	name = report if isinstance(report, str) else report.get("name")
	doc = frappe.get_doc(DOCTYPE, name)
	check_report_access(doc)
	return doc
