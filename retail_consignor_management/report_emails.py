# Copyright (c) 2026, Nardo and contributors
"""Emails consignors their monthly report.

Reports of a finished month are created automatically on the 1st, or by a manager.
They are sent automatically when that is turned on, or by a manager, one or all at once.
What is sent is the saved report. Sending marks it in the same database transaction that queues the
email, so a report is only sent a second time when a manager asks for that.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_first_day, getdate, now_datetime, today

from retail_consignor_management.downloads import get_report_rows, to_csv
from retail_consignor_management.site_url import public_url
from retail_consignor_management.monthly_reports import (
	check_month,
	get_consignors_with_fees,
	get_month_fees,
	get_month_range,
	get_month_sales,
	save_report,
)
from retail_consignor_management.permissions import is_consignment_manager
from retail_consignor_management.rent import charge_month_rent, get_carried_amount
from retail_consignor_management.report_stock import report_pdf
from retail_consignor_management.validation import EMAIL_RE

DOCTYPE = "Consignor Sales Report"
MAX_LINES = 100  # sale lines in the email itself, so mail programs don't cut it off; the file has them all
DEFAULT_SEND_DAY = 1
STORE_TIME_ZONE = "America/Edmonton"
MONTHLY_REPORT_HOUR = 5
_automatic_store_date = ContextVar("automatic_store_date", default=None)


def require_manager():
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can send monthly reports."), frappe.PermissionError)


def get_previous_month():
	return f"{add_days(getdate(get_first_day(today())), -1):%Y-%m}"


def get_month_label(month):
	return f"{get_month_range(month)[0]:%B %Y}"


def get_store_datetime():
	"""Current time at the store, independent of the site's System Settings time zone."""
	zone = (frappe.conf or {}).get("consignor_store_time_zone") or STORE_TIME_ZONE
	return datetime.now(timezone.utc).astimezone(ZoneInfo(zone))


def is_finished(month):
	day = _automatic_store_date.get() or getdate(today())
	return getdate(day) > get_month_range(month)[1]


def check_finished(month):
	if not is_finished(month):
		frappe.throw(
			_("{0} isn't over yet. Its reports can be sent from the first day of the next month.").format(
				get_month_label(month)
			)
		)


def is_sent(report):
	return bool(cint(report.report_sent) or report.report_status == "Sent")


def can_send_email():
	from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant import (
		has_outgoing_email,
	)

	return bool(frappe.are_emails_muted() or has_outgoing_email())


def money(value):
	value = flt(value, 2)
	return f"{'-' if value < 0 else ''}${abs(value):,.2f}"


# What a manager sees and sends


def get_overview(month):
	"""Every consignor with sales, fees or a report in a month, and where their report stands."""
	check_month(month)
	sales = get_month_sales(month)
	with_fees = get_consignors_with_fees(month)
	reports = {
		row.email_id: row
		for row in frappe.get_all(
			DOCTYPE,
			filters={"month_of_sales": month},
			fields=["name", "email_id", "consignor_name", "total_month_sales", "total_payment_to_consignor",
			        "total_fees", "total_after_fees", "carried_from_before", "report_sent", "report_status", "sent_on", "sent_to"],
			order_by="creation asc",
			limit_page_length=0,
		)
	}
	names = set(sales) | with_fees | set(reports)
	consignors = {
		row.name: row
		for row in frappe.get_all(
			"Store Consignor", filters={"name": ["in", list(names)]},
			fields=["name", "brand_name", "email_id", "enabled"], limit_page_length=0,
		)
	} if names else {}
	delivery = get_delivery([row.name for row in reports.values()])

	rows = []
	for name in names:
		consignor, report = consignors.get(name), reports.get(name)
		if not consignor and not report:
			continue  # sales of someone who has no consignor record
		row = frappe._dict(
			consignor=name,
			consignor_name=(consignor and consignor.brand_name) or (report and report.consignor_name) or name,
			email=consignor and consignor.email_id,
			problem=get_problem(consignor),
			report=report and report.name,
		)
		if report:
			row.update(
				sales=flt(report.total_month_sales), share=flt(report.total_payment_to_consignor),
				fees=flt(report.total_fees), carried=flt(report.carried_from_before),
				sent_on=report.sent_on, sent_to=report.sent_to,
			)
			row.payout = flt(report.total_after_fees) if row.fees or row.carried else row.share
		if report and is_sent(report):
			row.status = {"Error": "Failed", "Sending": "Waiting"}.get(delivery.get(report.name), "Sent")
		else:
			start, end = get_month_range(month)
			fees = get_month_fees(name, start, end) if name in with_fees else []
			current = (*get_totals(sales.get(name, []), fees), get_carried_amount(name, start))
			if not report:
				row.update(status="Missing", sales=current[0], share=current[1], fees=current[2], carried=current[3])
				row.payout = max(flt(row.share - row.fees - row.carried, 2), 0) if row.fees or row.carried else row.share
			elif (name in sales or fees) and any(
				abs(a - b) > 0.005
				for a, b in zip(current, (row.sales, row.share, row.fees, row.carried), strict=True)
			):
				row.status = "Changed"
			else:
				row.status = "Ready"
		rows.append(row)
	return sorted(rows, key=lambda row: str(row.consignor_name).lower())


