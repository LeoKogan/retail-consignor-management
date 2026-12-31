"""Consignor product checks that replace the consignor parts of the old Product-Health-Monitor
and Audit-Consignor-Supply-Price scripts. Report only: nothing is changed.

* Consignor rate: a product whose own Consignor Rate differs from its consignor's Consignor(%),
  a consignor with no rate, and an approved product with no price.
* Brand: a consigned product whose Brand differs from its consignor's brand.
* Disabled consignors: products of consignors who are not "Enabled for Reports" that are still
  active or still have stock. The old script could deactivate them and zero their stock in the
  External POS; here they are only listed, for a manager to decide.
* SKU prefix: a consigned product whose SKU does not start with its consignor's prefix, or is not
  in the format XXX-YYY-0001 or XXX-SUPPLIERSKU in capitals. A warning only.

Why there is no supply price check any more: in the External POS the consignor's payout came from
the product's supply price, which had to be kept equal to price x consignor %. In ERPNext the
consignor's share is worked out on each sale from the consignor rate itself, so there is no
supply price to drift. What can still drift is a product rate that differs from the consignor's
rate, which the rate check lists.

The weekly email is off until it is turned on in Consignor Settings.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint, flt

SETTINGS = "Consignor Settings"
REPORT = "Consignor Product Health"
SKU_NUMBERED = re.compile(r"^[A-Z0-9]{2,4}-[A-Z0-9]{2,6}-\d{4}$")
SKU_SUPPLIER = re.compile(r"^[A-Z0-9]{2,4}-[A-Z0-9][A-Z0-9.\-]*$")


def sku_problem(sku, prefix=None):
	sku = (sku or "").strip()
	if not sku:
		return "SKU is empty"
	if sku != sku.upper():
		return "SKU is not in capital letters"
	if not (SKU_NUMBERED.match(sku) or SKU_SUPPLIER.match(sku)):
		return "SKU is not XXX-YYY-0001 or XXX-SUPPLIERSKU"
	prefix = (prefix or "").strip().upper()
	if prefix and sku.split("-", 1)[0] != prefix:
		return f"SKU does not start with the consignor prefix {prefix}"
	return None


def _products():
	return frappe.get_all(
		"Consignor Product",
		filters={"has_variants": 0},
		fields=[
			"name", "product_name", "product_sku", "email_id", "brand", "consignor_rate", "variant_of",
			"product_sell_price", "sale_price", "approval_status", "active", "qty_on_hand", "item",
		],
		limit_page_length=0,
	)


def _consignors():
	return {
		c.name: c
		for c in frappe.get_all(
			"Store Consignor",
			fields=["name", "brand_name", "prefix", "consignor_rate", "enabled", "consignor_category", "consignor_status"],
			limit_page_length=0,
		)
	}


def _item_stock(products):
	items = {p.item: p.name for p in products if p.item}
	stock = {}
	if items:
		for b in frappe.get_all(
			"Bin", filters={"item_code": ["in", list(items)]}, fields=["item_code", "actual_qty"], limit_page_length=0
		):
			stock[items[b.item_code]] = stock.get(items[b.item_code], 0) + flt(b.actual_qty)
	return stock


def _row(check, product, consignor, detail):
	return frappe._dict(
		check=check,
		product=product.name if product else None,
		product_name=product.product_name if product else None,
		sku=(product.product_sku or product.name) if product else None,
		consignor=consignor.name if consignor else (product.email_id if product else None),
		consignor_name=(consignor.brand_name if consignor else None),
		detail=detail,
	)


ALL_CHECKS = {"rate", "brand", "disabled", "sku"}


def find_issues(checks=None):
	# None means the caller did not choose: run every check. An empty set means none.
	checks = set(ALL_CHECKS) if checks is None else set(checks)
	if not checks:
		return []
	products = _products()
	consignors = _consignors()
	stock = _item_stock(products)
	issues = []

	if "rate" in checks:
		for c in consignors.values():
			if cint(c.enabled) and flt(c.consignor_rate) <= 0:
				issues.append(_row("Consignor rate missing", None, c, "Consignor(%) is 0"))

	for p in products:
		c = consignors.get(p.email_id)
		held = stock.get(p.name, flt(p.qty_on_hand))
		disabled_consignor = c is not None and not cint(c.enabled)
		wholesale = c is not None and "wholesale" in (c.consignor_category or "").lower()

		if "disabled" in checks and disabled_consignor and not wholesale:
			if cint(p.active) or held > 0:
				issues.append(
					_row(
						"Disabled consignor product",
						p,
						c,
						f"{'active' if cint(p.active) else 'inactive'}, {held:g} in stock"
						+ (f", status {c.consignor_status}" if c.consignor_status else ""),
					)
				)
			continue  # the other checks are for consignors who are selling

		if "rate" in checks and c is not None:
			own = flt(p.consignor_rate)
			theirs = flt(c.consignor_rate)
			if own > 0 and theirs > 0 and abs(own - theirs) > 0.001:
				issues.append(_row("Product rate differs", p, c, f"product {own:g}%, consignor {theirs:g}%"))
			if p.approval_status == "Approved" and flt(p.product_sell_price) <= 0 and flt(p.sale_price) <= 0:
				issues.append(_row("No price", p, c, "approved product has no price"))

		if "brand" in checks and c is not None and p.brand and c.brand_name and p.brand != c.brand_name:
			issues.append(_row("Brand differs", p, c, f"product brand {p.brand}, consignor brand {c.brand_name}"))

		if "sku" in checks:
			problem = sku_problem(p.product_sku or p.name, c.prefix if c else None)
			if problem:
				issues.append(_row("SKU format (warning)", p, c, problem))
	return issues


def enabled_checks(settings):
	checks = set()
	for field, check in (
		("consignor_check_rate", "rate"),
		("consignor_check_brand", "brand"),
		("consignor_check_disabled", "disabled"),
		("consignor_check_sku", "sku"),
	):
		# A site that has not saved the settings yet has no value: the check is on by default.
		if settings.get(field) in (None, "") or cint(settings.get(field)):
			checks.add(check)
	return checks


def render_html(issues, limit=300):
	from frappe.utils import escape_html

	if not issues:
		return "<p>No consignor product issues found.</p>"
	counts = {}
	for i in issues:
		counts[i.check] = counts.get(i.check, 0) + 1
	parts = ["<p>" + ", ".join(f"{escape_html(k)}: {v}" for k, v in counts.items()) + "</p>"]
	parts.append("<table border='1' cellpadding='4' style='border-collapse:collapse'>")
	parts.append("<tr><th>Check</th><th>Consignor</th><th>SKU</th><th>Product</th><th>Detail</th></tr>")
	for i in issues[:limit]:
		parts.append(
			"<tr>"
			+ "".join(
				f"<td>{escape_html(str(i.get(f) or ''))}</td>"
				for f in ("check", "consignor_name", "sku", "product_name", "detail")
			)
			+ "</tr>"
		)
	parts.append("</table>")
	if len(issues) > limit:
		parts.append(f"<p>and {len(issues) - limit} more in the Consignor Product Health report.</p>")
	return "".join(parts)


def parse_recipients(text):
	found = []
	for part in str(text or "").replace(";", ",").replace("\n", ",").split(","):
		part = part.strip()
		if part and "@" in part and part not in found:
			found.append(part)
	return found


def run_hourly():
	"""Scheduled hourly. Sends once a week, on the day and hour set in Consignor Settings, if turned on."""
	settings = frappe.get_cached_doc(SETTINGS)
	if not cint(settings.get("consignor_health_email_enabled")):
		return False
	now = frappe.utils.now_datetime()
	weekday = settings.get("consignor_health_weekday") or "Monday"
	hour = cint(settings.get("consignor_health_hour") if settings.get("consignor_health_hour") not in (None, "") else 6)
	if now.strftime("%A") != weekday or now.hour != hour:
		return False
	recipients = parse_recipients(settings.get("consignor_health_recipients"))
	if not recipients:
		return False
	try:
		issues = find_issues(enabled_checks(settings))
		frappe.sendmail(
			recipients=recipients,
			subject=f"{now:%Y/%m/%d} Consignor Product Health ({len(issues)} issues)",
			message=render_html(issues)
			+ f"<p><a href='{frappe.utils.get_url()}/desk/query-report/{REPORT.replace(' ', '%20')}'>{REPORT}</a></p>",
		)
		return True
	except Exception:
		frappe.log_error(title="Consignor product health report failed", message=frappe.get_traceback())
		return False
