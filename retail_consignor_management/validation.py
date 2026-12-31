"""Shared Canadian contact and payment validation for consignors and applicants."""

import re

from frappe import _
from frappe.utils import escape_html

PROVINCES = (
	"Alberta",
	"British Columbia",
	"Manitoba",
	"New Brunswick",
	"Newfoundland and Labrador",
	"Northwest Territories",
	"Nova Scotia",
	"Nunavut",
	"Ontario",
	"Prince Edward Island",
	"Quebec",
	"Saskatchewan",
	"Yukon",
)

PROVINCE_CODES = dict(zip(("AB", "BC", "MB", "NB", "NL", "NT", "NS", "NU", "ON", "PE", "QC", "SK", "YT"), PROVINCES))
PROVINCE_NAMES = {name.lower(): name for name in PROVINCES} | {
	"québec": "Quebec", "newfoundland": "Newfoundland and Labrador", "pei": "Prince Edward Island",
}


def normalize_province(value):
	"""AB, Ab. or alberta become Alberta. Anything unknown stays as it is."""
	text = (value or "").strip()
	return PROVINCE_CODES.get(text.replace(".", "").upper()) or PROVINCE_NAMES.get(text.lower()) or value


EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-zA-Z]{2,}$")


def normalize_phone(value):
	sanitized = re.sub(r"[\s().\-]", "", str(value or ""))
	if sanitized.startswith("+1"):
		sanitized = sanitized[2:]
	elif len(sanitized) == 11 and sanitized.startswith("1"):
		sanitized = sanitized[1:]
	if not re.fullmatch(r"[0-9]{10}", sanitized):
		return None
	return f"+1-{sanitized[:3]}-{sanitized[3:6]}-{sanitized[6:]}"


def payment_errors(doc, is_checked=lambda *fields: True):
	errors = []
	method = doc.get("payment_method")
	if method == "e-transfer" and is_checked("payment_method", "e_transfer_email"):
		email = (doc.get("e_transfer_email") or "").strip()
		if not email:
			errors.append(_("E-transfer email is required for e-transfer payments."))
		elif not EMAIL_RE.fullmatch(email):
			errors.append(_("E-transfer email '{0}' is not a valid email address.").format(escape_html(email)))
		else:
			doc.e_transfer_email = email
	elif method == "EFT":
		checks = (
			("bank_institution_number", r"[0-9]{3}", _("Bank Institution Number must be exactly 3 digits.")),
			("bank_transit_number", r"[0-9]{5}", _("Bank Transit Number must be exactly 5 digits.")),
			("bank_account_number", r"[0-9]{7,12}", _("Bank Account Number must be 7-12 digits.")),
		)
		for fieldname, pattern, message in checks:
			if not is_checked("payment_method", fieldname):
				continue
			value = str(doc.get(fieldname) or "").strip()
			if not re.fullmatch(pattern, value):
				errors.append(message)
			else:
				doc.set(fieldname, value)
	return errors


