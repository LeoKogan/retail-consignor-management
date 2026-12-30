# Copyright (c) 2026, Nardo and contributors
"""Clickable Instagram and website links for applicant review screens."""

from urllib.parse import quote

from frappe.utils import escape_html


def instagram_handle(value):
	text = (value or "").strip().lstrip("@")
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


def instagram_link(value):
	url = instagram_url(value)
	if not url:
		return ""
	handle = instagram_handle(value)
	return '<a href="{0}" target="_blank" rel="noopener noreferrer">@{1}</a>'.format(
		escape_html(url), escape_html(handle)
	)


def website_link(value):
	url = website_url(value)
	if not url:
		return ""
	return '<a href="{0}" target="_blank" rel="noopener noreferrer">{1}</a>'.format(
		escape_html(url), escape_html(value)
	)
