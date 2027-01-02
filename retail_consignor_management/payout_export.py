# Copyright (c) 2026, Nardo and contributors
"""Bank payment files for consignor payouts, built from Payout Export Format records.

A format lists its columns like a report: each column takes one value (a payout field, a field of the
store's Bank Account, a fixed value or a Jinja expression) and, for fixed-width files, a width, alignment
and pad character. The store's own bank details live on ERPNext's Bank Account, never in the code.

For one release, a format without a Bank Account still reads the old site_config value
consignor_payout_header, so a site that has not filled in its Bank Account keeps exporting.
"""

import csv
import datetime
import io
import json
import zipfile

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management.store_credit import get_money_part

FORMAT = "Payout Export Format"
ETRANSFER_FORMAT = "e-Transfer workbook"
EFT_FORMAT = "EFT direct deposit"
LEGACY_KINDS = {"etransfer": ETRANSFER_FORMAT, "eft": EFT_FORMAT}

BANK_FIELDS = (
	"name", "account", "company", "is_company_account", "bank_account_no", "branch_code",
	"custom_originator_id", "custom_originator_short_name", "custom_originator_long_name",
	"custom_institution_number", "custom_etransfer_agreement_id", "custom_file_creation_number",
	"custom_eft_file_date", "custom_eft_due_date", "custom_eft_data_centre", "custom_eft_service_id",
)

PAYOUT_FIELDS = [
	"name", "consignor", "consignor_name", "payout_date", "payment_method", "payout_amount",
	"payout_as_store_credit", "store_credit_amount", "etransfer_email", "bank_institution", "bank_transit",
	"bank_account", "cheque_number", "batch_payout", "source_report", "docstatus", "already_exported",
	"exported_on", "exported_format",
]

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
SHORT_MONTHS = [m[:3] for m in MONTHS]


# ---------------------------------------------------------------- permissions

def require_system_manager():
	"""Bank files hold account numbers: only System Managers, checked on the server."""
	frappe.only_for("System Manager")


# ---------------------------------------------------------------- bank details

def _legacy_header():
	"""Old site_config value consignor_payout_header (fallback for one release)."""
	try:
		header = (frappe.conf or {}).get("consignor_payout_header")
	except Exception:
		return None
	if isinstance(header, str):
		try:
			header = json.loads(header)
		except ValueError:
			header = None
	return header if isinstance(header, dict) else None


def bank_from_legacy_header(header):
	"""Map the old site_config header (record_a, record_y, julian, agreement) to Bank Account fields."""
	header = header or {}
	a = str(header.get("record_a") or "")
	y = str(header.get("record_y") or "")

	def piece(text, start, end):
		return text[start:end] if len(text) >= end else text[start:]

	return frappe._dict(
		name=None,
		custom_originator_id=piece(a, 10, 20),
		custom_file_creation_number=piece(a, 20, 24),
		custom_eft_file_date=piece(a, 24, 30),
		custom_eft_data_centre=piece(a, 30, 35),
		custom_eft_service_id=piece(a, 35, 36),
		custom_originator_short_name=piece(y, 1, 16),
		custom_originator_long_name=piece(y, 16, 46),
		custom_institution_number=piece(y, 46, 49),
		branch_code=piece(y, 49, 54),
		bank_account_no=piece(y, 54, 66),
		custom_eft_due_date=str(header.get("julian") or ""),
		custom_etransfer_agreement_id=str(header.get("agreement") or ""),
		legacy=True,
	)


def default_bank_account():
	try:
		return frappe.db.get_single_value("Consignor Settings", "default_payout_bank_account")
	except Exception:
		return None


def get_bank(fmt):
	"""The store bank details for a format: its Bank Account, else the default, else the old site_config header."""
	name = fmt.get("bank_account") or default_bank_account()
	if name:
		row = frappe.db.get_value("Bank Account", name, list(BANK_FIELDS), as_dict=True)
		if row:
			return frappe._dict(row)
	legacy = _legacy_header()
	if legacy:
		return bank_from_legacy_header(legacy)
	return frappe._dict(name=None)


