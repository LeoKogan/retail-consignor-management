"""Group Consignor Ledger Entry rows into the transfer, adjustment or count they belong to.

The ledger keeps one row per product, and two per product for a transfer: out of one store and into
the other. The portal shows each transfer, adjustment or count once, with its products inside.
"""

import re
from datetime import datetime, timedelta

import frappe
from frappe.utils import flt

from retail_consignor_management import portal_stock_lists as stock_lists
from retail_consignor_management.stock import get_activity_label

CANCELLED = "Cancelled: "
IMPORTED = re.compile(r" · external-pos-transfer:([^\s|]+)(?: \| (.*?) \| archived)?")
PAID = " · paid by the store"
FOUND = " · found again, payment taken back"
COUNTED = re.compile(r"counted (-?\d+), expected (-?\d+)( · missing, paid by the store)?(?: · (.*))?$", re.S)
# The rows of one adjustment are written one after the other in the same request.
SAME_REQUEST = timedelta(seconds=10)


def whole(value):
	value = flt(value)
	return int(value) if value == int(value) else value


def sort_key(entry):
	return (str(entry.get("posting_date") or ""), str(entry.get("creation") or ""), str(entry.get("name") or ""))


def get_entries(consignor, transfers):
	if not frappe.db.exists("DocType", "Consignor Ledger Entry"):
		return []
	return frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"consignor": consignor,
			"reference_doctype": "Consignor Product",
			"entry_type": "Transfer" if transfers else ["!=", "Transfer"],
		},
		fields=["name", "posting_date", "entry_type", "qty", "amount", "reference_name", "remarks",
		        "creation", "owner", "outlet", "docstatus"],
		order_by="posting_date desc, creation desc, name desc",
		limit_page_length=0,
	)


def newest_first(rows):
	return sorted(rows, key=lambda row: row.sort_key, reverse=True)


def containing(rows, entry):
	"""The one transfer, adjustment or count that a ledger entry belongs to."""
	return [row for row in rows if entry in row.entries]


def product_line(entry, products):
	product = products.get(entry.reference_name) or {}
	return dict(
		product=entry.reference_name,
		product_sku=product.get("product_sku"),
		product_name=product.get("product_name") or entry.reference_name,
	)


# Transfers


def split_transfer(entry):
	"""(transfer, title, the remark without the transfer's number, reversed) of one ledger row."""
	remarks = str(entry.remarks or "")
	reverses = remarks.startswith(CANCELLED)
	if reverses:
		remarks = remarks[len(CANCELLED):]
	imported = IMPORTED.search(remarks)
	if imported:
		return imported[1], (imported[2] or "").strip() or "Transfer", remarks[:imported.start()], reverses
	route, separator, document = remarks.rpartition(" · ")
	if separator:
		return document, document, route, reverses
	return entry.name, entry.name, remarks, reverses


def named_route(route):
	"""Store names written in the remark, for rows whose store has no warehouse here."""
	origin, separator, destination = route.rpartition(": ")[2].partition(" to ")
	return (origin, destination) if separator else ("", "")


def get_transfers(consignor):
	entries = get_entries(consignor, transfers=True)
	products = stock_lists.products(consignor, [entry.reference_name for entry in entries])
	label = stock_lists.outlet_labels()
	groups = {}
	for entry in entries:
		key, title, route, reverses = split_transfer(entry)
		group = groups.setdefault(key, frappe._dict(title=title, moved=[], reversed=[]))
		group["reversed" if reverses else "moved"].append((entry, route))
	return newest_first(make_transfer(group, products, label) for group in groups.values())


