# Copyright (c) 2026, Nardo and contributors
"""Branded welcome email for new consignor portal users."""

import hashlib

import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime

from retail_consignor_management.site_url import public_url

BRAND = "Crafted Goods"


def welcome_subject():
	return _("Welcome to {0}").format(BRAND)


def password_setup_link(user):
	"""Create a reset key and return a public password link. Does not email by itself."""
	key = frappe.generate_hash()
	user.db_set("reset_password_key", hashlib.sha256(key.encode()).hexdigest())
	user.db_set("last_reset_password_key_generated_on", now_datetime())
	return public_url("/update-password?key=" + key)


def send_portal_welcome(user):
	"""Email a Crafted Goods welcome with a password link on the public site URL."""
	if not user or not user.get("email"):
		return False
	link = password_setup_link(user)
	site = public_url()
	first = escape_html(user.get("first_name") or user.get("last_name") or "there")
	message = (
		"<p>Welcome to {brand}</p>"
		"<p>Hi {first}, an account has been created for you at {site}. "
		"Before you can log in, you'll need to set your password.</p>"
		"<p>Your login ID is: {email}</p>"
		'<p><a href="{link}">Complete registration</a></p>'
		"<p>Or copy and paste: {link}</p>"
		"<p>If you weren't expecting this account, you can safely ignore this email.</p>"
	).format(
		brand=BRAND,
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


def brand_website_name():
	"""Use Crafted Goods as the website app name when it is still Frappe or empty."""
	for doctype in ("Website Settings", "System Settings"):
		try:
			current = frappe.db.get_single_value(doctype, "app_name")
		except Exception:
			continue
		if not current or str(current).strip() in ("Frappe", "ERPNext"):
			frappe.db.set_single_value(doctype, "app_name", BRAND, update_modified=False)
