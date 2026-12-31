# Copyright (c) 2026, Nardo and contributors
"""Rent that consignors pay for their place in the stores.

Rent is deducted from what the consignor earns, never billed. A charge is a submitted Consignor Fee,
made on the first day of each rent period. It comes off the consignor's balance. When that is too low,
the balance goes below zero, and the rest is carried forward to later sales.

Every consignor has a Next Rent Date. It only ever moves forward, also while nothing is charged, so
turning rent on, or changing what one consignor pays, never charges a period that already started.
"""

import calendar

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, getdate, nowdate

from retail_consignor_management.outlets import get_label
from retail_consignor_management.permissions import is_consignment_manager

STANDARD, OWN, NONE = "Standard rent", "Own amount", "No rent"
# Ledger entries whose amount changes the balance. The amount of a drop-off is only an estimate.
MONEY_ENTRY_TYPES = [
	"Sale", "Sale Return", "Payout", "Store Credit", "Fee", "Adjustment", "Add", "Lost", "Damage", "Inventory Count",
]
NOT_CHARGED_STATUSES = ("Terminated", "On Hold")


# Also the defaults in Consignor Settings.
STARTING_VALUES = {
	"rent_per_location": 25,
	"rent_trial_days": 90,
	"rent_period_months": 1,
	"rent_gst_percent": 0,
	"record_in_accounts": 1,
}


def set_starting_values():
	"""After install and migrate: a settings page that was saved before these fields existed has no values for them."""
	saved = frappe.db.get_singles_dict("Consignor Settings")
	if not saved:
		return  # Never saved: Frappe uses the defaults of every field, but only while nothing is stored.
	for field, value in STARTING_VALUES.items():
		if saved.get(field) is None:
			frappe.db.set_single_value("Consignor Settings", field, value, update_modified=False)


def get_period_months(settings):
	return max(cint(settings.rent_period_months), 1)


def get_period_end(start, months):
	return add_days(getdate(add_months(getdate(start), months)), -1)


def roll_forward(start, months, not_before):
	"""The first period start on or after a date. Counts from the first start, so a day like the 31st is kept."""
	start, not_before = getdate(start), getdate(not_before)
	periods = 0
	date = start
	while date < not_before:
		periods += 1
		date = getdate(add_months(start, periods * months))
	return date


def get_first_rent_date(consignor, settings):
	"""The day after the trial, which starts with the contract."""
	start = getdate(consignor.contract_start_date or consignor.creation or nowdate())
	return add_days(start, cint(settings.rent_trial_days))


def get_next_rent_date(consignor, settings):
	"""The next date that rent can be charged: never in the past."""
	start = consignor.rent_next_date or get_first_rent_date(consignor, settings)
	return roll_forward(start, get_period_months(settings), nowdate())


def is_charged(consignor, date):
	"""Rent is only for consignors who do business with the store."""
	ended = consignor.contract_end_date and getdate(consignor.contract_end_date) < getdate(date)
	status = getattr(consignor, "consignor_status", None) or consignor.contract_status
	return bool(cint(consignor.enabled) and status not in NOT_CHARGED_STATUSES and not ended)


def get_rent_lines(consignor, start, settings):
	"""What a consignor pays for the period that starts on a date."""
	months = get_period_months(settings)
	lines = []
	plan = consignor.rent_plan or STANDARD
	if plan == STANDARD:
		charges = [(row.location, flt(settings.rent_per_location, 2)) for row in consignor.get("locations") or []]
	else:
		charges = [(None, flt(consignor.rent_monthly_amount, 2) if plan == OWN else 0)]
	for location, rate in charges:
		if rate > 0:
			lines.append(
				{"description": _("Rent"), "outlet": location, "qty": months, "rate": rate, "amount": flt(rate * months, 2)}
			)

	for space in consignor.get("rented_spaces") or []:
		# A month is charged when the space is rented on its first day.
		rented = 0
		for month in range(months):
			day = getdate(add_months(getdate(start), month))
			if (not space.from_date or getdate(space.from_date) <= day) and (
				not space.to_date or getdate(space.to_date) >= day
			):
				rented += 1
		rate = flt(space.monthly_amount, 2)
		if rented and rate > 0:
			lines.append(
				{"description": space.space, "outlet": space.outlet, "qty": rented, "rate": rate,
				 "amount": flt(rate * rented, 2)}
			)
	return lines


def get_overlapping_rent(consignor, start, end, exclude=None):
	"""A rent charge that already covers part of a period. Reversed charges don't count."""
	for fee in frappe.get_all(
		"Consignor Fee",
		filters={"consignor": consignor, "fee_type": "Rent", "docstatus": 1},
		fields=["name", "period_start", "period_end"],
		limit_page_length=0,
	):
		if fee.name != exclude and getdate(fee.period_start) <= getdate(end) and getdate(fee.period_end) >= getdate(start):
			return fee.name
	return None