# ---------------------------------------------------------------- formatting

def _date(value):
	if not value:
		return None
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	return datetime.date.fromisoformat(str(value)[:10])


def format_date(value, pattern):
	"""Dates with readable tokens: YYYY YY MMMM MMM MM DD, or 0YYDDD for the Julian date banks use."""
	d = _date(value)
	if not d:
		return ""
	pattern = pattern or "YYYY-MM-DD"
	if pattern == "0YYDDD":
		return "0{0:02d}{1:03d}".format(d.year % 100, d.timetuple().tm_yday)
	out = pattern
	for token, text in (
		("YYYY", "{0:04d}".format(d.year)), ("MMMM", MONTHS[d.month - 1]), ("MMM", SHORT_MONTHS[d.month - 1]),
		("YY", "{0:02d}".format(d.year % 100)), ("MM", "{0:02d}".format(d.month)), ("DD", "{0:02d}".format(d.day)),
	):
		out = out.replace(token, text)
	return out


def _pad(text, width, alignment, pad_character, cut=0):
	text = "" if text is None else str(text)
	if cut and len(text) > cut:
		text = text[:cut]
	width = cint(width)
	if width and len(text) > width:
		text = text[:width]
	if width and len(text) < width:
		fill = "0" if pad_character == "Zero" else " "
		text = text.rjust(width, fill) if alignment == "Right" else text.ljust(width, fill)
	return text


def _amount_text(amount, kind):
	if kind == "Cents (1230)":
		return str(int(round(flt(amount) * 100)))
	return "{0:.2f}".format(flt(amount))


def fit(value, width, alignment="Left", pad_character="Space"):
	"""Pad or cut a value to exactly width characters (for header and trailer templates)."""
	text = "" if value is None else str(value)
	width = cint(width)
	fill = "0" if pad_character == "Zero" else " "
	if len(text) > width:
		return text[:width]
	return text.rjust(width, fill) if alignment == "Right" else text.ljust(width, fill)


def render_jinja(template, context):
	if not template:
		return ""
	context = dict(context)
	context.setdefault("fit", fit)
	return frappe.render_template(template, context)


# ---------------------------------------------------------------- rows

def _names(names):
	if isinstance(names, str):
		names = json.loads(names) if names.strip().startswith("[") else [n.strip() for n in names.split(",") if n.strip()]
	if not names:
		frappe.throw(_("Tick at least one payout."))
	return list(names)


def load_payouts(names, submitted_only=True):
	names = _names(names)
	rows = frappe.get_all("Consignor Payout", filters={"name": ["in", names]}, fields=PAYOUT_FIELDS)
	if len(rows) != len(set(names)):
		frappe.throw(_("One or more selected payouts could not be found."))
	if submitted_only:
		drafts = [r.name for r in rows if cint(r.docstatus) != 1]
		if drafts:
			frappe.throw(_("Only submitted payouts can be exported. Not submitted or cancelled: {0}").format(", ".join(drafts)))
	for r in rows:
		r.money = get_money_part(r)  # store credit never goes to the bank
	rows.sort(key=lambda r: (r.consignor_name or "", r.name))
	return rows


def enabled_formats():
	return frappe.get_all(FORMAT, filters={"enabled": 1}, fields=["name", "file_type"], order_by="name asc")


def format_methods(fmt):
	return [m.payment_method for m in (fmt.get("payment_methods") or []) if m.payment_method]


def default_format_for(method, formats=None):
	for f in formats if formats is not None else enabled_formats():
		if method in format_methods(frappe.get_doc(FORMAT, f.name)):
			return f.name
	return None


def _consignor_prefix(consignor, cache):
	if consignor not in cache:
		cache[consignor] = frappe.db.get_value("Store Consignor", consignor, "prefix") if consignor else ""
	return cache[consignor] or ""


