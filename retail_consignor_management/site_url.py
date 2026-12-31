# Copyright (c) 2026, Nardo and contributors
"""Public site URLs for emails and signing links.

frappe.utils.get_url() uses site_config host_name when it is set. Without it,
a request that arrived on an internal host such as crafted-test.localhost:8000
puts that unreachable address in the email. Prefer host_name, and do not let
the request Host header override it.
"""

import frappe
from frappe.utils import get_url


def public_base_url():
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