def get_totals(sales, fees):
	"""Added up in the same way as a saved report."""
	return (
		flt(sum(flt(row.retail_amount, 2) for row in sales), 2),
		flt(sum(flt(row.consignor_share, 2) for row in sales), 2),
		flt(sum(flt(fee["amount"]) for fee in fees), 2),
	)


def get_problem(consignor):
	"""Why a consignor can't get the email, or None."""
	if not consignor:
		return _("The consignor record no longer exists.")
	if not cint(consignor.enabled):
		return _("Enabled for Reports is off for this consignor.")
	if not EMAIL_RE.fullmatch((consignor.email_id or "").strip()):
		return _("The consignor has no valid email address.")
	return None


def get_delivery(names):
	"""The delivery status of the last email of each report."""
	if not names:
		return {}
	return {
		row.reference_name: row.delivery_status
		for row in frappe.get_all(
			"Communication",
			filters={"reference_doctype": DOCTYPE, "reference_name": ["in", names], "communication_medium": "Email",
			         "sent_or_received": "Sent"},
			fields=["reference_name", "delivery_status"],
			order_by="creation asc",
			limit_page_length=0,
		)
	}


@frappe.whitelist(methods=["POST"])
def prepare_reports(month):
	"""Create the missing reports of a month, and update unsent ones whose sales or fees changed."""
	require_manager()
	check_month(month)
	return _prepare_reports(month)


def _prepare_reports(month):
	result = {"saved": 0, "failed": []}
	todo = [row for row in get_overview(month) if row.status in ("Missing", "Changed") and not row.problem]
	if not todo:
		return result
	sales = get_month_sales(month)
	for row in todo:
		try:
			save_report(row.consignor, month, sales.get(row.consignor, []))
			frappe.db.commit()  # nosemgrep: one report that fails must not undo the others
			result["saved"] += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Monthly report not created: {row.consignor}", message=frappe.get_traceback())
			frappe.db.commit()  # nosemgrep
			result["failed"].append(row.consignor_name)
	return result


@frappe.whitelist(methods=["POST"])
def send_report(name, resend=0):
	"""Email one report to its consignor. A sent report goes out again only with resend."""
	require_manager()
	return {"sent_to": _send_report(name, cint(resend))}


@frappe.whitelist(methods=["POST"])
def send_reports(month, names):
	"""Email the reports a manager reviewed. Any that were sent or changed in the meantime are left out."""
	require_manager()
	check_month(month)
	return _send_reports(month, frappe.parse_json(names) or [])


def _send_reports(month, names=None):
	check_finished(month)
	check_email_account()
	result = {"sent": 0, "skipped": [], "failed": []}
	for row in get_overview(month):
		if not row.report or (names is not None and row.report not in names):
			continue
		if row.status != "Ready" or row.problem:
			if row.status in ("Ready", "Changed"):
				result["skipped"].append(row.consignor_name)
			continue
		try:
			_send_report(row.report)
			frappe.db.commit()  # nosemgrep: keep what was sent when a later one fails
			result["sent"] += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Monthly report not sent: {row.report}", message=frappe.get_traceback())
			frappe.db.commit()  # nosemgrep
			result["failed"].append(row.consignor_name)
	return result


def check_email_account():
	if not can_send_email():
		frappe.throw(_("Nothing was sent. Set up a default outgoing Email Account first."))


def _send_report(name, resend=False):
	# The lock makes a second click, or the daily job, wait and then see that it is sent.
	locked = frappe.db.get_value(DOCTYPE, name, ["report_sent", "report_status", "email_id"], as_dict=True, for_update=True)
	if not locked:
		frappe.throw(_("Monthly report {0} does not exist.").format(name))
	if is_sent(locked) and not resend:
		frappe.throw(_("Monthly report {0} has already been sent.").format(name))
	report = frappe.get_doc(DOCTYPE, name)
	check_month(report.month_of_sales)
	check_finished(report.month_of_sales)
	check_email_account()
	consignor = frappe.db.get_value(
		"Store Consignor", locked.email_id, ["name", "first_name", "brand_name", "email_id", "enabled", "portal_user"],
		as_dict=True,
	)
	problem = get_problem(consignor)
	if problem:
		frappe.throw(_("The report for {0} was not sent. {1}").format(report.consignor_name, problem))

	address = consignor.email_id.strip()
	queue_email(report, consignor, address)
	frappe.db.set_value(
		DOCTYPE,
		name,
		{"report_sent": 1, "report_status": "Sent", "sent_on": now_datetime(), "sent_to": address,
		 "sent_by": frappe.session.user},
	)
	return address