def column_value(col, row, index, bank, fmt, context_extra=None):
	"""The raw value of one column for one payout, before padding. Returns (value, is_number)."""
	source = col.get("source") or ""
	now = frappe.utils.now_datetime()
	amount_kind = col.get("value_format") or fmt.get("amount_format") or "Decimal (12.30)"
	date_pattern = col.get("date_format") or fmt.get("date_format") or "YYYY-MM-DD"
	prefix = "X" + now.strftime("%y-%m")

	if source == "Fixed value":
		return col.get("fixed_value") or "", False
	if source == "Jinja expression":
		ctx = {
			"payout": row, "doc": row, "bank": bank, "row_number": index,
			"consignor_name": row.consignor_name or "", "amount": row.money,
			"payment_reference": "{0}{1:03d}".format(prefix, index),
			"payout_month": format_date(row.payout_date, "MMMM YYYY"),
			"today": format_date(now.date(), date_pattern),
		}
		ctx.update(context_extra or {})
		return render_jinja(col.get("jinja_expression") or "", ctx).strip("\n"), False

	simple = {
		"Consignor name": row.consignor_name,
		"Consignor": row.consignor,
		"Payment method": row.payment_method,
		"e-Transfer email": row.etransfer_email,
		"Consignor bank institution": row.bank_institution,
		"Consignor bank transit": row.bank_transit,
		"Consignor bank account": row.bank_account,
		"Cheque number": row.cheque_number,
		"Payout reference (payout name)": row.name,
		"Batch reference (batch name)": row.batch_payout,
		"Source report": row.source_report,
		"Store bank: Originator ID / Client Number": bank.get("custom_originator_id"),
		"Store bank: Originator Short Name": bank.get("custom_originator_short_name"),
		"Store bank: Originator Long Name": bank.get("custom_originator_long_name"),
		"Store bank: Institution Number": bank.get("custom_institution_number"),
		"Store bank: Transit Number": bank.get("branch_code"),
		"Store bank: Account Number": bank.get("bank_account_no"),
		"Store bank: e-Transfer File Agreement ID": bank.get("custom_etransfer_agreement_id"),
		"Store bank: File Creation Number": bank.get("custom_file_creation_number"),
		"Store bank: EFT Due Date (Julian 0YYDDD)": bank.get("custom_eft_due_date"),
	}
	if source in simple:
		return simple[source] if simple[source] is not None else "", False
	if source == "Consignor code (prefix)":
		return _consignor_prefix(row.consignor, (context_extra or {}).setdefault("_prefixes", {})), False
	if source == "Row number (1, 2, 3...)":
		return str(index), False
	if source == "Payment reference (X + year-month + row number)":
		return "{0}{1:03d}".format(prefix, index), False
	if source == "Payout month (MMMM YYYY)":
		return format_date(row.payout_date, col.get("date_format") or "MMMM YYYY"), False
	if source == "Today":
		return format_date(now.date(), date_pattern), False
	if source == "Payout date":
		return format_date(row.payout_date, date_pattern), False
	if source in ("Payout amount (money part)", "Payout amount (full payout)"):
		amount = row.money if source == "Payout amount (money part)" else flt(row.payout_amount)
		if amount_kind == "Cents (1230)":
			return str(int(round(flt(amount) * 100))), False
		return round(flt(amount), 2), True
	if not source:
		return "", False
	frappe.throw(_("Unknown column source {0} in format {1}.").format(source, fmt.get("name")))


