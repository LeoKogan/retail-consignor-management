"""Bank payment files become configurable.

Adds the store bank file fields to ERPNext's Bank Account, seeds the two starting Payout Export Formats
("e-Transfer workbook" and "EFT direct deposit") when missing, and moves the old site_config value
consignor_payout_header into a company Bank Account so existing sites keep exporting the same files.
Bank values are only copied from the site's own configuration; none are stored in the repository.
"""

import frappe

FORMAT = "Payout Export Format"

BANK_ACCOUNT_FIELDS = [
	{"fieldname": "custom_payout_file_section", "label": "Bank Payment File Details", "fieldtype": "Section Break",
	 "insert_after": "branch_code", "depends_on": "eval:doc.is_company_account", "collapsible": 1,
	 "description": "Used by the consignor payout export formats. Only System Managers can see these."},
	{"fieldname": "custom_originator_id", "label": "Originator ID / Client Number", "fieldtype": "Data",
	 "insert_after": "custom_payout_file_section", "permlevel": 1},
	{"fieldname": "custom_originator_short_name", "label": "Originator Short Name", "fieldtype": "Data",
	 "insert_after": "custom_originator_id", "permlevel": 1},
	{"fieldname": "custom_originator_long_name", "label": "Originator Long Name", "fieldtype": "Data",
	 "insert_after": "custom_originator_short_name", "permlevel": 1},
	{"fieldname": "custom_institution_number", "label": "Institution Number", "fieldtype": "Data",
	 "insert_after": "custom_originator_long_name", "permlevel": 1,
	 "description": "The store's own institution number. The transit number goes in Branch Code, the account number in Bank Account No."},
	{"fieldname": "custom_payout_file_column", "fieldtype": "Column Break", "insert_after": "custom_institution_number"},
	{"fieldname": "custom_etransfer_agreement_id", "label": "e-Transfer File Agreement ID", "fieldtype": "Data",
	 "insert_after": "custom_payout_file_column", "permlevel": 1},
	{"fieldname": "custom_file_creation_number", "label": "File Creation Number", "fieldtype": "Data",
	 "insert_after": "custom_etransfer_agreement_id", "permlevel": 1},
	{"fieldname": "custom_eft_file_date", "label": "EFT File Creation Date (Julian 0YYDDD)", "fieldtype": "Data",
	 "insert_after": "custom_file_creation_number", "permlevel": 1},
	{"fieldname": "custom_eft_due_date", "label": "EFT Due Date (Julian 0YYDDD)", "fieldtype": "Data",
	 "insert_after": "custom_eft_file_date", "permlevel": 1},
	{"fieldname": "custom_eft_data_centre", "label": "EFT Data Centre", "fieldtype": "Data",
	 "insert_after": "custom_eft_due_date", "permlevel": 1},
	{"fieldname": "custom_eft_service_id", "label": "EFT Service Identifier", "fieldtype": "Data",
	 "insert_after": "custom_eft_data_centre", "permlevel": 1},
]

EFT_HEADER = (
	"A000000001{{ fit(bank.custom_originator_id, 10) }}{{ fit(bank.custom_file_creation_number, 4) }}"
	"{{ fit(bank.custom_eft_file_date, 6) }}{{ fit(bank.custom_eft_data_centre, 5) }}"
	"{{ fit(bank.custom_eft_service_id, 1) }}\n"
	"Y{{ fit(bank.custom_originator_short_name, 15) }}{{ fit(bank.custom_originator_long_name, 30) }}"
	"{{ fit(bank.custom_institution_number, 3) }}{{ fit(bank.branch_code, 5) }}"
	"{{ fit(bank.bank_account_no, 12, 'Right') }}"
)

EFT_TRAILER = (
	"Z         {{ fit(bank.custom_originator_id, 10) }}{{ fit(bank.custom_file_creation_number, 4) }}"
	"0000000000000000000000{{ fit(total_cents, 14, 'Right') }}{{ fit(count, 8, 'Right', 'Zero') }}"
)


def col(heading, source, **kw):
	row = {"heading": heading, "source": source}
	row.update(kw)
	return row


def starting_formats():
	return [
		{
			"format_name": "e-Transfer workbook",
			"enabled": 1,
			"file_type": "Excel (.xlsx)",
			"payment_methods": [{"payment_method": "e-Transfer"}],
			"include_header_row": 1,
			"sheet_name": "PayablesImport",
			"date_format": "YYYY-MM-DD",
			"amount_format": "Decimal (12.30)",
			"line_ending": "LF",
			"filename_pattern": "{{ yyyy }}-{{ mm }}-{{ month_name }}-Etransfer-selected",
			"columns": [
				col("DrCr", "Fixed value", fixed_value="C"),
				col("Amount", "Payout amount (money part)"),
				col("PayeeName", "Consignor name", max_length=30),
				col("PayeeRef", "Payment reference (X + year-month + row number)"),
				col("CustomerRefSundry", "Fixed value", fixed_value=""),
				col("FileAgreementID", "Store bank: e-Transfer File Agreement ID"),
				col("Type", "Fixed value", fixed_value="EMT"),
				col("PayeeEmail", "e-Transfer email"),
				col("SecurityQuestion", "Fixed value", fixed_value="Password Given:"),
				col("SecurityAnswer", "Fixed value", fixed_value=""),
				col("Memo", "Jinja expression",
				    jinja_expression="{{ payout_month }} Payment for consignment products sold by {{ consignor_name }}"),
			],
		},
		{
			"format_name": "EFT direct deposit",
			"enabled": 1,
			"file_type": "Fixed-width text",
			"payment_methods": [{"payment_method": "Direct Deposit"}],
			"include_header_row": 0,
			"date_format": "YYYY-MM-DD",
			"amount_format": "Cents (1230)",
			"line_ending": "LF",
			"record_length": 105,
			"header_template": EFT_HEADER,
			"trailer_template": EFT_TRAILER,
			"filename_pattern": "{{ yyyy }}-{{ mm }}-{{ month_name }}-EFT-selected",
			"columns": [
				col("Record type", "Fixed value", fixed_value="C718", width=4),
				col("Amount (cents)", "Payout amount (money part)", width=10, alignment="Right", pad_character="Space",
				    value_format="Cents (1230)"),
				col("Due date", "Store bank: EFT Due Date (Julian 0YYDDD)"),
				col("Institution", "Consignor bank institution", width=3, alignment="Right", pad_character="Zero", required=1),
				col("Transit", "Consignor bank transit", width=5, alignment="Right", pad_character="Space", required=1),
				col("Account", "Consignor bank account", width=12, alignment="Right", pad_character="Space", required=1),
				col("Consignor name", "Consignor name", width=30, alignment="Right", pad_character="Space", max_length=30),
				col("Cross reference", "Payment reference (X + year-month + row number)", width=19, alignment="Right"),
				col("Sundry", "Payment reference (X + year-month + row number)", width=15, alignment="Right"),
				col("Filler", "Fixed value", fixed_value=" ", width=1),
			],
		},
	]