def charge_rent():
	"""Daily job. Does nothing until a manager turns rent on in Consignor Settings."""
	settings = frappe.get_single("Consignor Settings")
	if not cint(settings.charge_rent):
		return
	for name in frappe.get_all("Store Consignor", pluck="name", limit_page_length=0):
		try:
			if cint(settings.get("auto_create_reports")) or cint(settings.get("auto_send_reports")):
				# Frappe's daily jobs run at midnight. Keep pending rent from the month that just ended
				# before moving this Consignor on to the current period.
				current = getdate(nowdate()).replace(day=1)
				last = getdate(add_days(current, -1))
				charge_consignor(name, settings, first=last.replace(day=1), last=last)
			charge_consignor(name, settings)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Rent was not charged: {name}", message=frappe.get_traceback())


def charge_month_rent(month):
	"""Charge rent that became due in a finished month and is still pending.

	The fee is posted on the day the rent became due, so the month's report includes it.
	The existing consignor lock, next rent date and overlap check prevent double charges.
	"""
	settings = frappe.get_single("Consignor Settings")
	if not cint(settings.charge_rent):
		return []
	first = getdate(month + "-01")
	last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
	failed = []
	for name in frappe.get_all("Store Consignor", pluck="name", limit_page_length=0):
		try:
			charge_consignor(name, settings, first=first, last=last)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Rent was not charged: {name}", message=frappe.get_traceback())
			failed.append(name)
	return failed


def charge_consignor(name, settings, first=None, last=None):
	"""Charge the period that is running now, if its first day has come and it isn't charged yet."""
	# Locks the consignor, so two jobs at once can't charge the same period.
	frappe.db.get_value("Store Consignor", name, "rent_next_date", for_update=True)
	consignor = frappe.get_doc("Store Consignor", name)
	historical = last is not None
	today = getdate(last) if historical else getdate(nowdate())
	if not consignor.rent_next_date:
		if historical:
			return None  # Never initialized: don't start charging a period that already ended.
		consignor.rent_next_date = get_next_rent_date(consignor, settings)
		_set_next_date(name, consignor.rent_next_date)
	start = getdate(consignor.rent_next_date)
	if start > today:
		return None

	months = get_period_months(settings)
	# When the scheduler was off for longer than a period, the periods that ended are not charged.
	while getdate(add_months(start, months)) <= today or (historical and start < first):
		start = getdate(add_months(start, months))
	if historical and start > today:
		return None
	end = get_period_end(start, months)
	_set_next_date(name, add_days(end, 1))

	if not is_charged(consignor, start) or get_overlapping_rent(name, start, end):
		return None
	lines = get_rent_lines(consignor, start, settings)
	if not lines:
		return None
	fee = frappe.get_doc(
		{
			"doctype": "Consignor Fee",
			"consignor": name,
			"fee_type": "Rent",
			"posting_date": str(start) if historical else nowdate(),
			"period_start": start,
			"period_end": end,
			"gst_percent": flt(settings.rent_gst_percent),
			"items": lines,
		}
	)
	fee.insert(ignore_permissions=True)
	fee.flags.ignore_permissions = True
	fee.submit()
	return fee.name


def _set_next_date(consignor, date):
	frappe.db.set_value("Store Consignor", consignor, "rent_next_date", date, update_modified=False)


def start_charging(settings):
	"""When rent is turned on: dates that passed while it was off move to the next period."""
	for row in frappe.get_all(
		"Store Consignor",
		fields=["name", "rent_next_date", "contract_start_date", "creation"],
		limit_page_length=0,
	):
		date = get_next_rent_date(row, settings)
		if not row.rent_next_date or getdate(row.rent_next_date) != date:
			_set_next_date(row.name, date)


def is_missing_locations(consignor):
	"""Standard rent can't be charged until someone chooses the consignor's locations."""
	return bool(
		(consignor.rent_plan or STANDARD) == STANDARD
		and not consignor.get("locations")
		and is_charged(consignor, nowdate())
	)


def get_next_charge(consignor, settings):
	"""The consignor's next charge, or None when they pay nothing."""
	date = get_next_rent_date(consignor, settings)
	lines = get_rent_lines(consignor, date, settings) if is_charged(consignor, date) else []
	if not lines:
		return None
	net = flt(sum(line["amount"] for line in lines), 2)
	gst = flt(net * flt(settings.rent_gst_percent) / 100, 2)
	return frappe._dict(
		date=date, until=get_period_end(date, get_period_months(settings)), net=net, gst=gst, total=flt(net + gst, 2)
	)