def build_table(fmt, rows, bank):
	"""Header cells and data rows (values before fixed-width padding), plus padded text cells."""
	columns = list(fmt.get("columns") or [])
	if not columns:
		frappe.throw(_("Format {0} has no columns.").format(fmt.get("name")))
	fixed = fmt.get("file_type") == "Fixed-width text"
	excel = fmt.get("file_type") == "Excel (.xlsx)"
	table, padded = [], []
	missing = []
	for index, row in enumerate(rows, start=1):
		values, texts = [], []
		for col in columns:
			value, is_number = column_value(col, row, index, bank, fmt)
			if cint(col.get("required")) and (value is None or str(value).strip() == ""):
				missing.append("{0} ({1})".format(row.consignor_name or row.name, col.get("heading") or col.get("source")))
			if is_number and not fixed and (excel or col.get("value_format") in (None, "", "Decimal (12.30)")):
				values.append(value)
				texts.append("{0:.2f}".format(value))
				continue
			text = "{0:.2f}".format(value) if is_number else str(value)
			if fixed or cint(col.get("width")):
				text = _pad(text, col.get("width"), col.get("alignment"), col.get("pad_character"), cint(col.get("max_length")))
			elif cint(col.get("max_length")):
				text = text[: cint(col.get("max_length"))]
			values.append(text)
			texts.append(text)
		table.append(values)
		padded.append(texts)
	if missing:
		frappe.throw(_("Missing values for: {0}").format(", ".join(missing)))
	return [c.get("heading") or "" for c in columns], table, padded


# ---------------------------------------------------------------- writers

def _eol(fmt):
	return "\r\n" if fmt.get("line_ending") == "CRLF" else "\n"


def write_csv(fmt, header, table):
	buf = io.StringIO()
	delimiter = {"Semicolon": ";", "Tab": "\t", "Pipe": "|"}.get(fmt.get("delimiter"), ",")
	writer = csv.writer(buf, delimiter=delimiter, lineterminator=_eol(fmt))
	if cint(fmt.get("include_header_row")):
		writer.writerow(header)
	for row in table:
		writer.writerow(["{0:.2f}".format(v) if isinstance(v, float) else v for v in row])
	return buf.getvalue().encode("utf-8")


def _column_letter(index):
	letters = ""
	index += 1
	while index:
		index, rest = divmod(index - 1, 26)
		letters = chr(65 + rest) + letters
	return letters


def write_xlsx(fmt, header, table):
	"""A plain .xlsx with inline strings and 2-decimal numbers, the same layout the old workbook writer used."""
	data = ([header] if cint(fmt.get("include_header_row")) else []) + table

	def cell(col, row, value):
		ref = "{0}{1}".format(col, row)
		if isinstance(value, float):
			return '<c r="{0}"><v>{1:.2f}</v></c>'.format(ref, value)
		text = ("" if value is None else str(value)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
		return '<c r="{0}" t="inlineStr"><is><t>{1}</t></is></c>'.format(ref, text)

	body = []
	for ri, row in enumerate(data, start=1):
		cells = "".join(cell(_column_letter(ci), ri, value) for ci, value in enumerate(row))
		body.append('<row r="{0}">{1}</row>'.format(ri, cells))
	sheet = (
		'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
		'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
		'<sheetData>{0}</sheetData></worksheet>'
	).format("".join(body))
	sheet_name = (fmt.get("sheet_name") or "Sheet1").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
	buf = io.BytesIO()
	with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
		z.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""")
		z.writestr("_rels/.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""")
		z.writestr("xl/workbook.xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="{0}" sheetId="1" r:id="rId1"/></sheets></workbook>""".format(sheet_name))
		z.writestr("xl/_rels/workbook.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>""")
		z.writestr("xl/worksheets/sheet1.xml", sheet)
	return buf.getvalue()


def write_fixed(fmt, padded, rows, bank):
	length = cint(fmt.get("record_length"))
	total_cents = sum(int(round(flt(r.money) * 100)) for r in rows)
	ctx = {
		"bank": bank, "count": len(rows), "total_cents": total_cents,
		"total_amount": "{0:.2f}".format(total_cents / 100),
	}

	def records(template):
		if not template:
			return []
		text = render_jinja(template, ctx)
		return [line for line in text.replace("\r\n", "\n").split("\n") if line != ""]

	lines = records(fmt.get("header_template"))
	for cells in padded:
		lines.append("".join(cells))
	lines += records(fmt.get("trailer_template"))
	if length:
		for i, line in enumerate(lines):
			if len(line) > length:
				frappe.throw(_("Line {0} of the {1} file is {2} characters, longer than {3}.").format(
					i + 1, fmt.get("name"), len(line), length))
			lines[i] = line.ljust(length)
	eol = _eol(fmt)
	return (eol.join(lines) + eol).encode("utf-8") if lines else b""