def collect_errors(doc, is_checked=lambda *fields: True):
	"""Validate and normalize a document, returning every error found.

	is_checked(fieldname, ...) says whether a problem in those fields counts.
	"""
	errors = []

	phone = normalize_phone(doc.get("phone_number"))
	if not is_checked("phone_number"):
		pass
	elif not (doc.get("phone_number") or "").strip():
		errors.append(_("Phone number cannot be empty."))
	elif not phone:
		errors.append(_("Phone number should contain exactly 10 digits (e.g., 403-555-1234)."))
	else:
		doc.phone_number = phone

	if doc.get("doctype") == "Store Consignor":
		mobile = (doc.get("mobile_number") or "").strip()
		if mobile and is_checked("mobile_number"):
			normalized = normalize_phone(mobile)
			if not normalized:
				errors.append(_("Mobile number should contain exactly 10 digits."))
			else:
				doc.mobile_number = normalized
		elif phone and not mobile:
			doc.mobile_number = phone

	email = (doc.get("email_id") or "").strip()
	if is_checked("email_id"):
		if not email:
			if doc.get("doctype") == "Consignor Applicant":
				errors.append(_("Email address cannot be empty."))
		elif not EMAIL_RE.fullmatch(email):
			errors.append(_("Email '{0}' is not a valid email address.").format(escape_html(email)))
		else:
			doc.email_id = email

	postal = (doc.get("postal_code") or "").upper().replace(" ", "")
	if not is_checked("postal_code"):
		pass
	elif not postal:
		errors.append(_("Postal code cannot be empty."))
	elif not re.fullmatch(r"[A-Z][0-9][A-Z][0-9][A-Z][0-9]", postal):
		errors.append(_("Postal code should be in the format A1A 1A1."))
	else:
		doc.postal_code = f"{postal[:3]} {postal[3:]}"

	province = doc.get("province")
	if is_checked("province"):
		if not (province or "").strip() and doc.get("doctype") == "Consignor Applicant":
			errors.append(_("Province cannot be empty."))
		elif province and province not in PROVINCES:
			errors.append(_("Select a valid Canadian province or territory."))

	instagram = (doc.get("instagram") or "").strip()
	if instagram and is_checked("instagram") and not re.fullmatch(r"@?[a-zA-Z0-9._]+", instagram):
		errors.append(
			_("Instagram handle '{0}' cannot contain special characters.").format(escape_html(instagram))
		)

	website = (doc.get("website") or "").strip()
	if website and is_checked("website"):
		if not re.match(r"^https?://", website, re.IGNORECASE):
			website = "http://" + website
		pattern = (
			r"^https?://(?:(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}"
			r"|(?:[0-9]{1,3}\.){3}[0-9]{1,3})(?::[0-9]+)?(?:[/?#][^\s<>]*)?$"
		)
		if not re.match(pattern, website, re.IGNORECASE):
			errors.append(_("Website URL '{0}' is not in the correct format.").format(escape_html(website)))
		else:
			doc.website = website

	from retail_consignor_management.applicant_links import social_url

	for fieldname, label in (("etsy", _("Etsy")), ("facebook", _("Facebook")), ("tiktok", _("TikTok"))):
		raw = (doc.get(fieldname) or "").strip()
		if not raw or not is_checked(fieldname):
			continue
		url = social_url(fieldname, raw)
		if not url:
			errors.append(_("{0} '{1}' is not a valid handle or URL.").format(label, escape_html(raw)))
		else:
			doc.set(fieldname, url) if hasattr(doc, "set") else doc.__setitem__(fieldname, url)

	if doc.get("gst") == "yes" and is_checked("gst", "gst_number"):
		gst = (doc.get("gst_number") or "").upper().replace(" ", "")
		if not gst:
			errors.append(_("GST/HST Business Number is required when you collect GST."))
		elif not re.fullmatch(r"[0-9]{9}RT[0-9]{4}", gst):
			errors.append(_("GST/HST Business Number should be in format: 123456789 RT0001"))
		else:
			doc.gst_number = f"{gst[:9]} {gst[9:]}"

	if doc.get("doctype") == "Consignor Applicant":
		required = (
			("brand_name", _("Brand name cannot be empty.")),
			("first_name", _("First name cannot be empty.")),
			("last_name", _("Last name cannot be empty.")),
			("brand_description", _("Product / brand description cannot be empty.")),
			("address", _("Address cannot be empty.")),
			("city", _("City/Town cannot be empty.")),
			("company_name", _("Company name cannot be empty.")),
			("gst", _("Collect GST cannot be empty.")),
			("payment_method", _("Payment method cannot be empty.")),
		)
		for fieldname, message in required:
			if is_checked(fieldname) and not str(doc.get(fieldname) or "").strip():
				errors.append(message)
		checker = getattr(doc, "is_new", None)
		new = checker() if callable(checker) else True
		if new and is_checked("location_choices", "locations") and not (
			doc.get("locations") or str(doc.get("location_choices") or "").strip()
		):
			errors.append(_("Choose at least one store."))

	errors.extend(payment_errors(doc, is_checked))
	return errors


def validate_document(doc):
	import frappe

	if doc.get("doctype") == "Store Consignor" and not doc.is_new():
		# Details copied from an older system may not pass. They only have to when someone changes them.
		errors = collect_errors(doc, lambda *fields: any(doc.has_value_changed(field) for field in fields))
	else:
		errors = collect_errors(doc)
	if errors:
		frappe.throw("<br>".join(errors), title=_("Validation Error"))
