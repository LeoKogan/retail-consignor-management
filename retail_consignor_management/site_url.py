# Copyright (c) 2026, Nardo and contributors
"""Public site URLs for emails and signing links.

frappe.utils.get_url() uses site_config host_name when it is set. Without it,
a request that arrived on an internal host
puts that unreachable address in the email. Prefer host_name, and do not let
the request Host header override it.
"""

import frappe
from frappe.utils import get_url


def public_base_url():
	configured = ""
	db = getattr(frappe, "db", None)
	if db is not None:
		try:
			configured = db.get_single_value("Consignor Settings", "public_portal_url") or ""
		except Exception:
			# The DocType may not exist yet while the app is being installed.
			configured = ""
	if configured and str(configured).strip():
		configured = str(configured).strip().rstrip("/")
		if not configured.startswith(("http://", "https://")):
			configured = "https://" + configured
		return configured
	local = getattr(frappe, "local", None)
	conf = getattr(local, "conf", None) or getattr(frappe, "conf", None) or {}
	host = (conf.get("host_name") if hasattr(conf, "get") else None) or (
		conf.get("hostname") if hasattr(conf, "get") else None
	)
	if host:
		host = str(host).rstrip("/")
		if not host.startswith(("http://", "https://")):
			host = "https://" + host
		return host
	try:
		return get_url(allow_header_override=False).rstrip("/")
	except TypeError:
		return get_url().rstrip("/")


def public_url(path=""):
	base = public_base_url()
	if not path:
		return base
	if path.startswith(("http://", "https://")):
		return path
	if not path.startswith("/"):
		path = "/" + path
	return base + path