def file_extension(fmt):
	return {"CSV": "csv", "Excel (.xlsx)": "xlsx"}.get(fmt.get("file_type"), "txt")


def file_name(fmt):
	now = frappe.utils.now_datetime()
	pattern = fmt.get("filename_pattern")
	if pattern:
		base = render_jinja(pattern, {
			"yyyy": now.strftime("%Y"), "mm": now.strftime("%m"), "month_name": now.strftime("%B"),
			"yymmdd": now.strftime("%y%m%d"), "format_name": fmt.get("name"),
		}).strip()
	else:
		base = "{0}-{1}".format(now.strftime("%Y-%m-%d"), fmt.get("name"))
	base = "".join(ch for ch in base if ch.isalnum() or ch in "-_ .").strip() or "payouts"
	return "{0}.{1}".format(base, file_extension(fmt))


def render_format(fmt, rows):
	bank = get_bank(fmt)
	header, table, padded = build_table(fmt, rows, bank)
	kind = fmt.get("file_type")
	if kind == "Excel (.xlsx)":
		content = write_xlsx(fmt, header, table)
	elif kind == "Fixed-width text":
		content = write_fixed(fmt, padded, rows, bank)
	else:
		content = write_csv(fmt, header, table)
	preview = []
	if cint(fmt.get("include_header_row")) and kind != "Fixed-width text":
		preview.append(header)
	preview += [["{0:.2f}".format(v) if isinstance(v, float) else v for v in r] for r in table]
	return content, preview, bank


def get_format(name):
	if not name or not frappe.db.exists(FORMAT, name):
		frappe.throw(_("Choose a payout export format."))
	fmt = frappe.get_doc(FORMAT, name)
	if not cint(fmt.get("enabled")):
		frappe.throw(_("Format {0} is disabled.").format(name))
	return fmt


def _check_methods(fmt, rows, strict):
	methods = format_methods(fmt)
	if not methods:
		return []
	wrong = [r for r in rows if r.payment_method not in methods]
	if wrong and strict:
		frappe.throw(_("These payouts are not {0} and were not included: {1}").format(
			" or ".join(methods), ", ".join(r.consignor_name or r.name for r in wrong)))
	return wrong


def _check_money(rows):
	zero = [r.consignor_name or r.name for r in rows if r.money <= 0]
	if zero:
		frappe.throw(_("These payouts have no money to pay: {0}").format(", ".join(zero)))


def _mark_exported(rows, format_name):
	now = frappe.utils.now_datetime()
	for r in rows:
		frappe.db.set_value("Consignor Payout", r.name, {
			"already_exported": 1, "exported_on": now, "exported_format": format_name,
		}, update_modified=False)


def _download(filename, content):
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = content
	frappe.local.response.type = "download"


def build_export(names, export_format=None, all_formats=False, confirm=False, strict_methods=True):
	"""Return (filename, content) and mark the payouts exported."""
	rows = load_payouts(names)
	_check_money(rows)
	exported = [r for r in rows if cint(r.already_exported)]
	if exported and not cint(confirm):
		frappe.throw(_("Already exported before: {0}. Export again only if the bank needs the file again.").format(
			", ".join("{0} ({1}{2})".format(r.name, r.exported_format or "", ", " + str(r.exported_on) if r.exported_on else "")
			         for r in exported)), title=_("Already exported"))

	if cint(all_formats):
		formats = enabled_formats()
		groups = {}
		left = []
		for r in rows:
			target = default_format_for(r.payment_method, formats)
			if target:
				groups.setdefault(target, []).append(r)
			else:
				left.append(r)
		if left:
			frappe.throw(_("No export format is set for these payouts: {0}").format(
				", ".join("{0} ({1})".format(r.consignor_name or r.name, r.payment_method) for r in left)))
		buf = io.BytesIO()
		with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
			for fname, group in groups.items():
				fmt = get_format(fname)
				content, _preview, _bank = render_format(fmt, group)
				z.writestr(file_name(fmt), content)
				_mark_exported(group, fname)
		return "{0}-payouts.zip".format(frappe.utils.now_datetime().strftime("%Y-%m-%d")), buf.getvalue()

	if not export_format:
		formats = enabled_formats()
		choices = {default_format_for(r.payment_method, formats) for r in rows}
		if len(choices) == 1 and None not in choices:
			export_format = choices.pop()
		else:
			frappe.throw(_("Choose an export format."))
	fmt = get_format(export_format)
	_check_methods(fmt, rows, strict_methods)
	content, _preview, _bank = render_format(fmt, rows)
	_mark_exported(rows, fmt.name)
	return file_name(fmt), content