def ensure_bank_account_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields({"Bank Account": BANK_ACCOUNT_FIELDS}, ignore_validate=True)
	# Only System Managers read or write the store's bank file details.
	from frappe.permissions import add_permission, update_permission_property

	if frappe.db.exists("Role", "System Manager") and not (
		frappe.db.exists("Custom DocPerm", {"parent": "Bank Account", "role": "System Manager", "permlevel": 1})
		or frappe.db.exists("DocPerm", {"parent": "Bank Account", "role": "System Manager", "permlevel": 1})
	):
		add_permission("Bank Account", "System Manager", 1)
		for ptype in ("read", "write"):
			update_permission_property("Bank Account", "System Manager", 1, ptype, 1)


def seed_formats(bank_account=None):
	if not frappe.db.exists("DocType", FORMAT):
		return
	for spec in starting_formats():
		if frappe.db.exists(FORMAT, spec["format_name"]):
			if bank_account and not frappe.db.get_value(FORMAT, spec["format_name"], "bank_account"):
				frappe.db.set_value(FORMAT, spec["format_name"], "bank_account", bank_account, update_modified=False)
			continue
		doc = frappe.get_doc(dict(spec, doctype=FORMAT, name=spec["format_name"], bank_account=bank_account))
		doc.insert(ignore_permissions=True)


def _company():
	company = frappe.db.get_single_value("Consignor Settings", "company")
	if not company:
		company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		companies = frappe.get_all("Company", pluck="name", limit_page_length=2)
		company = companies[0] if len(companies) == 1 else None
	return company


def migrate_site_config_header():
	"""Copy consignor_payout_header from site_config into a company Bank Account. Returns its name or None."""
	from retail_consignor_management.payout_export import _legacy_header, bank_from_legacy_header

	header = _legacy_header()
	if not header:
		return None
	values = bank_from_legacy_header(header)
	company = _company()
	existing = frappe.db.get_single_value("Consignor Settings", "default_payout_bank_account")
	if not existing:
		filters = {"is_company_account": 1}
		if company:
			filters["company"] = company
		accounts = frappe.get_all("Bank Account", filters=filters, fields=["name", "is_default"], order_by="is_default desc")
		if len(accounts) == 1 or (accounts and accounts[0].is_default and not (len(accounts) > 1 and accounts[1].is_default)):
			existing = accounts[0].name
	if existing:
		doc = frappe.get_doc("Bank Account", existing)
	else:
		doc = frappe.get_doc({
			"doctype": "Bank Account",
			"account_name": "Consignor Payouts",
			"is_company_account": 1,
			"company": company,
			"account": frappe.db.get_single_value("Consignor Settings", "payout_bank_account")
			or (frappe.db.get_value("Company", company, "default_bank_account") if company else None),
		})
	for field in (
		"custom_originator_id", "custom_file_creation_number", "custom_eft_file_date", "custom_eft_data_centre",
		"custom_eft_service_id", "custom_originator_short_name", "custom_originator_long_name",
		"custom_institution_number", "branch_code", "bank_account_no", "custom_eft_due_date",
		"custom_etransfer_agreement_id",
	):
		value = values.get(field)
		if value is not None and str(value).strip() and not str(doc.get(field) or "").strip():
			doc.set(field, value)
	if existing:
		for field in (
			"custom_originator_id", "custom_file_creation_number", "custom_eft_file_date", "custom_eft_data_centre",
			"custom_eft_service_id", "custom_originator_short_name", "custom_originator_long_name",
			"custom_institution_number", "branch_code", "bank_account_no", "custom_eft_due_date",
			"custom_etransfer_agreement_id",
		):
			if doc.get(field) not in (None, ""):
				frappe.db.set_value("Bank Account", doc.name, field, doc.get(field), update_modified=False)
	else:
		doc.insert(ignore_permissions=True)
	if not frappe.db.get_single_value("Consignor Settings", "default_payout_bank_account"):
		frappe.db.set_single_value("Consignor Settings", "default_payout_bank_account", doc.name)
	return doc.name


def execute():
	ensure_bank_account_fields()
	bank_account = None
	try:
		bank_account = migrate_site_config_header()
	except Exception:
		frappe.log_error(title="Consignor payout bank details migration failed")
	seed_formats(bank_account or frappe.db.get_single_value("Consignor Settings", "default_payout_bank_account"))
