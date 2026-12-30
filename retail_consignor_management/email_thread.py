# Copyright (c) 2026, Nardo and contributors
"""The emails logged on a Store Consignor, for the consignor's portal profile."""

import html
import re
from email.utils import getaddresses

import frappe

MAX_EMAILS = 50


def get_email_thread(consignor, consignor_email=None):
	"""Return the newest emails first.

	Pass consignor_email when the consignor is reading. They then only get emails
	they sent or received, not emails between staff that are filed on their record.
	Comments and notes are separate documents and are never included.
	"""
	linked = frappe.get_all(
		"Communication Link",
		filters={"link_doctype": "Store Consignor", "link_name": consignor, "parenttype": "Communication"},
		pluck="parent",
	)
	emails = frappe.get_all(
		"Communication",
		filters={"communication_medium": "Email"},
		or_filters=[
			["Communication", "name", "in", linked or [""]],
			["Communication", "reference_name", "=", consignor],
		],
		fields=[
			"name", "reference_doctype", "subject", "content", "sender", "sender_full_name", "recipients", "cc",
			"communication_date", "sent_or_received", "delivery_status", "email_status", "has_attachment",
		],
		order_by="communication_date desc",
		limit_page_length=0,
	)
	linked = set(linked)
	thread = []
	for email in emails:
		if email.name not in linked and email.reference_doctype != "Store Consignor":
			continue
		if email.email_status in ("Spam", "Trash") or email.delivery_status == "Scheduled":
			continue
		if consignor_email is not None and not _took_part(email, consignor_email):
			continue
		thread.append(
			frappe._dict(
				name=email.name,
				subject=email.subject or "",
				sender=email.sender_full_name or email.sender or "",
				recipients=email.recipients or "",
				cc=email.cc or "",
				date=email.communication_date,
				is_received=email.sent_or_received == "Received",
				has_attachment=email.has_attachment,
				body=html_to_text(email.content),
			)
		)
		if len(thread) == MAX_EMAILS:
			break
	return thread


def _took_part(email, address):
	people = getaddresses([v for v in (email.sender, email.recipients, email.cc) if v])
	return bool(address) and address.strip().lower() in {a.strip().lower() for _name, a in people}


def html_to_text(content):
	"""Plain text, so an email's own markup, scripts and tracking images never reach the page."""
	text = re.sub(r"(?is)<(style|script|head)\b.*?</\1\s*>|<!--.*?-->", "", content or "")
	if "<" in text:
		text = re.sub(r"\s+", " ", text)
		text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|blockquote)\s*>", "\n", text)
		text = re.sub(r"(?i)</t[dh]\s*>", "  ", text)  # keep the cells of a row apart
		text = re.sub(r"<[^>]*>", "", text)
	lines = [line.strip() for line in html.unescape(text).replace("\xa0", " ").splitlines()]
	return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