def make_transfer(group, products, label):
	# A cancelled transfer also has the rows that undo it. Show what was moved once.
	sign = 1 if group.moved else -1
	rows = group.moved or group.reversed
	lines, outlets = {}, []
	for entry, route in rows:
		key = (entry.reference_name, route)
		if key not in lines:
			origin, destination = named_route(route)
			lines[key] = dict(product_line(entry, products), origin=origin, destination=destination,
			                  taken=0, received=0, remarks=entry.remarks or "")
		line, qty = lines[key], flt(entry.qty) * sign
		line["taken" if qty < 0 else "received"] += abs(qty)
		if entry.outlet:
			line["origin" if qty < 0 else "destination"] = label(entry.outlet)
			if entry.outlet not in outlets:
				outlets.append(entry.outlet)
	items = sorted(lines.values(), key=lambda line: (line["product_name"].casefold(), line["product"]))
	for line in items:
		line["qty"] = whole(line.pop("received") or line["taken"])
		line.pop("taken")
	routes = {(line["origin"], line["destination"]) for line in items}
	first = max((entry for entry, route in rows), key=sort_key)
	cancelled = bool(group.reversed) or any(entry.docstatus == 2 for entry, route in rows)
	return frappe._dict(
		name=group.title,
		entries=[entry.name for entry, route in group.moved + group.reversed],
		sort_key=sort_key(first),
		posting_date=first.posting_date,
		status="Cancelled" if cancelled else "Completed",
		outlets=outlets,
		origin=", ".join(sorted({origin for origin, destination in routes if origin})),
		destination=", ".join(sorted({destination for origin, destination in routes if destination})),
		several_routes=len(routes) > 1,
		archived=any("archived; current stock unchanged" in (entry.remarks or "") for entry, route in rows),
		line_items=items,
	)


# Adjustments and counts


def split_adjustment(entry, product):
	"""(the person's note, what happened to this product) of one ledger row."""
	remarks = str(entry.remarks or "")
	if entry.entry_type == "Inventory Count":
		count = COUNTED.search(remarks)
		if count:
			detail = "Missing, paid by the store" if count[3] else ""
			return count[4] or "", dict(counted=int(count[1]), expected=int(count[2]), detail=detail)
		return remarks, {}
	detail = ""
	for ending, text in ((PAID, "Paid by the store"), (FOUND, "Found again, payment taken back")):
		if remarks.endswith(ending):
			remarks, detail = remarks[:-len(ending)], text
	for name in (product.get("product_name"), entry.reference_name):
		if name and remarks.endswith(f" · {name}"):
			return remarks[:-len(f" · {name}")], dict(detail=detail)
	# The product has been renamed since.
	note, separator, name = remarks.rpartition(" · ")
	return note if separator else remarks, dict(detail=detail)


def created(entry):
	try:
		return datetime.fromisoformat(str(entry.creation))
	except ValueError:
		return datetime.min


def get_adjustments(consignor):
	entries = get_entries(consignor, transfers=False)
	products = stock_lists.products(consignor, [entry.reference_name for entry in entries])
	label = stock_lists.outlet_labels()
	rows, latest = [], {}
	for entry in sorted(entries, key=lambda e: (created(e), str(e.name))):
		note, values = split_adjustment(entry, products.get(entry.reference_name) or {})
		# Rows carry no number for the adjustment they came from, so match all they have in common.
		key = (str(entry.posting_date), entry.entry_type, values.get("detail") if entry.entry_type != "Inventory Count" else "",
		       entry.outlet, entry.owner, note)
		row = latest.get(key)
		if not row or created(entry) - row.last > SAME_REQUEST:
			row = latest[key] = frappe._dict(
				name=entry.name, entries=[], line_items=[], amount=0, different=0,
				posting_date=entry.posting_date, activity=get_activity_label(entry),
				is_count=entry.entry_type == "Inventory Count",
				outlets=[entry.outlet] if entry.outlet else [], outlet_name=label(entry.outlet), note=note,
			)
			row.status = row.activity
			rows.append(row)
		row.last, row.sort_key = created(entry), sort_key(entry)
		row.entries.append(entry.name)
		row.amount = flt(row.amount + flt(entry.amount), 2)
		row.different += bool(flt(entry.qty))
		row.line_items.append(dict(product_line(entry, products), qty=whole(entry.qty), amount=flt(entry.amount),
		                           remarks=entry.remarks or "", **values))
	return newest_first(rows)
