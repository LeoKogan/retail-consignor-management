# Copyright (c) 2026, Nardo and contributors
# Consignor Sales: Consignor Product Sale lines with the consignor's share.
# Share = the amount credited in the consignor ledger when the sale was made. Sales that were
# never posted there are shown with a share of 0, as in the monthly report.

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_first_day, getdate, today

from retail_consignor_management.permissions import is_consignor, is_staff
from retail_consignor_management.pos_integration import get_sale_remark

# Roles that may see every consignor. Anyone else is limited to their own Store Consignor.
ALL_CONSIGNOR_ROLES = {"System Manager", "Consignor Manager", "Store Manager", "Sales Associate"}


def get_allowed_consignor(user=None):
	"""None = may see all consignors; otherwise the only Store Consignor this user may see.
	Raises PermissionError when a non-staff user has no linked Store Consignor."""
	user = user or frappe.session.user
	if user == "Guest":
		frappe.throw(_("Please sign in to view consignor sales."), frappe.PermissionError)
	if user == "Administrator" or ALL_CONSIGNOR_ROLES.intersection(frappe.get_roles(user)):
		return None
	if not is_staff(user) and not is_consignor(user):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	consignor = frappe.db.get_value("Store Consignor", {"portal_user": user}, "name")
	if not consignor and frappe.db.exists("Store Consignor", user):
		consignor = user  # Store Consignor is named by email_id
	if not consignor:
		frappe.throw(_("No Store Consignor is linked to your login."), frappe.PermissionError)
	return consignor