def queue_email(report, consignor, address):
	"""Queue the email and log it, so it also shows in the email thread on the consignor's profile."""
	subject, message = get_email(report, consignor)
	pdf = report_pdf(report)
	log = frappe.get_doc(
		{
			"doctype": "Communication",
			"communication_type": "Communication",
			"communication_medium": "Email",
			"sent_or_received": "Sent",
			"subject": subject,
			"content": message,
			"recipients": address,
			"reference_doctype": DOCTYPE,
			"reference_name": report.name,
			"has_attachment": 1,
			"timeline_links": [{"link_doctype": "Store Consignor", "link_name": consignor.name}],
		}
	)
	log.flags.skip_add_signature = True
	log.insert(ignore_permissions=True)
	queued = frappe.sendmail(
		recipients=[address],
		subject=subject,
		message=message,
		attachments=[
			{"fname": f"{report.name}.pdf", "fcontent": pdf},
			{"fname": f"{report.name}.csv", "fcontent": to_csv(get_report_rows(report))},
		],
		reference_doctype=DOCTYPE,
		reference_name=report.name,
		communication=log.name,
	)
	if not queued:
		frappe.throw(_("{0} has unsubscribed from all emails of this site.").format(address))
	# The store's address, not the person who pressed the button
	log.db_set({"sender": queued.sender, "sender_full_name": get_store_name(), "delivery_status": "Sending"})


def get_store_name():
	from retail_consignor_management.consignment_dropoff import get_company

	return get_company(required=False) or _("the store")


def get_email(report, consignor):
	from bs4 import BeautifulSoup

	from retail_consignor_management.report_stock import PRINT_FORMAT, check_report_access, permitted_print

	check_report_access(report)
	month, store = get_month_label(report.month_of_sales), get_store_name()
	with permitted_print(report):
		printed = frappe.get_print(DOCTYPE, report.name, PRINT_FORMAT, doc=report, no_letterhead=1)
	content = BeautifulSoup(printed, "html.parser").select_one(".consignor-monthly-report-content")
	if content is None:
		frappe.throw(_("The monthly report Print Format could not be rendered."))
	# Mail programs cut off long emails. The attached PDF has every sale.
	sales = content.select_one(".consignor-report-sales")
	if sales:
		rows = sales.select("tbody > tr")
		if len(rows) > MAX_LINES:
			for row in rows[MAX_LINES:]:
				row.decompose()
			note = content.new_tag("p")
			note.string = _("And {0} more sales. The attached files list every sale.").format(len(rows) - MAX_LINES)
			sales.insert_after(note)
	message = frappe.render_template(
		"retail_consignor_management/templates/emails/consignor_monthly_report.html",
		{
			"report": report,
			"first_name": consignor.first_name or consignor.brand_name,
			"month": month,
			"store": store,
			"note": (frappe.db.get_single_value("Consignor Settings", "report_email_message") or "").strip(),
			"content": str(content),
			# Only someone with a login can open the page.
			"link": public_url("/consignor-monthly-report-detail/" + quote(report.name, safe=""))
			if consignor.portal_user
			else None,
		},
	)
	return _("Your {0} sales report from {1}").format(month, store), message


# Automatic creation and sending


@contextmanager
def _monthly_lock(wait=0):
	"""Keep automatic creation and the daily sending job from creating the same reports at once."""
	cache = getattr(frappe, "cache", None)
	if cache is None or not hasattr(cache, "lock"):
		yield True
		return
	lock = cache.lock(
		cache.make_key("retail_consignor_management:monthly-reports"), timeout=3 * 60 * 60,
		blocking_timeout=wait or None,
	)
	acquired = lock.acquire(blocking=bool(wait))
	try:
		if acquired:
			# Read what the previous job committed.
			frappe.db.commit()
		yield acquired
	finally:
		if acquired:
			try:
				frappe.db.commit()
			finally:
				try:
					lock.release()
				except Exception:
					frappe.log_error(title="Monthly report lock was not released", message=frappe.get_traceback())


@contextmanager
def _system_context():
	previous = frappe.session.user
	if previous != "Administrator":
		frappe.set_user("Administrator")
	try:
		yield
	finally:
		if previous != "Administrator":
			frappe.set_user(previous)


