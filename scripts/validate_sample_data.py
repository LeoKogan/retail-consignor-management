#!/usr/bin/env python3
"""Validate sample_data CSVs against develop DocType schemas.

Usage: python3 scripts/validate_sample_data.py
No Frappe site is required.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"
SAMPLE = ROOT / "sample_data"
DOCTYPE_ROOT = APP / "retail_consignor_management" / "doctype"
CUSTOM_FIELDS = APP / "fixtures" / "custom_field.json"

NO_VALUE_FIELDTYPES = {
	"Section Break",
	"Column Break",
	"Tab Break",
	"HTML",
	"Button",
	"Fold",
	"Heading",
	"Table",
	"Table MultiSelect",
}
TABLE_FIELDTYPES = {"Table", "Table MultiSelect"}

# ERPNext DocTypes used by the sample CSVs. Field labels match ERPNext v16.
ERPNEXT_SCHEMAS = {
	"Item Group": {
		"fields": [
			{"fieldname": "item_group_name", "label": "Item Group Name", "fieldtype": "Data"},
			{"fieldname": "parent_item_group", "label": "Parent Item Group", "fieldtype": "Link"},
			{"fieldname": "is_group", "label": "Is Group", "fieldtype": "Check"},
		]
	},
	"Brand": {
		"fields": [
			{"fieldname": "brand", "label": "Brand Name", "fieldtype": "Data"},
			{"fieldname": "description", "label": "Description", "fieldtype": "Text"},
		]
	},
	"Item": {
		"fields": [
			# Item.product_id is a Custom Field owned by retail_store (no longer a fixture here).
			{"fieldname": "product_id", "label": "Product ID", "fieldtype": "Data"},
			{"fieldname": "item_code", "label": "Item Code", "fieldtype": "Data"},
			{"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data"},
			{"fieldname": "item_group", "label": "Item Group", "fieldtype": "Link"},
			{"fieldname": "stock_uom", "label": "Default Unit of Measure", "fieldtype": "Link"},
			{"fieldname": "is_stock_item", "label": "Maintain Stock", "fieldtype": "Check"},
			{
				"fieldname": "include_item_in_manufacturing",
				"label": "Include Item In Manufacturing",
				"fieldtype": "Check",
			},
			{"fieldname": "valuation_rate", "label": "Valuation Rate", "fieldtype": "Currency"},
			{"fieldname": "brand", "label": "Brand", "fieldtype": "Link"},
			{"fieldname": "description", "label": "Description", "fieldtype": "Text Editor"},
			{"fieldname": "weight_per_unit", "label": "Weight Per Unit", "fieldtype": "Float"},
			{"fieldname": "weight_uom", "label": "Weight UOM", "fieldtype": "Link"},
			{"fieldname": "is_purchase_item", "label": "Allow Purchase", "fieldtype": "Check"},
			{"fieldname": "is_sales_item", "label": "Allow Sales", "fieldtype": "Check"},
			{
				"fieldname": "item_defaults",
				"label": "Item Defaults",
				"fieldtype": "Table",
				"options": "Item Default",
			},
		]
	},
	"Item Default": {
		"fields": [
			{"fieldname": "company", "label": "Company", "fieldtype": "Link"},
			{"fieldname": "default_warehouse", "label": "Default Warehouse", "fieldtype": "Link"},
		]
	},
	"Item Price": {
		"fields": [
			{"fieldname": "item_code", "label": "Item Code", "fieldtype": "Link"},
			{"fieldname": "uom", "label": "UOM", "fieldtype": "Link"},
			{"fieldname": "price_list", "label": "Price List", "fieldtype": "Link"},
			{"fieldname": "price_list_rate", "label": "Rate", "fieldtype": "Currency"},
		]
	},
}

CSV_DOCTYPES = {
	"01_consignor_category.csv": "Consignor Category",
	"02_item_group.csv": "Item Group",
	"03_brand.csv": "Brand",
	"04_store_consignor.csv": "Store Consignor",
	"05_item.csv": "Item",
	"06_consignor_product.csv": "Consignor Product",
	"07_item_price.csv": "Item Price",
	"08_consignor_dropoff.csv": "Consignor Dropoff",
	"09_consignor_product_sale.csv": "Consignor Product Sale",
	"10_consignor_ledger_entry.csv": "Consignor Ledger Entry",
	"11_consignor_sales_report.csv": "Consignor Sales Report",
	"12_consignor_payout.csv": "Consignor Payout",
	"13_consignor_return.csv": "Consignor Return",
	"14_consignor_applicant.csv": "Consignor Applicant",
	"15_consignor_product_with_variants.csv": "Consignor Product",
	"16_consignor_product_variant.csv": "Consignor Product",
	"17_consignor_fee.csv": "Consignor Fee",
}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?1?[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
ALLOWED_EMAIL_DOMAINS = {"example.com", "craftedgoods.ca"}
PRIVACY_DENY = re.compile(
	r"(password|secret|api[_-]?key|token|ssn|sin\b|iban|routing)",
	re.IGNORECASE,
)


def load_json(path: Path):
	return json.loads(path.read_text(encoding="utf-8"))


def load_repo_doctypes() -> dict[str, dict]:
	schemas = {}
	for path in sorted(DOCTYPE_ROOT.glob("*/*.json")):
		if path.name != f"{path.parent.name}.json":
			continue
		doc = load_json(path)
		if doc.get("doctype") == "DocType" or doc.get("name"):
			schemas[doc["name"]] = doc
	if CUSTOM_FIELDS.exists():
		for cf in load_json(CUSTOM_FIELDS):
			dt = cf["dt"]
			schemas.setdefault(dt, {"name": dt, "fields": []})
			fields = schemas[dt].setdefault("fields", [])
			if not any(f.get("fieldname") == cf["fieldname"] for f in fields):
				fields.append(cf)
	for name, schema in ERPNEXT_SCHEMAS.items():
		schemas.setdefault(name, {"name": name, "fields": list(schema["fields"])})
		# Keep custom fields already merged onto ERPNext DocTypes such as Item.
		existing = {f.get("fieldname") for f in schemas[name].get("fields", [])}
		for field in schema["fields"]:
			if field["fieldname"] not in existing:
				schemas[name].setdefault("fields", []).append(field)
	return schemas


def field_map(schema: dict) -> dict[str, dict]:
	return {f["fieldname"]: f for f in schema.get("fields", []) if f.get("fieldname")}


def header_aliases(schema: dict, schemas: dict[str, dict]) -> dict[str, tuple[dict, dict | None]]:
	"""Map accepted Data Import headers to (field, child table field or None)."""
	aliases: dict[str, tuple[dict, dict | None]] = {}
	name_df = {"fieldname": "name", "label": "ID", "fieldtype": "Data"}
	for header in ("ID", "name"):
		aliases[header] = (name_df, None)

	fields = schema.get("fields", [])
	label_counts: dict[str, int] = {}
	for df in fields:
		if df.get("fieldtype") in NO_VALUE_FIELDTYPES:
			continue
		label = (df.get("label") or df.get("fieldname") or "").strip()
		label_counts[label] = label_counts.get(label, 0) + 1

	for df in fields:
		fieldtype = df.get("fieldtype")
		if fieldtype in TABLE_FIELDTYPES:
			child = schemas.get(df.get("options") or "")
			if not child:
				continue
			table_label = (df.get("label") or df["fieldname"]).strip()
			child_name = {"fieldname": "name", "label": "ID", "fieldtype": "Data"}
			for header in (
				f"{df['fieldname']}.name",
				f"ID ({table_label})",
			):
				aliases[header] = (child_name, df)
			for cdf in child.get("fields", []):
				if cdf.get("fieldtype") in NO_VALUE_FIELDTYPES:
					continue
				clabel = (cdf.get("label") or cdf.get("fieldname") or "").strip()
				for header in (
					f"{df['fieldname']}.{cdf['fieldname']}",
					f"{clabel} ({table_label})",
					cdf["fieldname"],
				):
					aliases.setdefault(header, (cdf, df))
			continue
		if fieldtype in NO_VALUE_FIELDTYPES:
			continue
		label = (df.get("label") or df.get("fieldname") or "").strip()
		aliases[df["fieldname"]] = (df, None)
		if label:
			aliases.setdefault(label, (df, None))
			aliases.setdefault(f"{label} ({df['fieldname']})", (df, None))
	return aliases


def select_options(df: dict) -> list[str]:
	return [opt for opt in (df.get("options") or "").split("\n") if opt]


def parent_headers(headers: list[str], aliases: dict) -> list[int]:
	idxs = []
	for i, header in enumerate(headers):
		mapped = aliases.get(header)
		if mapped and mapped[1] is None:
			idxs.append(i)
	return idxs


def validate_csv(path: Path, doctype: str, schemas: dict[str, dict], errors: list[str]) -> None:
	schema = schemas.get(doctype)
	if not schema:
		errors.append(f"{path.name}: DocType {doctype} schema not found")
		return
	aliases = header_aliases(schema, schemas)
	with path.open(encoding="utf-8", newline="") as handle:
		reader = csv.reader(handle)
		try:
			headers = next(reader)
		except StopIteration:
			errors.append(f"{path.name}: empty CSV")
			return
		if not headers or any(h.strip() == "" for h in headers):
			errors.append(f"{path.name}: blank column header")
		if len(headers) != len(set(headers)):
			errors.append(f"{path.name}: duplicate column headers")

		mapped = []
		for header in headers:
			if header not in aliases:
				errors.append(f"{path.name}: column {header!r} does not match a {doctype} field")
				mapped.append(None)
			else:
				mapped.append(aliases[header])

		parent_idxs = parent_headers(headers, aliases)
		rows = list(reader)
		if not rows:
			errors.append(f"{path.name}: no data rows")
			return

		seen_parent = False
		for row_num, row in enumerate(rows, start=2):
			if len(row) != len(headers):
				errors.append(
					f"{path.name}:{row_num}: expected {len(headers)} columns, found {len(row)}"
				)
				continue
			parent_values = [row[i] for i in parent_idxs]
			is_child_continuation = seen_parent and all(v.strip() == "" for v in parent_values)
			if not is_child_continuation:
				seen_parent = True
			for header, value, mapping in zip(headers, row, mapped):
				if mapping is None:
					continue
				df, table_df = mapping
				if is_child_continuation and table_df is None:
					if value.strip():
						errors.append(
							f"{path.name}:{row_num}: parent column {header!r} must be blank on child rows"
						)
					continue
				if value.strip() == "":
					continue
				fieldtype = df.get("fieldtype")
				if fieldtype == "Select":
					options = select_options(df)
					if options and value not in options:
						errors.append(
							f"{path.name}:{row_num}: {header}={value!r} is not a valid Select option {options}"
						)
				elif fieldtype == "Date" and not DATE_RE.match(value):
					errors.append(f"{path.name}:{row_num}: {header}={value!r} is not YYYY-MM-DD")
				elif fieldtype == "Datetime" and not DATETIME_RE.match(value):
					errors.append(
						f"{path.name}:{row_num}: {header}={value!r} is not YYYY-MM-DD HH:MM:SS"
					)
				elif fieldtype == "Check" and value not in {"0", "1"}:
					errors.append(f"{path.name}:{row_num}: {header}={value!r} is not 0 or 1")


def scan_privacy(errors: list[str]) -> None:
	for path in sorted(SAMPLE.iterdir()):
		text = path.read_text(encoding="utf-8")
		if PRIVACY_DENY.search(text) and path.suffix != ".md":
			# README may mention password fields by name; CSVs must not.
			errors.append(f"{path.name}: possible secret-like token")
		if path.suffix.lower() != ".csv":
			continue
		for email in EMAIL_RE.findall(text):
			domain = email.split("@", 1)[1].lower()
			if domain not in ALLOWED_EMAIL_DOMAINS:
				errors.append(f"{path.name}: email {email} is not a fictional test address")
		for phone in PHONE_RE.findall(text):
			digits = re.sub(r"\D", "", phone)
			if digits.startswith("1"):
				digits = digits[1:]
			if len(digits) == 10 and digits[3:6] != "555":
				errors.append(f"{path.name}: phone {phone} is not a 555 test number")
		if re.search(r"\b\d{7,12}\b", text):
			# Allow SKU-like tokens and dates already checked; flag long digit runs that look like accounts.
			for match in re.findall(r"\b\d{7,12}\b", text):
				if not match.startswith("202"):
					errors.append(f"{path.name}: numeric value {match} looks like an account number")


def main() -> int:
	errors: list[str] = []
	if not SAMPLE.is_dir():
		print("sample_data/ is missing", file=sys.stderr)
		return 1

	schemas = load_repo_doctypes()
	found = {p.name for p in SAMPLE.glob("*.csv")}
	expected = set(CSV_DOCTYPES)
	for missing in sorted(expected - found):
		errors.append(f"missing CSV {missing}")
	for extra in sorted(found - expected):
		errors.append(f"unexpected CSV {extra}")

	for filename, doctype in CSV_DOCTYPES.items():
		path = SAMPLE / filename
		if path.exists():
			validate_csv(path, doctype, schemas, errors)

	scan_privacy(errors)

	if errors:
		print("sample_data validation failed:")
		for error in errors:
			print(f"  - {error}")
		return 1
	print(f"Validated {len(CSV_DOCTYPES)} CSV files in {SAMPLE}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