# ---------------------------------------------------------------- whitelisted methods

def _batch_payout_names(batch):
	if cint(frappe.db.get_value("Consignor Batch Payout", batch, "docstatus")) != 1:
		frappe.throw(_("Submit the batch payout before exporting it for the bank."))
	return frappe.get_all("Consignor Payout", filters={"batch_payout": batch, "docstatus": 1}, pluck="name")


def resolve_names(names=None, batch=None):
	if batch:
		names = _batch_payout_names(batch)
		if not names:
			frappe.throw(_("This batch has no submitted payouts."))
		return names
	return _names(names)


@frappe.whitelist()
def get_export_choices(names=None, batch=None):
	"""Formats to offer, the default for the selection, and payouts exported before."""
	require_system_manager()
	names = resolve_names(names, batch)
	rows = load_payouts(names, submitted_only=False)
	formats = enabled_formats()
	methods = sorted({r.payment_method or "" for r in rows})
	defaults = {m: default_format_for(m, formats) for m in methods}
	chosen = {d for d in defaults.values() if d}
	return {
		"names": [r.name for r in rows],
		"formats": [{"name": f.name, "file_type": f.file_type} for f in formats],
		"default": chosen.pop() if len(chosen) == 1 and all(defaults.values()) else None,
		"methods": methods,
		"mixed": len(methods) > 1,
		"not_submitted": [r.name for r in rows if cint(r.docstatus) != 1],
		"exported": [{"name": r.name, "format": r.exported_format, "on": str(r.exported_on or "")} 
		             for r in rows if cint(r.already_exported)],
	}


@frappe.whitelist()
def export_payouts(names=None, batch=None, export_format=None, all_formats=0, confirm=0):
	require_system_manager()
	names = resolve_names(names, batch)
	filename, content = build_export(names, export_format, cint(all_formats), cint(confirm))
	if hasattr(frappe.db, "commit"):
		frappe.db.commit()
	_download(filename, content)


@frappe.whitelist()
def preview_format(export_format, limit=5):
	"""First rows of the file this format makes from the latest submitted payouts. Nothing is marked exported."""
	require_system_manager()
	fmt = frappe.get_doc(FORMAT, export_format)
	methods = format_methods(fmt)
	filters = {"docstatus": 1}
	rows = frappe.get_all("Consignor Payout", filters=filters, fields=PAYOUT_FIELDS, order_by="payout_date desc, creation desc")
	for r in rows:
		r.money = get_money_part(r)
	rows = [r for r in rows if r.money > 0 and (not methods or r.payment_method in methods)]
	rows = rows[: max(1, cint(limit) or 5)]
	rows.sort(key=lambda r: (r.consignor_name or "", r.name))
	if not rows:
		return {"text": "", "rows": [], "note": _("No submitted payouts to preview with.")}
	content, preview, bank = render_format(fmt, rows)
	kind = fmt.get("file_type")
	if kind == "Excel (.xlsx)":
		text = ""
	else:
		text = content.decode("utf-8")
	return {
		"text": text, "rows": preview, "file_type": kind, "filename": file_name(fmt),
		"bank_account": bank.get("name"), "legacy": bool(bank.get("legacy")),
		"payouts": [r.name for r in rows],
	}