def _switch_on(settings, field):
	value = settings.get(field)
	return bool(cint(1 if value in (None, "") else value))


def create_monthly_reports():
	"""Scheduled job: on the 1st from 5:00 AM store time, prepare last month's reports once.

	Sends them in the same run only when automatic sending is on and the send day is the 1st.
	Otherwise a manager sends them, or the daily sending job does on the chosen day.
	"""
	now = get_store_datetime()
	if now.day != 1 or now.hour < MONTHLY_REPORT_HOUR:
		return
	month = f"{now.date() - timedelta(days=1):%Y-%m}"
	settings = frappe.get_single("Consignor Settings")
	send = _switch_on(settings, "auto_send_reports") and now.day >= get_send_day(settings)
	if not _switch_on(settings, "auto_create_reports") and not send:
		return
	if (settings.get("auto_created_month") or "") >= month:
		return
	with _system_context(), _monthly_lock() as acquired:
		if not acquired:
			return  # Another automatic job is running; the next check tries again.
		settings = frappe.get_single("Consignor Settings")
		create = _switch_on(settings, "auto_create_reports")
		send = _switch_on(settings, "auto_send_reports") and now.day >= get_send_day(settings)
		if (not create and not send) or (settings.get("auto_created_month") or "") >= month:
			return
		token = _automatic_store_date.set(now.date())
		try:
			check_month(month)
			check_finished(month)
			rent_failed = charge_month_rent(month)
			prepared = _prepare_reports(month) if create else None
			frappe.db.set_single_value("Consignor Settings", "auto_created_month", month, update_modified=False)
			frappe.db.commit()
			if send:
				settings = frappe.get_single("Consignor Settings")
				if (settings.get("auto_sent_month") or "") < month and not rent_failed:
					_send_automatic(month, prepared)
			frappe.db.commit()
			return prepared
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="Monthly reports were not created", message=frappe.get_traceback())
			# Don't repeat the same error at every check; the daily sending job retries the next day.
			frappe.db.set_single_value("Consignor Settings", "auto_created_month", month, update_modified=False)
			frappe.db.commit()
		finally:
			_automatic_store_date.reset(token)


def _send_automatic(month, prepared=None):
	try:
		check_finished(month)
		check_email_account()
		if prepared is None:
			prepared = _prepare_reports(month)
		result = _send_reports(month)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Monthly reports were not sent", message=frappe.get_traceback())
		return
	if not prepared["failed"] and not result["failed"]:
		frappe.db.set_single_value("Consignor Settings", "auto_sent_month", month, update_modified=False)


def send_scheduled_reports():
	"""Daily job: from the chosen day, send last month's reports once. Failed ones are tried again the next day.

	The 1st is handled by create_monthly_reports at 5:00 AM store time.
	"""
	settings = frappe.get_single("Consignor Settings")
	now = get_store_datetime()
	if not _switch_on(settings, "auto_send_reports") or now.day < get_send_day(settings) or now.day == 1:
		return
	month = f"{now.date().replace(day=1) - timedelta(days=1):%Y-%m}"
	if (settings.auto_sent_month or "") >= month:
		return
	with _system_context(), _monthly_lock(wait=120) as acquired:
		if not acquired:
			frappe.log_error(
				title="Monthly reports were not sent",
				message="Another monthly report job is running. The daily job will try again tomorrow.",
			)
			return
		settings = frappe.get_single("Consignor Settings")
		if not _switch_on(settings, "auto_send_reports") or (settings.auto_sent_month or "") >= month:
			return
		token = _automatic_store_date.set(now.date())
		try:
			check_finished(month)
			if charge_month_rent(month):
				return
			_send_automatic(month)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="Monthly reports were not sent", message=frappe.get_traceback())
		finally:
			_automatic_store_date.reset(token)


def get_send_day(settings):
	return cint(settings.auto_send_day) or DEFAULT_SEND_DAY


def validate_settings(settings):
	"""Consignor Settings validate."""
	if not cint(settings.auto_send_reports):
		return
	settings.auto_send_day = get_send_day(settings)
	if not 1 <= settings.auto_send_day <= 28:
		frappe.throw(_("Day of the Month to Send must be from 1 to 28."))
	if settings.has_value_changed("auto_send_reports"):
		now = get_store_datetime()
		before_first_run = now.day == 1 and now.hour < MONTHLY_REPORT_HOUR
		if now.day >= settings.auto_send_day and not before_first_run:
			previous = now.date().replace(day=1) - timedelta(days=1)
			settings.auto_sent_month = f"{previous:%Y-%m}"
