# Copyright (c) 2026, Nardo and contributors
"""Branded welcome email for new consignor portal users."""

import hashlib

import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime

from retail_consignor_management.site_url import public_url

def welcome_subject():
	from retail_consignor_management.branding import brand_names

	brand = brand_names()[0]
	return _("Welcome to {0}").format(brand) if brand else _("Welcome to the Consignor Portal")


def password_setup_link(user):
	"""Create a reset key and return a public password link. Does not email by itself."""
	key = frappe.generate_hash()
	user.db_set("reset_password_key", hashlib.sha256(key.encode()).hexdigest())
	user.db_set("last_reset_password_key_generated_on", now_datetime())
	return public_url("/update-password?key=" + key)


def send_portal_welcome(user):
	"""Email a branded welcome with a password link on the public site URL."""
	if not user or not user.get("email"):
		return False
	from retail_consignor_management.branding import brand_names

	brand = brand_names()[0]
	link = password_setup_link(user)
	site = public_url()
	first = escape_html(user.get("first_name") or user.get("last_name") or "there")
	message = (
		"{welcome}"
		"<p>Hi {first}, an account has been created for you at {site}. "
		"Before you can log in, you'll need to set your password.</p>"
		"<p>Your login ID is: {email}</p>"
		'<p><a href="{link}">Complete registration</a></p>'
		"<p>Or copy and paste: {link}</p>"
		"<p>If you weren't expecting this account, you can safely ignore this email.</p>"
	).format(
		welcome=("<p>Welcome to {0}</p>".format(escape_html(brand)) if brand
		         else "<p>Welcome to the Consignor Portal</p>"),
		first=first,
		site=escape_html(site),
		email=escape_html(user.email),
		link=escape_html(link),
	)
	queued = frappe.sendmail(
		recipients=[user.email],
		subject=welcome_subject(),
		message=message,
		reference_doctype="User",
		reference_name=user.name,
	)
	return bool(queued)


def _flag_on(value):
	return str(value or "0").strip() not in ("", "0", "None", "none")


def brand_email_footer():
	"""Replace the standard Sent via ERPNext footer with this site's branding, unless staff set their own.

	Frappe appends every app's default_mail_footer, so adding another hook would still leave
	ERPNext's line. Disabling the standard footer and setting email_footer_address is the
	site-wide switch Frappe provides. get_footer() reads the DefaultValue row, not only the
	System Settings single, so both are kept in sync. A custom footer already saved by staff
	is left alone.
	"""
	from retail_consignor_management.branding import get_branding

	footer = get_branding()["footer"]
	previous = str(frappe.db.get_single_value("Consignor Settings", "brand_last_footer") or "").strip()
	try:
		disabled = frappe.db.get_single_value("System Settings", "disable_standard_email_footer")
		current = frappe.db.get_single_value("System Settings", "email_footer_address")
		if not current and hasattr(frappe.db, "get_default"):
			current = frappe.db.get_default("email_footer_address")
	except Exception:
		return
	custom = (current or "").strip()
	generated = bool(custom) and custom in (footer, previous)
	if custom and not generated and "Sent via" not in custom and "ERPNext" not in custom:
		return
	if not footer:
		if generated:
			frappe.db.set_single_value("System Settings", "email_footer_address", "", update_modified=False)
			frappe.db.set_single_value("System Settings", "disable_standard_email_footer", 0, update_modified=False)
			if hasattr(frappe.db, "set_default"):
				frappe.db.set_default("email_footer_address", "")
				frappe.db.set_default("disable_standard_email_footer", 0)
			frappe.db.set_single_value("Consignor Settings", "brand_last_footer", "", update_modified=False)
		return
	if not _flag_on(disabled):
		frappe.db.set_single_value("System Settings", "disable_standard_email_footer", 1, update_modified=False)
	# Email rendering uses tabDefaultValue. set_single_value does not update that row.
	if hasattr(frappe.db, "set_default"):
		frappe.db.set_default("disable_standard_email_footer", 1)
	if not custom or custom != footer:
		frappe.db.set_single_value("System Settings", "email_footer_address", footer, update_modified=False)
		if hasattr(frappe.db, "set_default"):
			frappe.db.set_default("email_footer_address", footer)
	if previous != footer:
		frappe.db.set_single_value("Consignor Settings", "brand_last_footer", footer, update_modified=False)


def brand_website_name():
	"""Use this site's brand as the website app name when it is still Frappe, empty or the previous brand."""
	brand = str(frappe.db.get_single_value("Consignor Settings", "site_brand_name") or "").strip()
	if not brand:
		return
	previous = str(frappe.db.get_single_value("Consignor Settings", "brand_last_website_name") or "").strip()
	for doctype in ("Website Settings", "System Settings"):
		try:
			current = frappe.db.get_single_value(doctype, "app_name")
		except Exception:
			continue
		value = str(current or "").strip()
		if not value or value in ("Frappe", "ERPNext") or (previous and value == previous and value != brand):
			frappe.db.set_single_value(doctype, "app_name", brand, update_modified=False)
	if previous != brand:
		frappe.db.set_single_value("Consignor Settings", "brand_last_website_name", brand, update_modified=False)
