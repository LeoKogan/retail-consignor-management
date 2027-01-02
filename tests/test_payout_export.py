"""Offline tests: configurable bank export for consignor payouts.

Bank details below are example values only.
"""

import importlib
import datetime
import io
import json
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import jinja2

from test_offline import D, OfflineTest, PermissionError_, ValidationError

ROOT = Path(__file__).resolve().parents[1]

# Example store bank details, laid out like the old site_config header.
EXAMPLE_A = "A000000001" + "EX00000001" + "0042" + "026335" + "00220" + "D"
EXAMPLE_Y = "Y" + "EXAMPLE STORE  ".ljust(15) + "EXAMPLE STORE LONG NAME".ljust(30) + "999" + "00011" + "1234567".rjust(12)
EXAMPLE_HEADER = {"record_a": EXAMPLE_A.ljust(105), "record_y": EXAMPLE_Y.ljust(105), "julian": "026340", "agreement": "EX123456ABC"}


def _formatdate(value, fmt="yyyy-mm-dd"):
	d = datetime.date.fromisoformat(str(value)[:10])
	return fmt.replace("MMMM", MONTHS[d.month - 1]).replace("YYYY", str(d.year))


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


def old_module():
	"""The payout export as it was before formats (commit d39b169), to compare output byte for byte."""
	source = subprocess.check_output(
		["git", "show", "d39b169:retail_consignor_management/retail_consignor_management/doctype/consignor_payout/consignor_payout.py"],
		cwd=ROOT,
	)
	import frappe

	frappe.utils.formatdate = _formatdate
	module = types.ModuleType("old_consignor_payout")
	exec(compile(source, "old_consignor_payout.py", "exec"), module.__dict__)
	return module


def sheet_parts(content):
	with zipfile.ZipFile(io.BytesIO(content)) as z:
		return {name: z.read(name) for name in z.namelist()}


class PayoutExportTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.x = importlib.import_module("retail_consignor_management.payout_export")
		self.setup = importlib.import_module("retail_consignor_management.patches.setup_payout_export")
		self.f.render_template = lambda template, context: jinja2.Environment().from_string(template).render(context)
		self.f.local = types.SimpleNamespace(response=D())
		self.roles = ["System Manager"]
		self.f.get_roles = lambda user=None: self.roles

		def only_for(roles):
			roles = [roles] if isinstance(roles, str) else roles
			if not set(roles) & set(self.roles):
				raise PermissionError_("Not permitted")

		self.f.only_for = only_for
		self.s.add("DocType", name="Payout Export Format")
		for spec in self.setup.starting_formats():
			self.s.add("Payout Export Format", name=spec["format_name"], **spec)
		self.bank = self.s.add(
			"Bank Account", name="Example Bank - Store", is_company_account=1, company="Test Company",
			account="Bank - TST", bank_account_no="1234567".rjust(12), branch_code="00011",
			custom_originator_id="EX00000001", custom_file_creation_number="0042", custom_eft_file_date="026335",
			custom_eft_data_centre="00220", custom_eft_service_id="D", custom_originator_short_name="EXAMPLE STORE  ",
			custom_originator_long_name="EXAMPLE STORE LONG NAME", custom_institution_number="999",
			custom_eft_due_date="026340", custom_etransfer_agreement_id="EX123456ABC",
		)
		self.s.singles[("Consignor Settings", "default_payout_bank_account")] = self.bank.name
		self.s.add("Store Consignor", name="CONS-A", prefix="ASH", brand_name="Ash & Co")
		self.s.add("Store Consignor", name="CONS-B", prefix="BIR")
		self.p1 = self.payout("PAY-1", "CONS-A", "Ash & Co", "e-Transfer", 100, etransfer_email="ash@example.com")
		self.p2 = self.payout("PAY-2", "CONS-B", "Birch <Studio>", "e-Transfer", 55.5, etransfer_email="birch@example.com",
		                      store_credit_amount=5.5)
		self.p3 = self.payout("PAY-3", "CONS-A", "Ash & Co", "Direct Deposit", 80, bank_institution="2",
		                      bank_transit="123", bank_account="7654321")
		self.p4 = self.payout("PAY-4", "CONS-B", "Birch Studio", "Direct Deposit", 12.34, bank_institution="003",
		                      bank_transit="00022", bank_account="111")

	def payout(self, name, consignor, consignor_name, method, amount, **values):
		return self.s.add(
			"Consignor Payout", name=name, consignor=consignor, consignor_name=consignor_name,
			payment_method=method, payout_amount=amount, payout_date="2026-12-01", docstatus=1,
			already_exported=0, batch_payout="BATCH-PAY-0001", cheque_number=values.pop("cheque_number", ""), **values,
		)

	def fmt(self, name):
		return self.f.get_doc("Payout Export Format", name)

	# ------------------------------------------------------------ seeded formats match the old files
	def test_seeded_etransfer_workbook_matches_old_output(self):
		old = old_module()
		self.f.conf["consignor_payout_header"] = EXAMPLE_HEADER
		old_rows = old._rows(["PAY-1", "PAY-2"], "etransfer")
		old_bytes = old._xlsx(old_rows)
		fmt = self.fmt("e-Transfer workbook")
		new_bytes, _, _ = self.x.render_format(fmt, self.x.load_payouts(["PAY-2", "PAY-1"]))
		self.assertEqual(sheet_parts(new_bytes), sheet_parts(old_bytes))
		# The zip container can differ only in its entry timestamps (2-second resolution).
		if new_bytes != old_bytes:
			import zipfile
			za, zb = zipfile.ZipFile(io.BytesIO(old_bytes)), zipfile.ZipFile(io.BytesIO(new_bytes))
			strip = lambda z: [(i.filename, i.compress_type, i.external_attr, i.flag_bits) for i in z.infolist()]
			self.assertEqual(strip(za), strip(zb))
		self.assertEqual(self.x.file_name(fmt), "2027-02-February-Etransfer-selected.xlsx")

	def test_seeded_eft_matches_old_output(self):
		old = old_module()
		self.f.conf["consignor_payout_header"] = EXAMPLE_HEADER
		old_bytes = old._eft(old._rows(["PAY-3", "PAY-4"], "eft"))
		fmt = self.fmt("EFT direct deposit")
		new_bytes, _, _ = self.x.render_format(fmt, self.x.load_payouts(["PAY-4", "PAY-3"]))
		self.assertEqual(new_bytes, old_bytes)
		self.assertTrue(all(len(line) == 105 for line in new_bytes.decode().splitlines()))
		self.assertEqual(self.x.file_name(fmt), "2027-02-February-EFT-selected.txt")

	def test_legacy_download_still_works(self):
		old = old_module()
		self.f.conf["consignor_payout_header"] = EXAMPLE_HEADER
		old_bytes = old._eft(old._rows(["PAY-3", "PAY-4"], "eft"))
		payouts = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		)
		payouts.download_payment_file(json.dumps(["PAY-3", "PAY-4"]), "eft")
		response = self.f.local.response
		self.assertEqual(response.filecontent, old_bytes)
		self.assertEqual(response.filename, "2027-02-February-EFT-selected.txt")
		self.assertEqual(self.p3.already_exported, 1)
		with self.assertRaises(ValidationError):
			payouts.download_payment_file(["PAY-1"], "eft")

	# ------------------------------------------------------------ column engine
	def custom_format(self, columns, **values):
		spec = dict(name="Custom", format_name="Custom", enabled=1, file_type="CSV", include_header_row=1,
		            delimiter="Comma", date_format="YYYY-MM-DD", amount_format="Decimal (12.30)", line_ending="LF",
		            columns=columns)
		spec.update(values)
		return self.s.add("Payout Export Format", **spec)

	def test_column_engine_sources(self):
		fmt = self.custom_format([
			{"heading": "Name", "source": "Consignor name"},
			{"heading": "Code", "source": "Consignor code (prefix)"},
			{"heading": "Amount", "source": "Payout amount (money part)"},
			{"heading": "Cents", "source": "Payout amount (full payout)", "value_format": "Cents (1230)"},
			{"heading": "Date", "source": "Payout date", "value_format": "Date", "date_format": "DD/MM/YYYY"},
			{"heading": "Email", "source": "e-Transfer email"},
			{"heading": "Inst", "source": "Consignor bank institution"},
			{"heading": "Transit", "source": "Consignor bank transit"},
			{"heading": "Account", "source": "Consignor bank account"},
			{"heading": "Ref", "source": "Payout reference (payout name)"},
			{"heading": "Batch", "source": "Batch reference (batch name)"},
			{"heading": "Cheque", "source": "Cheque number"},
			{"heading": "PayRef", "source": "Payment reference (X + year-month + row number)"},
			{"heading": "Row", "source": "Row number (1, 2, 3...)"},
			{"heading": "Month", "source": "Payout month (MMMM YYYY)"},
			{"heading": "Fixed", "source": "Fixed value", "fixed_value": "EMT"},
			{"heading": "Jinja", "source": "Jinja expression", "jinja_expression": "{{ consignor_name }} {{ payment_reference }}"},
			{"heading": "Orig", "source": "Store bank: Originator ID / Client Number"},
			{"heading": "Short", "source": "Store bank: Originator Short Name"},
			{"heading": "BInst", "source": "Store bank: Institution Number"},
			{"heading": "BTransit", "source": "Store bank: Transit Number"},
			{"heading": "BAcct", "source": "Store bank: Account Number"},
			{"heading": "Agree", "source": "Store bank: e-Transfer File Agreement ID"},
		])
		self.p3.cheque_number = "00123"
		content, preview, _ = self.x.render_format(fmt, self.x.load_payouts(["PAY-3"]))
		lines = content.decode().splitlines()
		self.assertEqual(lines[0].split(",")[0], "Name")
		row = dict(zip(preview[0], preview[1]))
		self.assertEqual(row["Name"], "Ash & Co")
		self.assertEqual(row["Code"], "ASH")
		self.assertEqual(row["Amount"], "80.00")
		self.assertEqual(row["Cents"], "8000")
		self.assertEqual(row["Date"], "01/12/2026")
		self.assertEqual(row["Inst"], "2")
		self.assertEqual(row["Transit"], "123")
		self.assertEqual(row["Account"], "7654321")
		self.assertEqual(row["Ref"], "PAY-3")
		self.assertEqual(row["Batch"], "BATCH-PAY-0001")
		self.assertEqual(row["Cheque"], "00123")
		self.assertEqual(row["PayRef"], "X27-02001")
		self.assertEqual(row["Row"], "1")
		self.assertEqual(row["Month"], "December 2026")
		self.assertEqual(row["Fixed"], "EMT")
		self.assertEqual(row["Jinja"], "Ash & Co X27-02001")
		self.assertEqual(row["Orig"], "EX00000001")
		self.assertEqual(row["Short"].strip(), "EXAMPLE STORE")
		self.assertEqual(row["BInst"], "999")
		self.assertEqual(row["BTransit"], "00011")
		self.assertEqual(row["BAcct"].strip(), "1234567")
		self.assertEqual(row["Agree"], "EX123456ABC")

	def test_csv_options(self):
		fmt = self.custom_format(
			[{"heading": "Name", "source": "Consignor name"}, {"heading": "Amount", "source": "Payout amount (money part)"}],
			delimiter="Semicolon", include_header_row=0, line_ending="CRLF",
		)
		content, _, _ = self.x.render_format(fmt, self.x.load_payouts(["PAY-1", "PAY-2"]))
		self.assertEqual(content, b"Ash & Co;100.00\r\nBirch <Studio>;50.00\r\n")

	def test_fixed_width_padding(self):
		fit = self.x.fit
		self.assertEqual(fit("ab", 5), "ab   ")
		self.assertEqual(fit("ab", 5, "Right"), "   ab")
		self.assertEqual(fit("7", 3, "Right", "Zero"), "007")
		self.assertEqual(fit("abcdef", 3), "abc")
		fmt = self.custom_format(
			[
				{"heading": "Name", "source": "Consignor name", "width": 8, "alignment": "Left", "pad_character": "Space"},
				{"heading": "Inst", "source": "Consignor bank institution", "width": 3, "alignment": "Right", "pad_character": "Zero"},
				{"heading": "Amount", "source": "Payout amount (money part)", "width": 10, "alignment": "Right", "value_format": "Cents (1230)"},
				{"heading": "Long", "source": "Fixed value", "fixed_value": "ABCDEFGHIJ", "width": 4},
			],
			file_type="Fixed-width text", record_length=30,
			header_template="H{{ fit(bank.custom_originator_id, 10) }}",
			trailer_template="T{{ fit(count, 3, 'Right', 'Zero') }}{{ fit(total_cents, 8, 'Right', 'Zero') }}",
		)
		content, _, _ = self.x.render_format(fmt, self.x.load_payouts(["PAY-3", "PAY-4"]))
		lines = content.decode().split("\n")[:-1]
		self.assertEqual(lines[0], "HEX00000001".ljust(30))
		self.assertEqual(lines[1], "Ash & Co" + "002" + "      8000" + "ABCD" + " " * 5)
		self.assertEqual(lines[2], "Birch St" + "003" + "      1234" + "ABCD" + " " * 5)
		self.assertEqual(lines[3], "T00200009234".ljust(30))
		self.assertTrue(all(len(line) == 30 for line in lines))

	# ------------------------------------------------------------ permissions, submitted only, exported marking
	def test_permissions_checked_on_server(self):
		self.roles = ["Consignor Manager"]
		for call, kwargs in (
			(self.x.export_payouts, {"names": ["PAY-1"], "export_format": "e-Transfer workbook"}),
			(self.x.get_export_choices, {"names": ["PAY-1"]}),
			(self.x.preview_format, {"export_format": "e-Transfer workbook"}),
		):
			with self.assertRaises(PermissionError_):
				call(**kwargs)
		payouts = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		)
		with self.assertRaises(PermissionError_):
			payouts.download_payment_file(["PAY-1"], "etransfer")
		self.assertEqual(self.p1.already_exported, 0)
		meta = json.loads((ROOT / "retail_consignor_management/retail_consignor_management/doctype/payout_export_format/payout_export_format.json").read_text())
		self.assertEqual([p["role"] for p in meta["permissions"]], ["System Manager"])

	def test_only_submitted_payouts_export(self):
		self.p2.docstatus = 0
		with self.assertRaisesRegex(ValidationError, "Only submitted"):
			self.x.build_export(["PAY-1", "PAY-2"], "e-Transfer workbook")
		self.s.add("Consignor Batch Payout", name="BATCH-PAY-0001", docstatus=0)
		with self.assertRaisesRegex(ValidationError, "Submit the batch"):
			self.x.resolve_names(batch="BATCH-PAY-0001")

	def test_exported_marking_and_warning(self):
		filename, content = self.x.build_export(["PAY-1", "PAY-2"], "e-Transfer workbook")
		self.assertTrue(filename.endswith(".xlsx"))
		for p in (self.p1, self.p2):
			self.assertEqual(p.already_exported, 1)
			self.assertEqual(p.exported_format, "e-Transfer workbook")
			self.assertEqual(str(p.exported_on), "2027-02-01 12:00:00")
		with self.assertRaisesRegex(ValidationError, "Already exported"):
			self.x.build_export(["PAY-1"], "e-Transfer workbook")
		self.x.build_export(["PAY-1"], "e-Transfer workbook", confirm=True)

	def test_default_format_and_zip_for_mixed_methods(self):
		choices = self.x.get_export_choices(names=["PAY-1", "PAY-2"])
		self.assertEqual(choices["default"], "e-Transfer workbook")
		mixed = self.x.get_export_choices(names=["PAY-1", "PAY-3"])
		self.assertTrue(mixed["mixed"])
		self.assertIsNone(mixed["default"])
		with self.assertRaisesRegex(ValidationError, "not e-Transfer"):
			self.x.build_export(["PAY-1", "PAY-3"], "e-Transfer workbook")
		filename, content = self.x.build_export(["PAY-1", "PAY-3"], all_formats=True)
		self.assertTrue(filename.endswith(".zip"))
		parts = sheet_parts(content)
		self.assertEqual(sorted(parts), ["2027-02-February-EFT-selected.txt", "2027-02-February-Etransfer-selected.xlsx"])
		self.assertEqual(self.p1.exported_format, "e-Transfer workbook")
		self.assertEqual(self.p3.exported_format, "EFT direct deposit")

	def test_batch_export_uses_its_submitted_payouts(self):
		self.s.add("Consignor Batch Payout", name="BATCH-PAY-0001", docstatus=1)
		self.assertEqual(sorted(self.x.resolve_names(batch="BATCH-PAY-0001")), ["PAY-1", "PAY-2", "PAY-3", "PAY-4"])

	def test_preview_does_not_mark_exported(self):
		result = self.x.preview_format("EFT direct deposit")
		self.assertEqual(len(result["text"].splitlines()), 5)
		self.assertEqual(result["bank_account"], self.bank.name)
		self.assertEqual(self.p3.already_exported, 0)

	# ------------------------------------------------------------ site_config migration and fallback
	def test_site_config_migration(self):
		self.s.rows["Bank Account"] = []
		self.s.singles[("Consignor Settings", "default_payout_bank_account")] = None
		self.s.singles[("Consignor Settings", "company")] = "Test Company"
		self.company()
		for name in ("e-Transfer workbook", "EFT direct deposit"):
			self.s.rows["Payout Export Format"].remove(self.fmt(name))
		self.f.conf["consignor_payout_header"] = json.dumps(EXAMPLE_HEADER)
		name = self.setup.migrate_site_config_header()
		bank = self.f.get_doc("Bank Account", name)
		self.assertEqual(bank.custom_originator_id, "EX00000001")
		self.assertEqual(bank.custom_file_creation_number, "0042")
		self.assertEqual(bank.custom_eft_file_date, "026335")
		self.assertEqual(bank.custom_eft_data_centre, "00220")
		self.assertEqual(bank.custom_eft_service_id, "D")
		self.assertEqual(bank.custom_originator_short_name, "EXAMPLE STORE  ")
		self.assertEqual(bank.custom_institution_number, "999")
		self.assertEqual(bank.branch_code, "00011")
		self.assertEqual(bank.bank_account_no, "     1234567")
		self.assertEqual(bank.custom_eft_due_date, "026340")
		self.assertEqual(bank.custom_etransfer_agreement_id, "EX123456ABC")
		self.assertEqual(self.s.singles[("Consignor Settings", "default_payout_bank_account")], name)
		self.setup.seed_formats(name)
		self.assertEqual(self.fmt("EFT direct deposit").bank_account, name)
		# The migrated Bank Account gives the same EFT file as the old site_config header.
		old = old_module()
		old_bytes = old._eft(old._rows(["PAY-3", "PAY-4"], "eft"))
		new_bytes, _, _ = self.x.render_format(self.fmt("EFT direct deposit"), self.x.load_payouts(["PAY-3", "PAY-4"]))
		self.assertEqual(new_bytes, old_bytes)
		# Running again changes nothing and does not create a second Bank Account.
		self.setup.seed_formats(self.setup.migrate_site_config_header())
		self.assertEqual(len(self.s.rows["Bank Account"]), 1)
		self.assertEqual(len(self.s.rows["Payout Export Format"]), 2)

	def test_site_config_fallback_when_no_bank_account(self):
		self.s.singles[("Consignor Settings", "default_payout_bank_account")] = None
		self.f.conf["consignor_payout_header"] = EXAMPLE_HEADER
		old = old_module()
		old_bytes = old._eft(old._rows(["PAY-3", "PAY-4"], "eft"))
		new_bytes, _, bank = self.x.render_format(self.fmt("EFT direct deposit"), self.x.load_payouts(["PAY-3", "PAY-4"]))
		self.assertTrue(bank.legacy)
		self.assertEqual(new_bytes, old_bytes)

	def test_default_bank_account_ledger_used_for_payout_entry(self):
		accounting = importlib.import_module("retail_consignor_management.accounting")
		self.company()
		self.s.add("Account", name="Bank - TST", company="Test Company")
		self.s.singles[("Consignor Settings", "payout_bank_account")] = "Old Bank - TST"
		self.assertEqual(accounting.get_paid_from_account("Test Company", "e-Transfer"), "Bank - TST")
		self.s.singles[("Consignor Settings", "default_payout_bank_account")] = None
		self.assertEqual(accounting.get_paid_from_account("Test Company", "e-Transfer"), "Old Bank - TST")

	def test_no_bank_values_in_repository(self):
		for path in ("retail_consignor_management/payout_export.py", "retail_consignor_management/patches/setup_payout_export.py"):
			text = (ROOT / path).read_text()
			self.assertNotIn("EX00000001", text)
