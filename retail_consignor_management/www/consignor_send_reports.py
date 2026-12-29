# Copyright (c) 2026, Nardo and contributors
import re

import frappe

from retail_consignor_management.portal import apply_portal_context, require_consignor_user
from retail_consignor_management.report_emails import (
	can_send_email,
	get_month_label,
	get_overview,
	get_previous_month,
	is_finished,
	money,
	require_manager,
)

no_cache = 1


def get_context(context):
	consignor = require_consignor_user()  # sends guests to the login page
	require_manager()
	apply_portal_context(context, consignor)
	month = (frappe.form_dict.get("month") or "").strip()
	if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
		month = get_previous_month()
	context.month = month
	context.month_label = get_month_label(month)
	context.is_finished = is_finished(month)
	context.rows = get_overview(month)
	context.to_prepare = [r for r in context.rows if r.status in ("Missing", "Changed") and not r.problem]
	context.ready = [r for r in context.rows if r.status == "Ready" and not r.problem]
	context.can_send_email = can_send_email()
	context.emails_muted = frappe.are_emails_muted()
	context.money = money
	context.title = "Send reports"
