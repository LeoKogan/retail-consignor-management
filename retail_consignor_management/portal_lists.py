"""Shared server-side filtering, sorting, pagination and CSV export for portal lists."""

import csv
import importlib
import io
import re
from datetime import date
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import nowdate

PAGE_SIZES = (20, 50, 100)
DIRECTIONS = ("asc", "desc")


def arg(args, name):
	value = args.get(name)
	if isinstance(value, int) and not isinstance(value, bool):
		return str(value)
	return value.strip() if isinstance(value, str) else ""


def text(value):
	return str(value if value is not None else "").casefold()


def number(value):
	try:
		return float(value or 0)
	except (TypeError, ValueError):
		return 0.0


def make_url(base, params, keep_empty=(), **changes):
	values = dict(params)
	values.update(changes)
	query = urlencode([
		(key, value) for key, value in values.items()
		if (value is not None and value != "") or (key in keep_empty and value is not None)
	])
	return base + ("?" + query if query else "")


def export_url(kind, params, keep_empty=()):
	return make_url("/api/method/retail_consignor_management.portal_lists.export_" + kind, params, keep_empty)


def search(name, label, get, placeholder="Contains…"):
	return dict(name=name, label=label, type="search", get=get, placeholder=placeholder)


def choice(name, label, options, get):
	normalized = []
	for option in options:
		value, caption = option if isinstance(option, (tuple, list)) else (option, option)
		if value not in (None, "") and value not in [o["value"] for o in normalized]:
			normalized.append({"value": str(value), "label": str(caption)})
	return dict(name=name, label=label, type="select", get=get, options=normalized)


def dates(get, prefix=""):
	return [
		dict(name="date_from", label=prefix + " from" if prefix else "Date from",
		     type="date", get=get, op="from"),
		dict(name="date_to", label=prefix + " to" if prefix else "Date to",
		     type="date", get=get, op="to"),
	]


def column(key, label, get, numeric=False, csv_value=None):
	return dict(key=key, label=label, get=get, numeric=numeric, csv=csv_value or get)


def options(doctype, fieldname):
	field = frappe.get_meta(doctype).get_field(fieldname)
	return [v for v in ((field.options if field else "") or "").split("\n") if v]


def sort_rows(rows, columns, sort, direction):
	"""Sort only by known columns. Stable ties retain the default order."""
	getter = columns.get(sort)
	if getter is None or direction not in DIRECTIONS:
		return list(rows)
	present, missing = [], []
	for row in rows:
		(missing if getter(row) is None else present).append(row)
	present.sort(key=getter, reverse=direction == "desc")
	return present + missing


def page_number(value, page_count):
	value = str(value) if isinstance(value, (str, int)) else ""
	if not re.fullmatch(r"[0-9]{1,9}", value):
		return 1 if not re.fullmatch(r"[0-9]+", value) else page_count
	return min(max(1, int(value)), page_count)


