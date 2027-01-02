"""Automatic monthly Consignor reports, created and sent on the 1st at store time."""

import copy
import importlib
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_offline import D, Doc, OfflineTest  # noqa: E402


class AutomaticMonthlyReportTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.emails = importlib.import_module("retail_consignor_management.report_emails")
		self.monthly = importlib.import_module("retail_consignor_management.monthly_reports")
		self.rent = importlib.import_module("retail_consignor_management.rent")
		self.f.are_emails_muted = lambda: True
		self.f.render_template = lambda path, context: str(context["report"].email_id)
		self.f.sendmail = lambda **kwargs: self.f.emails.append(kwargs) or D(sender="store@example.com")
		self.f.get_traceback = lambda: "traceback"
		self.f.db.commit = self.f.db.rollback = lambda: None
		self.f.db.set_single_value = lambda dt, field, value, **kwargs: self.settings.update({field: value})
		self.settings = Doc(
			self.s, doctype="Consignor Settings", auto_create_reports=1, auto_send_reports=1, auto_send_day=1,
			charge_rent=0, rent_per_location=25, rent_trial_days=90, rent_period_months=1, rent_gst_percent=0,
		)
		self.f.get_single = lambda doctype: self.settings
		self.sales = {}
		self.months = []
		self.saved = []

		def sales(month, consignor=None):
			self.months.append(month)
			return self.sales

		def save(doc, ignore_permissions=False):
			self.assertTrue(ignore_permissions)
			if doc not in self.s.find("Consignor Sales Report"):
				doc.insert(ignore_permissions=ignore_permissions)
			self.saved.append((doc.email_id, doc.month_of_sales, self.f.session.user))
			return doc

		self.fees = {}
		self.patch(self.emails, "get_month_sales", sales)
		self.patch(self.emails, "get_consignors_with_fees", lambda month: set(self.fees))
		self.patch(self.emails, "get_month_fees", lambda name, start, end: self.fees.get(name, []))
		self.patch(self.monthly, "get_month_fees", lambda name, start, end: self.fees.get(name, []))
		self.patch(Doc, "save", save)
		self.at("2027-01-01 05:00")
		self.failing = set()

	def patch(self, target, name, value):
		patcher = mock.patch.object(target, name, value, create=True)
		patcher.start()
		self.addCleanup(patcher.stop)

	def at(self, local):
		now = datetime.fromisoformat(local).replace(tzinfo=ZoneInfo("America/Edmonton"))
		self.patch(self.emails, "get_store_datetime", lambda: now)
		day = str(now.date())
		self.patch(self.emails, "today", lambda: day)
		self.patch(self.rent, "nowdate", lambda: day)
		if hasattr(self.stock, "nowdate"):
			self.patch(self.stock, "nowdate", lambda: day)
		self.patch(self.monthly, "nowdate", lambda: day)

	def add(self, code, report=False, month="2026-12", **consignor):
		name = f"{code}@example.com"
		self.s.add("Store Consignor", **{"name": name, "email_id": name, "brand_name": code, "enabled": 1,
		                               "consignor_rate": 50, "account_balance": 40, **consignor})
		self.sales[name] = [D(retail_amount=40, consignor_share=20)]
		if report:
			return self.s.add(
				"Consignor Sales Report", name=f"CSR-{code}", email_id=name, consignor_name=code, month_of_sales=month,
				total_month_sales=40, total_payment_to_consignor=20, report_status="New", summary_of_consignor_sales=[],
			)
		return name

	def reports(self):
		return self.s.find("Consignor Sales Report")

	def recipients(self):
		return sorted(email["recipients"][0] for email in self.f.emails)

	def test_scheduled_on_the_first_and_uses_store_time(self):
		hooks = importlib.import_module("retail_consignor_management.hooks")
		path = "retail_consignor_management.report_emails.create_monthly_reports"
		self.assertIn(path, hooks.scheduler_events["cron"]["*/15 * 1,2,28-31 * *"])
		self.assertIn("retail_consignor_management.report_emails.send_scheduled_reports", hooks.scheduler_events["daily"])

	def test_creates_last_months_reports_on_the_first_and_sends_none_when_sending_is_off(self):
		self.settings.auto_send_reports = 0
		self.add("a")
		changed = self.add("changed", report=True)
		self.sales[changed.email_id].append(D(retail_amount=10, consignor_share=5))
		self.add("disabled", enabled=0)
		self.f.user_roles = []
		self.f.session.user = "Guest"

		self.at("2026-12-31 23:59")
		self.emails.create_monthly_reports()
		self.at("2027-01-01 04:59")
		self.emails.create_monthly_reports()
		self.assertEqual(self.saved, [])

		self.at("2027-01-01 05:00")
		result = self.emails.create_monthly_reports()
		self.assertEqual(result, {"saved": 2, "failed": []})
		self.assertEqual(sorted((r.email_id, r.month_of_sales) for r in self.reports()),
		                 [("a@example.com", "2026-12"), ("changed@example.com", "2026-12")])
		self.assertEqual(changed.total_month_sales, 50)
		self.assertEqual({user for _, _, user in self.saved}, {"Administrator"})
		self.assertEqual(self.f.session.user, "Guest")
		self.assertEqual(set(self.months), {"2026-12"})
		self.assertEqual(self.f.emails, [])
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.emails.create_monthly_reports()
		self.assertEqual(self.f.emails, [])
		self.assertEqual(self.f.errors, [])

	def test_skips_sent_reports_and_is_idempotent(self):
		self.settings.auto_send_reports = 0
		sent = self.add("sent", report=True)
		sent.report_sent = 1
		status = self.add("status", report=True)
		status.report_status = "Sent"
		for report in (sent, status):
			self.sales[report.email_id].append(D(retail_amount=10, consignor_share=5))
		before = [copy.deepcopy(dict(report)) for report in (sent, status)]
		self.add("new")

		self.emails.create_monthly_reports()
		self.assertEqual([name for name, _, _ in self.saved], ["new@example.com"])
		self.at("2027-01-01 05:15")
		self.emails.create_monthly_reports()
		self.assertEqual(len(self.saved), 1)
		# Even without the monthly marker, the preparation itself doesn't duplicate or resave unchanged reports.
		self.settings.auto_created_month = None
		self.assertEqual(self.emails.create_monthly_reports(), {"saved": 0, "failed": []})
		self.assertEqual(len(self.reports()), 3)
		self.assertEqual([dict(report) for report in (sent, status)], before)
		for report in (sent, status):
			with self.assertRaisesRegex(Exception, "already been sent"):
				self.monthly.save_report(report.email_id, "2026-12", self.sales[report.email_id])

	def test_creation_and_sending_can_both_be_turned_off(self):
		self.settings.update(auto_create_reports=0, auto_send_reports=0)
		self.add("a")
		with mock.patch.object(self.emails, "charge_month_rent") as rent:
			self.emails.create_monthly_reports()
			rent.assert_not_called()
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.reports(), [])
		self.assertEqual(self.f.emails, [])
		self.assertFalse(self.settings.auto_created_month)

	def test_sends_right_after_creating_and_only_once(self):
		sent = self.add("sent", report=True)
		sent.update(report_sent=1, report_status="Sent", sent_to="original@example.com")
		self.add("a")
		self.add("b")
		self.at("2027-01-01 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.f.emails, [])
		self.at("2027-01-01 05:00")
		self.emails.create_monthly_reports()
		self.assertEqual(self.recipients(), ["a@example.com", "b@example.com"])
		self.assertEqual(self.settings.auto_sent_month, "2026-12")
		self.assertEqual(sent.sent_to, "original@example.com")
		self.emails.create_monthly_reports()
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(len(self.f.emails), 2)
		self.assertEqual(self.f.errors, [])

	def test_later_send_day_leaves_time_for_review(self):
		self.settings.auto_send_day = 3
		self.add("a")
		self.emails.create_monthly_reports()
		self.assertEqual(len(self.reports()), 1)
		self.assertEqual(self.f.emails, [])
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.f.emails, [])
		self.at("2027-01-03 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.recipients(), ["a@example.com"])

	def test_failed_send_is_retried_the_next_day(self):
		self.add("a")
		self.add("b")
		original = self.f.sendmail

		def sendmail(**kwargs):
			if kwargs["recipients"] == ["a@example.com"] and self.failing:
				return None
			return original(**kwargs)

		self.failing = {"a"}
		self.f.sendmail = sendmail
		self.emails.create_monthly_reports()
		self.assertEqual(self.recipients(), ["b@example.com"])
		self.assertFalse(self.settings.auto_sent_month)
		self.assertEqual(len(self.f.errors), 1)
		self.failing = set()
		self.at("2027-01-01 05:15")
		self.emails.create_monthly_reports()
		self.assertEqual(len(self.f.emails), 1)
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.recipients(), ["a@example.com", "b@example.com"])
		self.assertEqual(self.settings.auto_sent_month, "2026-12")

	def test_no_outgoing_email_account_logs_an_error_and_keeps_reports(self):
		self.add("a")
		with mock.patch.object(self.emails, "can_send_email", return_value=False):
			self.emails.create_monthly_reports()
		self.assertEqual(len(self.reports()), 1)
		self.assertFalse(self.reports()[0].report_sent)
		self.assertEqual(self.f.emails, [])
		self.assertEqual(len(self.f.errors), 1)
		self.assertEqual(self.f.errors[0][1]["title"], "Monthly reports were not sent")
		self.assertFalse(self.settings.auto_sent_month)
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.recipients(), ["a@example.com"])

	def test_unfinished_month_is_neither_created_nor_sent(self):
		self.add("a")
		with mock.patch.object(self.emails, "is_finished", return_value=False):
			self.emails.create_monthly_reports()
		self.assertEqual(self.reports(), [])
		self.assertEqual(self.f.emails, [])
		report = self.add("current", report=True, month="2027-01")
		with self.assertRaisesRegex(Exception, "isn't over yet"):
			self.emails._send_report(report.name)
		self.assertEqual(self.f.emails, [])

	def test_system_time_zone_behind_the_store_still_sends_the_finished_month(self):
		self.add("a")
		self.patch(self.emails, "today", lambda: "2026-12-31")
		self.emails.create_monthly_reports()
		self.assertEqual(self.recipients(), ["a@example.com"])
		self.assertFalse(self.emails.is_finished("2026-12"))  # manual context restored

	def test_rent_is_charged_for_the_finished_month_before_reports(self):
		order = []
		self.add("a")
		with mock.patch.object(self.emails, "charge_month_rent", side_effect=lambda month: order.append(("rent", month)) or []), 		     mock.patch.object(self.emails, "_prepare_reports", side_effect=lambda month: order.append(("reports", month)) or {"saved": 0, "failed": []}):
			self.emails.create_monthly_reports()
		self.assertEqual(order, [("rent", "2026-12"), ("reports", "2026-12")])

	def test_pending_rent_is_posted_to_the_finished_month_once(self):
		self.settings.charge_rent = 1
		name = self.add("a", rent_plan="Own amount", rent_monthly_amount=25, rent_next_date="2026-12-31")
		fee_module = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_fee.consignor_fee"
		)
		Fee = fee_module.ConsignorFee

		def submit(doc):
			Fee.validate(doc)
			doc.docstatus = 1
			Fee.on_submit(doc)

		for method in ("set_totals", "create_ledger_entry", "get_description"):
			self.patch(Doc, method, getattr(Fee, method))
		self.patch(Doc, "submit", submit)

		# The database compares dates and date strings; the in-memory fake needs the same type.
		original = self.f.get_all

		def get_all(doctype, filters=None, **kwargs):
			if doctype == "Consignor Ledger Entry" and filters and "posting_date" in filters:
				filters = dict(filters)
				op, value = filters["posting_date"]
				filters["posting_date"] = [op, [str(v) for v in value] if isinstance(value, list) else str(value)]
				for row in self.s.find(doctype):
					if row.posting_date is not None:
						row.posting_date = str(row.posting_date)
			return original(doctype, filters=filters, **kwargs)

		self.patch(self.f, "get_all", get_all)

		# The daily job at midnight comes first and must not skip December's pending rent.
		self.rent.charge_rent()
		self.emails.create_monthly_reports()
		self.assertEqual(self.rent.charge_month_rent("2026-12"), [])
		charges = [(str(f.period_start), str(f.posting_date)) for f in self.s.find("Consignor Fee")]
		self.assertEqual(charges, [("2026-12-31", "2026-12-31")])
		self.assertEqual(str(self.s.find("Store Consignor", name)[0].rent_next_date), "2027-01-31")
		self.assertEqual(self.f.errors, [])

	def test_failed_rent_holds_back_sending_until_the_next_day(self):
		self.add("a")
		with mock.patch.object(self.emails, "charge_month_rent", return_value=["a@example.com"]):
			self.emails.create_monthly_reports()
		self.assertEqual(len(self.reports()), 1)
		self.assertEqual(self.f.emails, [])
		self.at("2027-01-02 00:00")
		self.emails.send_scheduled_reports()
		self.assertEqual(self.recipients(), ["a@example.com"])

	def test_defaults(self):
		path = ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_settings/consignor_settings.json"
		data = json.loads(path.read_text())
		fields = {f["fieldname"]: f for f in data["fields"]}
		self.assertEqual(fields["auto_create_reports"]["default"], "1")
		self.assertEqual(fields["auto_send_reports"]["default"], "1")
		self.assertEqual(fields["auto_send_day"]["default"], "1")
		order = data["field_order"]
		self.assertEqual(order.index("auto_create_reports"), order.index("monthly_report_section") + 1)
		self.assertEqual(fields["auto_create_reports"]["description"],
		                 "Created on the 1st at 5:00 AM for last month; sending is separate.")


