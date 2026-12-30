# Copyright (c) 2026, Nardo and contributors
"""Clickable social and website links for applicant and consignor review screens."""

import re
from urllib.parse import quote

from frappe.utils import escape_html

HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{1,50}$")
URL_RE = re.compile(
	r"^https?://(?:(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}"
	r"|(?:[0-9]{1,3}\.){3}[0-9]{1,3})(?::[0-9]+)?(?:[/?#][^\s<>]*)?$",
	re.IGNORECASE,
)


def _strip_url(value):
	text = (value or "").strip()
	if text.startswith("@"):
		text = text[1:].strip()
	return text


def instagram_handle(value):
	text = _strip_url(value)
	if "instagram.com/" in text.lower():
		text = text.split("instagram.com/", 1)[1]
	text = text.split("?", 1)[0].split("#", 1)[0].strip("/")
	return text.split("/", 1)[0]


def instagram_url(value):
	handle = instagram_handle(value)
	return "https://instagram.com/" + quote(handle, safe="._") if handle else ""


def website_url(value):
	text = (value or "").strip()
	if not text:
		return ""
	if not text.lower().startswith(("http://", "https://")):
		text = "http://" + text
	return text


def _host_path(value, hosts):
	text = _strip_url(value)
	lower = text.lower()
	for host in hosts:
		marker = host + "/"
		if marker in lower:
			return text[lower.index(marker) + len(marker) :]
		if lower.rstrip("/") == host or lower.startswith(host + "?"):
			return ""
	return text


def facebook_url(value):
	text = _strip_url(value)
	if not text:
		return ""
	if "facebook.com/" in text.lower() or "fb.com/" in text.lower():
		url = website_url(text)
		return url if URL_RE.match(url) else ""
	path = text.strip("/")
	if not path or " " in path:
		return ""
	return "https://www.facebook.com/" + quote(path, safe="/._-")


def tiktok_handle(value):
	text = _host_path(value, ("tiktok.com", "www.tiktok.com", "vm.tiktok.com"))
	text = text.split("?", 1)[0].split("#", 1)[0].strip("/")
	if text.startswith("@"):
		text = text[1:]
	return text.split("/", 1)[0]


def tiktok_url(value):
	handle = tiktok_handle(value)
	if not handle or not HANDLE_RE.match(handle):
		return ""
	return "https://www.tiktok.com/@" + quote(handle, safe="._")


def etsy_url(value):
	text = _strip_url(value)
	if not text:
		return ""
	lower = text.lower()
	if "etsy.com/" in lower:
		url = website_url(text)
		return url if URL_RE.match(url) else ""
	shop = text.strip("/")
	if shop.lower().startswith("shop/"):
		shop = shop[5:]
	shop = shop.split("/", 1)[0]
	if not shop or not HANDLE_RE.match(shop):
		return ""
	return "https://www.etsy.com/shop/" + quote(shop, safe="._-")


def social_url(fieldname, value):
	return {
		"instagram": instagram_url,
		"website": website_url,
		"facebook": facebook_url,
		"tiktok": tiktok_url,
		"etsy": etsy_url,
	}.get(fieldname, website_url)(value)


def _anchor(url, label):
	if not url:
		return ""
	return '<a href="{0}" target="_blank" rel="noopener noreferrer">{1}</a>'.format(
		escape_html(url), escape_html(label)
	)


def instagram_link(value):
	url = instagram_url(value)
	handle = instagram_handle(value)
	return _anchor(url, "@" + handle if handle else "")


def website_link(value):
	return _anchor(website_url(value), (value or "").strip())


def facebook_link(value):
	url = facebook_url(value)
	return _anchor(url, (value or "").strip() or url)


def tiktok_link(value):
	url = tiktok_url(value)
	handle = tiktok_handle(value)
	return _anchor(url, "@" + handle if handle else "")


def etsy_link(value):
	url = etsy_url(value)
	return _anchor(url, (value or "").strip() or url)