def execute(filters=None):
	filters = frappe._dict(filters or {})
	from_date = getdate(filters.get("from_date") or get_first_day(today()))
	to_date = getdate(filters.get("to_date") or today())

	allowed = get_allowed_consignor()
	consignor = allowed if allowed else filters.get("consignor")  # server-side: ignore passed filter

	conditions = ["cps.sale_date between %(from_date)s and %(to_date)s"]
	values = {"from_date": from_date, "to_date": to_date}
	if consignor:
		conditions.append("cps.consignor_external_id = %(consignor)s")
		values["consignor"] = consignor
	if filters.get("outlet"):
		conditions.append("cps.outlet_external_id = %(outlet)s")
		values["outlet"] = filters.outlet
	if filters.get("product"):
		conditions.append("(cps.external_product_id = %(product)s or cps.external_product_id in"
			" (select name from `tabConsignor Product` where variant_of = %(product)s))")
		values["product"] = filters.product

	invoice = filters.get("invoice")  # one sale, opened from the ledger
	if invoice:
		conditions[0] = "cps.name = %(invoice)s"
		values["invoice"] = invoice
		# A sale from the old till has one record for each line of the receipt.
		sale = frappe.db.get_value(
			"Consignor Product Sale", invoice, ["sale_receipt_number", "sale_date", "outlet_external_id"], as_dict=True
		)
		if sale and sale.sale_receipt_number and sale.sale_date:
			conditions[0] = """cps.sale_receipt_number = %(receipt)s and cps.sale_date = %(receipt_date)s
				and ifnull(cps.outlet_external_id, '') = %(receipt_outlet)s"""
			values.update(
				receipt=sale.sale_receipt_number, receipt_date=sale.sale_date, receipt_outlet=sale.outlet_external_id or ""
			)
	rows = frappe.db.sql(
		f"""
		select cps.sale_date, cps.sku, cps.product_name, cps.quantity, cps.unit_price,
			cps.outlet_external_id as outlet, cps.outlet_name, cps.consignor_external_id as consignor,
			cps.sale_receipt_number as invoice_number, cps.name as sale_record,
			coalesce(linked.name, same_sku.name) as product,
			coalesce(linked.email_id, same_sku.email_id) as product_owner,
			ifnull(sc.consignor_rate, 0) as consignor_rate
		from `tabConsignor Product Sale` cps
		left join `tabStore Consignor` sc on sc.name = cps.consignor_external_id
		left join `tabConsignor Product` linked on linked.name = cps.external_product_id
		left join `tabConsignor Product` same_sku on same_sku.name = cps.sku
			and same_sku.email_id = cps.consignor_external_id
		where {" and ".join(conditions)}
		order by cps.sale_date, cps.sku
		""",
		values,
		as_dict=True,
	)

	# Submitted ERPNext sales of Items linked to consignor products. Closing the till merges
	# POS Invoices into a consolidated Sales Invoice, so that one is left out: the POS Invoices
	# are there from the moment of sale and keep their own date.
	if invoice:
		# Any date, and cancelled ones too: the ledger keeps both the sale and its cancellation.
		inv_conditions = ["si.docstatus in (1, 2)", "si.name = %(invoice)s"]
	else:
		inv_conditions = ["si.docstatus = 1", "si.posting_date between %(from_date)s and %(to_date)s"]
	if consignor:
		inv_conditions.append("cp.email_id = %(consignor)s")
	if filters.get("outlet"):
		inv_conditions.append("sii.warehouse = %(outlet)s")
	if filters.get("product"):
		inv_conditions.append("%(product)s in (cp.name, cp.variant_of)")
	invoice_rows = []
	sales_invoice_only = " and ifnull(si.is_consolidated, 0) = 0"
	if frappe.get_meta("Sales Invoice").has_field("is_backfilled_sale"):
		# Past sales copied from another system are listed above, as Consignor Product Sales.
		sales_invoice_only += " and ifnull(si.is_backfilled_sale, 0) = 0"
	for doctype, extra in (("POS Invoice", ""), ("Sales Invoice", sales_invoice_only)):
		invoice_rows += frappe.db.sql(
			f"""
			select si.posting_date as sale_date, si.docstatus, cp.product_sku as sku, cp.product_name,
				sii.qty as quantity, sii.net_rate as unit_price,
				sii.warehouse as outlet, cp.email_id as consignor,
				si.name as invoice, si.name as invoice_number, sii.item_code,
				'{doctype}' as sale_doctype, si.name as sale_record, cp.name as product, cp.email_id as product_owner,
				coalesce(nullif(cp.consignor_rate, 0), nullif(main.consignor_rate, 0), sc.consignor_rate, 0)
					as consignor_rate
			from `tab{doctype} Item` sii
			join `tab{doctype}` si on si.name = sii.parent
			join `tabConsignor Product` cp on cp.item = sii.item_code
			left join `tabConsignor Product` main on main.name = cp.variant_of
			left join `tabStore Consignor` sc on sc.name = cp.email_id
			where {" and ".join(inv_conditions)}{extra}
			order by si.posting_date, si.name, sii.idx
			""",
			values,
			as_dict=True,
		)
	add_recorded_shares(invoice_rows)
	add_imported_shares(rows)
	rows = sorted(list(rows) + list(invoice_rows), key=lambda r: (str(r.sale_date), str(r.sku or "")))

	data = []
	for r in rows:
		amount = flt(r.quantity) * flt(r.unit_price)
		r.retail_amount = flt(amount, 2)
		if r.consignor_share is None:
			# Not in the ledger: shown, but with no share, as in the monthly report.
			r.consignor_share = 0
		elif not r.consignor_rate and amount:
			# Entries made before the rate was recorded on them
			r.consignor_rate = flt(r.consignor_share / amount * 100, 1)
		r.store_discount = get_store_discount(r)
		r.store_share = flt(r.retail_amount - flt(r.consignor_share), 2)
		data.append(r)

	columns = [
		{"label": _("Date"), "fieldname": "sale_date", "fieldtype": "Date", "width": 100},
		{"label": _("Invoice Number"), "fieldname": "invoice_number", "fieldtype": "Data", "width": 150},
		{"label": _("SKU"), "fieldname": "sku", "fieldtype": "Data", "width": 130},
		{"label": _("Product"), "fieldname": "product_name", "fieldtype": "Data", "width": 220},
		{"label": _("Qty"), "fieldname": "quantity", "fieldtype": "Int", "width": 60},
		{"label": _("Retail Amount"), "fieldname": "retail_amount", "fieldtype": "Currency", "width": 120},
		{"label": _("Consignor %"), "fieldname": "consignor_rate", "fieldtype": "Percent", "width": 100},
		{"label": _("Consignor Share"), "fieldname": "consignor_share", "fieldtype": "Currency", "width": 130},
		{"label": _("Discount Paid by Store"), "fieldname": "store_discount", "fieldtype": "Currency", "width": 160},
		{"label": _("Store"), "fieldname": "outlet", "fieldtype": "Data", "width": 110},
	]
	if not allowed:
		columns.insert(1, {"label": _("Consignor"), "fieldname": "consignor", "fieldtype": "Link", "options": "Store Consignor", "width": 200})

	labels, amounts = sales_over_time(data, from_date, to_date)
	chart = {
		"data": {"labels": labels, "datasets": [{"name": _("Retail Amount"), "values": amounts}]},
		"type": "line",
	}
	totals = get_totals(data)
	summary = [
		{"label": _("Qty"), "value": totals["quantity"], "datatype": "Int"},
		{"label": _("Retail Amount"), "value": totals["retail_amount"], "datatype": "Currency"},
		{"label": _("Consignor Share"), "value": totals["consignor_share"], "datatype": "Currency"},
	]
	return columns, data, None, chart, summary