class ActualStoreTimeTests(OfflineTest):
	def test_converts_the_current_instant_to_store_time(self):
		emails = importlib.import_module("retail_consignor_management.report_emails")
		instant = datetime(2027, 1, 1, 11, 0, tzinfo=timezone.utc)
		with mock.patch.object(emails, "datetime") as clock:
			clock.now.side_effect = lambda tz=None: instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
			local = emails.get_store_datetime()
			self.assertEqual((local.year, local.month, local.day, local.hour), (2027, 1, 1, 5))
			self.f.conf["consignor_store_time_zone"] = "UTC"
			self.assertEqual(emails.get_store_datetime().hour, 11)


class AutomaticMonthlyReportPatchTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.patch = importlib.import_module("retail_consignor_management.patches.enable_automatic_monthly_reports")

	def put(self, **values):
		for key, value in values.items():
			self.s.singles[("Consignor Settings", key)] = value

	def get(self, key):
		return self.s.singles.get(("Consignor Settings", key))

	def switches(self):
		return tuple(self.get(f) for f in ("auto_create_reports", "auto_send_reports", "auto_send_day"))

	def test_update_keeps_a_setting_that_was_off(self):
		self.put(auto_send_reports="0", auto_send_day="5", auto_sent_month="2026-11")
		self.patch.execute()
		self.patch.fill_missing()
		self.assertEqual(self.switches(), (0, "0", "5"))
		self.assertEqual(self.get("auto_sent_month"), "2026-11")
		self.assertIsNone(self.get("auto_created_month"))
		patches = (ROOT / "retail_consignor_management/patches.txt").read_text()
		self.assertIn("retail_consignor_management.patches.enable_automatic_monthly_reports",
		              patches.split("[post_model_sync]")[1])

	def test_update_keeps_sending_that_was_on_and_its_day(self):
		self.put(auto_send_reports="1", auto_send_day="10")
		self.patch.execute()
		self.patch.fill_missing()
		self.assertEqual(self.switches(), (0, "1", "10"))

	def test_update_stores_missing_switches_as_off(self):
		self.put(company="Test Company")
		defaults = importlib.import_module("retail_consignor_management.patches.consignor_settings_defaults")
		defaults.execute()  # Runs just before this patch and must not turn the switches on.
		self.assertEqual(self.switches(), (None, None, None))
		self.patch.execute()
		self.patch.fill_missing()
		self.assertEqual(self.switches(), (0, 0, 5))

	def test_update_of_a_site_that_never_saved_its_settings(self):
		self.patch.execute()
		self.patch.fill_missing()
		self.assertEqual(self.switches(), (0, 0, 5))
		path = ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_settings/consignor_settings.json"
		fields = {f["fieldname"]: f for f in json.loads(path.read_text())["fields"]}
		# The other defaults still apply, although the settings now have stored values.
		for field in ("terms_email_enabled", "consignor_health_hour"):
			self.assertEqual(str(self.get(field)), str(fields[field]["default"]))

	def test_new_site_leaves_unsaved_settings_to_the_defaults(self):
		self.patch.fill_missing()
		self.assertEqual(self.s.singles, {})

	def test_migrate_keeps_switches_that_a_manager_turned_off(self):
		self.put(auto_create_reports=0, auto_send_reports=0, auto_send_day=4)
		self.patch.fill_missing()
		self.assertEqual((self.get("auto_create_reports"), self.get("auto_send_reports"), self.get("auto_send_day")),
		                 (0, 0, 4))
		self.s.singles = {("Consignor Settings", "terms_email_subject"): "Terms"}
		self.patch.fill_missing()
		self.assertEqual((self.get("auto_create_reports"), self.get("auto_send_reports"), self.get("auto_send_day")),
		                 (1, 1, 1))