def paginate(rows, page, size):
	total = len(rows)
	count = max(1, -(-total // size))
	current = page_number(page, count)
	start = (current - 1) * size
	return list(rows[start:start + size]), dict(
		total=total, page=current, pages=count, size=size,
		first=start + 1 if total else 0, last=min(start + size, total),
	)


def is_export(context):
	return bool(getattr(context, "_portal_export", False))


def apply(context, rows, *, path, kind, consignor, filters, columns, default_sort=None,
          preserved=None, base_filters=None, keep_empty=(), custom_filters=False, extra_fields=None,
          initial_errors=None, page_sizes=None):
	"""Filter and sort rows that the caller has already restricted to the permitted consignor."""
	args = frappe.form_dict
	errors, selected, fields = list(initial_errors or []), {}, []
	for spec in filters:
		name = spec["name"]
		value = arg(args, name)
		selected[name] = value
		if value and spec["type"] == "date":
			try:
				if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
					raise ValueError
				date.fromisoformat(value)
			except ValueError:
				errors.append(spec["label"] + " must be a valid date.")
		if value and spec["type"] == "select" and value not in [o["value"] for o in spec["options"]]:
			errors.append("Unknown value for " + spec["label"] + ".")

	if not errors and selected.get("date_from") and selected.get("date_to"):
		if selected["date_from"] > selected["date_to"]:
			errors.append("Start date cannot be after end date.")

	column_map = {c["key"]: c for c in columns}
	sort, direction = arg(args, "sort"), arg(args, "direction")
	if sort in column_map:
		if direction not in DIRECTIONS:
			direction = default_sort[1] if default_sort and default_sort[0] == sort else "asc"
	else:
		sort, direction = "", ""

	sizes = tuple(page_sizes or PAGE_SIZES)
	size_arg = arg(args, "per_page")
	size = int(size_arg) if size_arg in [str(s) for s in sizes] else sizes[0]

	filtered = []
	if not errors:
		for row in rows:
			match = True
			for spec in filters:
				value = selected[spec["name"]]
				if not value:
					continue
				actual = spec["get"](row)
				if spec["type"] == "search":
					values = actual if isinstance(actual, (list, tuple)) else [actual]
					match = any(value.casefold() in text(v) for v in values if v is not None)
				elif spec["type"] == "select":
					values = actual if isinstance(actual, (list, tuple)) else [actual]
					match = value in [str(v if v is not None else "") for v in values]
				elif spec["type"] == "date":
					day = str(actual or "")[:10]
					match = bool(day) and (day >= value if spec["op"] == "from" else day <= value)
				if not match:
					break
			if match:
				filtered.append(row)

	getters = {}
	for key, col in column_map.items():
		def getter(row, col=col):
			value = col["get"](row)
			if value is None or value == "":
				return None
			if col["numeric"]:
				return number(value)
			if isinstance(value, tuple):
				return tuple(text(v) for v in value)
			return text(value)
		getters[key] = getter
	filtered = sort_rows(filtered, getters, sort, direction)

	for spec in filters:
		fields.append({
			"name": spec["name"], "label": spec["label"], "type": spec["type"],
			"value": selected[spec["name"]], "placeholder": spec.get("placeholder", ""),
			"options": spec.get("options", []),
		})

	fields = list(extra_fields or []) + fields
	fixed = dict(preserved or {})
	if context.get("is_staff") and consignor and not custom_filters:
		fixed["consignor"] = context.get("link_code")
	params = {**fixed, **(base_filters or {})}
	params.update({k: v for k, v in selected.items() if v})
	export_params = dict(params)
	if sort:
		export_params.update(sort=sort, direction=direction)
	params = dict(export_params)
	if size != sizes[0]:
		params["per_page"] = size

	page_rows, info = paginate(filtered, args.get("page"), size)
	effective_sort = sort or (default_sort[0] if default_sort else "")
	effective_direction = direction if sort else (default_sort[1] if default_sort else "")
	headers = []
	for col in columns:
		active = effective_sort == col["key"]
		next_direction = ("asc" if effective_direction == "desc" else "desc") if active else "asc"
		headers.append({
			"key": col["key"], "label": col["label"], "numeric": col["numeric"],
			"active": effective_direction if active else "",
			"url": make_url(path, params, keep_empty, sort=col["key"], direction=next_direction, page=None),
		})

	clear = dict(fixed)
	if "consignor" in (base_filters or {}):
		clear["consignor"] = base_filters["consignor"]
	info.update(
		path=path, kind=kind, fields=fields, errors=errors, headers=headers,
		active=any(selected.values()) or bool(errors),
		sort=sort, direction=direction, sizes=sizes,
		hidden=[
			{"name": k, "value": v or ""}
			for k, v in {**fixed, "sort": sort, "direction": direction}.items()
			if v or k in keep_empty
		],
		clear_url=make_url(path, clear, keep_empty),
		clear_fields=[{"name": k, "value": v or ""} for k, v in clear.items() if v or k in keep_empty],
		export_url=export_url(kind, export_params, keep_empty),
		previous_url=make_url(path, params, keep_empty, page=info["page"] - 1) if info["page"] > 1 else None,
		next_url=make_url(path, params, keep_empty, page=info["page"] + 1) if info["page"] < info["pages"] else None,
	)
	context.portal_list = info
	if is_export(context):
		context._portal_csv = [[c["label"] for c in columns]] + [
			[c["csv"](row) for c in columns] for row in filtered
		]
		context._portal_errors = errors
	return page_rows, filtered


def cell(value):
	if value is None:
		return ""
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return value
	value = str(value)
	# Prevent spreadsheets from interpreting text as formulas, including after whitespace.
	if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
		return "'" + value
	return value


def to_csv(rows):
	stream = io.StringIO(newline="")
	writer = csv.writer(stream)
	for row in rows:
		writer.writerow([cell(value) for value in row])
	return stream.getvalue().encode("utf-8-sig")


def send_csv(kind, rows, errors=None):
	if errors:
		frappe.throw(" ".join(errors))
	response = frappe.local.response
	response.filename = f"consignor-{kind.replace('_', '-')}-{nowdate()}.csv"
	response.filecontent = to_csv(rows)
	response.content_type = "text/csv"
	response.display_content_as = "attachment"
	response.type = "download"


def download(page, kind, **context_values):
	from retail_consignor_management.portal import require_consignor_user

	consignor = require_consignor_user()
	module = importlib.import_module("retail_consignor_management.www." + page)
	context = frappe._dict(_portal_export=True, **context_values)
	module.get_context(context)
	if context.get("_portal_csv") is None:
		if not consignor and kind != "sales":
			frappe.throw(_("Select a consignor first."))
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	send_csv(kind, context._portal_csv, context.get("_portal_errors"))


@frappe.whitelist(methods=["GET"])
def export_ledger(**kwargs):
	download("consignor_ledger", "ledger")


@frappe.whitelist(methods=["GET"])
def export_products(**kwargs):
	download("consignor_products", "products")


@frappe.whitelist(methods=["GET"])
def export_payouts(**kwargs):
	download("consignor_payout", "payouts")


@frappe.whitelist(methods=["GET"])
def export_fees(**kwargs):
	download("consignor_fees", "fees")


@frappe.whitelist(methods=["GET"])
def export_monthly_reports(**kwargs):
	download("consignor_monthly_report", "monthly_reports")


@frappe.whitelist(methods=["GET"])
def export_sales(**kwargs):
	download("consignor_sales", "sales")


@frappe.whitelist(methods=["GET"])
def export_returns(**kwargs):
	download("consignor_return", "returns")


@frappe.whitelist(methods=["GET"])
def export_dropoffs(**kwargs):
	download("consignor_dropoff", "dropoffs")


@frappe.whitelist(methods=["GET"])
def export_transfers(**kwargs):
	# The API request path is not /consignor-transfer, so mark the shared page explicitly.
	download("consignor_adjustments", "transfers", _transfer_export=True)


@frappe.whitelist(methods=["GET"])
def export_applicants(**kwargs):
	frappe.has_permission("Consignor Applicant", "export", throw=True)
	download("consignor_applicants", "applicants")


@frappe.whitelist(methods=["GET"])
def export_adjustments(**kwargs):
	download("consignor_adjustments", "adjustments")