def get_store_discount(row):
	"""The discount that didn't lower the consignor's share, so the share is more than the rate of the sale."""
	rate = flt(row.consignor_rate)
	if row.get("sale_doctype") not in ("POS Invoice", "Sales Invoice") or not rate:
		return 0
	discount = flt(flt(row.consignor_share) * 100 / rate - flt(row.retail_amount), 2)
	# The share is rounded to a cent, so a cent or two is no discount.
	return discount if abs(discount) * rate / 100 > 0.01 and discount * flt(row.quantity) > 0 else 0


def base_remark(remarks):
	"""The invoice-line reference of a remark, without a note added after it."""
	return (remarks or "").split(" | ", 1)[0]


def add_recorded_shares(rows):
	"""Use the share and rate recorded at the time of sale, so a later rate change leaves past sales alone."""
	from retail_consignor_management.ledger_sales import CANCELLED, split_remark

	invoices = list({r.invoice for r in rows})
	if not invoices:
		return
	recorded = {}
	children = {}
	for doctype in ("POS Invoice", "Sales Invoice"):
		for line in frappe.get_all(
			doctype + " Item",
			filters={"parent": ["in", invoices], "parenttype": doctype},
			fields=["name", "parent"],
			limit_page_length=0,
		):
			children[line.name] = line.parent
	for entry in frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"entry_type": ["in", ["Sale", "Sale Return"]],
			"reference_doctype": ["in", ["POS Invoice", "Sales Invoice", "POS Invoice Item", "Sales Invoice Item"]],
			"reference_name": ["in", invoices + list(children)],
		},
		fields=["reference_doctype", "reference_name", "consignor", "remarks", "amount", "consignor_rate"],
		order_by="creation asc",
		limit_page_length=0,
	):
		invoice = children.get(entry.reference_name) if entry.reference_doctype.endswith(" Item") else entry.reference_name
		if invoice:
			recorded.setdefault((invoice, entry.consignor), []).append(entry)
	for row in rows:
		entries = recorded.get((row.invoice, row.consignor)) or []
		# The remark that pos_integration writes for each invoice line
		remark = get_sale_remark(row.item_code, flt(row.quantity))
		entry = next((e for e in entries if base_remark(e.remarks) == remark), None)
		if entry is None and row.get("docstatus") == 2:
			entry = next((e for e in entries if base_remark(e.remarks) == CANCELLED + remark), None)
		if entry is None:
			# Same item, written with another quantity format
			for candidate in entries:
				_cancelled, code, _qty = split_remark(candidate.remarks)
				if code == row.item_code:
					entry = candidate
					break
		if entry is not None:
			entries.remove(entry)
			row.consignor_share, row.consignor_rate = flt(entry.amount, 2), flt(entry.consignor_rate)


def add_imported_shares(rows):
	"""Past sales imported from External POS: the share and rate of their Consignor Product Sale ledger entry."""
	names = list({r.sale_record for r in rows if r.get("sale_record")})
	if not names:
		return
	recorded = {}
	for entry in frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"entry_type": ["in", ["Sale", "Sale Return"]],
			"reference_doctype": "Consignor Product Sale",
			"reference_name": ["in", names],
		},
		fields=["reference_name", "consignor", "amount", "consignor_rate"],
		order_by="creation asc",
		limit_page_length=0,
	):
		recorded.setdefault(entry.reference_name, []).append(entry)
	for row in rows:
		entries = recorded.get(row.sale_record)
		if not entries:
			continue
		same = [e for e in entries if e.consignor == row.consignor]
		entry = same[0] if same else entries[0]
		entries.remove(entry)
		row.consignor_share, row.consignor_rate = flt(entry.amount, 2), flt(entry.consignor_rate)


def get_totals(data):
	return {
		"quantity": sum(int(flt(r.quantity)) for r in data),
		"retail_amount": flt(sum(r.retail_amount for r in data), 2),
		"consignor_share": flt(sum(r.consignor_share for r in data), 2),
		"store_share": flt(sum(flt(r.retail_amount) - flt(r.consignor_share) for r in data), 2),
	}


# Longer date ranges are drawn by month instead of by day.
MAX_DAILY_POINTS = 92


def sales_over_time(data, from_date, to_date):
	"""Retail amount for every day or month in the range. Periods without sales are zero, not left out."""
	from_date, to_date = getdate(from_date), getdate(to_date)
	length = 10 if (to_date - from_date).days < MAX_DAILY_POINTS else 7
	amounts, day = {}, from_date
	while day <= to_date:
		amounts[str(day)[:length]] = 0
		day = getdate(add_days(day, 1))
	for row in data:
		period = str(row.sale_date)[:length]
		amounts[period] = flt(amounts.get(period, 0) + row.retail_amount, 2)
	return list(amounts), list(amounts.values())