@frappe.whitelist()
def preview_rent():
	"""Who would be charged next, when and how much. Charges nothing and changes nothing."""
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can see this."), frappe.PermissionError)
	settings = frappe.get_single("Consignor Settings")
	rows = []
	for name in frappe.get_all("Store Consignor", pluck="name", limit_page_length=0):
		consignor = frappe.get_doc("Store Consignor", name)
		charge = get_next_charge(consignor, settings)
		if is_missing_locations(consignor):
			rows.append(
				{"consignor": name, "consignor_name": consignor.brand_name or name, "date": "", "missing_locations": 1}
			)
		if charge:
			rows.append(
				{"consignor": name, "consignor_name": consignor.brand_name or name, "date": str(charge.date),
				 "net": charge.net, "gst": charge.gst, "total": charge.total,
				 "account_balance": flt(consignor.account_balance, 2)}
			)
	return sorted(rows, key=lambda row: (row["date"], row["consignor_name"]))


def validate_consignor_rent(doc):
	"""Store Consignor validate."""
	if (doc.rent_plan or STANDARD) == OWN and flt(doc.rent_monthly_amount) <= 0:
		frappe.throw(_("Enter the consignor's own Rent per Month, or choose No rent."))
	for space in doc.get("rented_spaces") or []:
		if flt(space.monthly_amount) < 0:
			frappe.throw(_("The rent for {0} can't be negative.").format(space.space))
		if space.from_date and space.to_date and getdate(space.to_date) < getdate(space.from_date):
			frappe.throw(_("{0}: the last day is before the first day.").format(space.space))
	if (
		doc.rent_next_date
		and getdate(doc.rent_next_date) < getdate(nowdate())
		and doc.has_value_changed("rent_next_date")
	):
		frappe.throw(_("Next Rent Date can't be in the past, because rent is never charged for a past period."))


def validate_rent_settings(settings):
	if not 1 <= cint(settings.rent_period_months) <= 12:
		frappe.throw(_("Months per Rent Charge must be from 1 to 12."))
	for field, label in (
		("rent_per_location", _("Rent per Location per Month")),
		("rent_trial_days", _("Days before Rent Starts")),
		("rent_gst_percent", _("GST on Rent (%)")),
	):
		if flt(settings.get(field)) < 0:
			frappe.throw(_("{0} can't be negative.").format(label))


def get_line_label(line):
	"""How a line of a charge reads on the portal, such as: Shelf, Main Street."""
	return ", ".join(part for part in (line.description, get_label(line.outlet) if line.outlet else None) if part)


def get_month_fees(consignor, start, end):
	"""Fees and reversals in a consignor's ledger in a month, as the lines of a monthly report."""
	return [
		{"posting_date": row.posting_date, "description": row.remarks, "amount": -flt(row.amount, 2)}
		for row in frappe.get_all(
			"Consignor Ledger Entry",
			filters={"consignor": consignor, "entry_type": "Fee", "posting_date": ["between", [start, end]]},
			fields=["posting_date", "remarks", "amount"],
			order_by="posting_date asc, creation asc",
			limit_page_length=0,
		)
	]


def get_carried_amount(consignor, before):
	"""What a consignor still owed from earlier months on a date: rent that was more than their sales."""
	entries = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "posting_date": ["<", before], "entry_type": ["in", MONEY_ENTRY_TYPES]},
		fields=["amount"],
		limit_page_length=0,
	)
	return max(-flt(sum(flt(row.amount) for row in entries), 2), 0)


def get_closing_balance(consignor, end):
	"""The consignor's account balance at the end of a period (issue #40).

	Money ledger entries through the last day of the period. That keeps a December report
	at the December closing figure even when later sales have changed today's balance.
	If the ledger has no money rows, fall back to today's account balance less later entries.
	Unlike "carried forward", this keeps the sign: a consignor who was paid and then had the
	sale returned ends the month below 0, and the report must show that negative balance.
	"""
	end = str(end)
	through = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "posting_date": ["<=", end], "entry_type": ["in", MONEY_ENTRY_TYPES]},
		fields=["amount"],
		limit_page_length=0,
	)
	any_money = through or frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "entry_type": ["in", MONEY_ENTRY_TYPES]},
		fields=["name"],
		limit_page_length=1,
	)
	if any_money:
		return flt(sum(flt(row.amount) for row in through), 2)
	balance = flt(frappe.db.get_value("Store Consignor", consignor, "account_balance"), 2)
	later = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"consignor": consignor, "posting_date": [">", end], "entry_type": ["in", MONEY_ENTRY_TYPES]},
		fields=["amount"],
		limit_page_length=0,
	)
	return flt(balance - sum(flt(row.amount) for row in later), 2)


def set_report_fees(report, fees, carried=0):
	"""Sales share, less rent, equals payout. What the sales can't cover is carried forward, not billed.

	The report's payment stays the consignor's share of the sales."""
	report.set("fees", [])
	for fee in fees:
		report.append("fees", fee)
	report.total_fees = flt(sum(fee["amount"] for fee in fees), 2)
	report.carried_from_before = flt(carried, 2)
	left = flt(flt(report.total_payment_to_consignor) - report.total_fees - report.carried_from_before, 2)
	report.total_after_fees = max(left, 0)
	report.carried_forward = max(-left, 0)
