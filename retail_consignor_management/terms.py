# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt
"""The optional Terms Shared step: email an applicant the store's terms before the contract.

The text is in Consignor Settings. Nothing is sent until a manager turns the email on there.
An applicant gets the email by itself only the first time they reach the step.
"""

import re

import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime

from retail_consignor_management.permissions import is_consignment_manager

DOCTYPE = "Consignor Applicant"
STATUS = "Terms Shared"
SETTINGS = "Consignor Settings"
PLACEHOLDERS = ("first_name", "last_name", "brand_name")

# A starting point that a manager edits in Consignor Settings. It is never sent from here.
STARTING_SUBJECT = "{{ brand_name }} Consignor Terms"
OLD_STARTING_SUBJECT = "{{ brand_name }} Consignor Application Follow-Up"
STARTING_MESSAGE = """<p>Hello {{ first_name }},</p>
<p>Thank you for reaching out to us! We are excited to see your products, they look wonderful.</p>
<p>We operate on a consignment basis along with a small rental fee. Here's an overview of how it works:</p>
<ul>
<li>We split sales 50/50 with the consignor.</li>
<li>We start with a 90-day trial period, to make sure that the store is a good fit for you and your products.</li>
<li>After the 90-day period, we charge a rental fee of $25 per month for each location you choose. The rental fee is deducted each month from your sales. No GST is added.</li>
<li>You set the sale prices, and we take our 50% commission after each sale.</li>
<li>We place a SKU with a QR code on your products, so we can track sales and inventory in real time.</li>
<li>At the end of each month, you receive a detailed inventory file and a payment for your sales. Payments are made within the first 10 days of the following month.</li>
</ul>
<p>If you're interested, we would be happy to send over the contract for your review.</p>
<p>Thank you so much, and we look forward to hearing from you soon.</p>
<p>Kind regards,<br>The Consignment Team</p>
<p><em><strong>Thank you for supporting local!</strong></em></p>"""


def fill_in(text, doc, escape=True):
	"""Only the listed names are filled in. Rendering a template would let its author read other records."""

	def value(match):
		content = str(doc.get(match.group(1)) or "")
		return escape_html(content) if escape else " ".join(content.split())

	return re.sub(r"\{\{\s*(%s)\s*\}\}" % "|".join(PLACEHOLDERS), value, text or "")


def is_blank(text):
	return not re.sub(r"<[^>]*>|&nbsp;|\s", "", text or "")


def check_settings(settings):
	"""The email can only be on with a complete text."""
	if not settings.get("terms_email_enabled"):
		return
	for fieldname, label in (("terms_email_subject", _("Terms Email Subject")), ("terms_email_message", _("Terms Email Text"))):
		text = settings.get(fieldname)
		if is_blank(text):
			frappe.throw(_("Fill in {0} before you turn on the terms email.").format(label))
		if re.search(r"\{\{|\{%|\}\}|%\}", fill_in(text, {})):
			frappe.throw(
				_("{0} has a placeholder that can't be filled in. Use only {1}.").format(
					label, ", ".join("{{ %s }}" % name for name in PLACEHOLDERS)
				)
			)


def add_starting_text():
	"""Offer a text to edit when there is none. The email stays off."""
	if frappe.db.get_single_value(SETTINGS, "terms_email_enabled"):
		return
	for fieldname, text in (("terms_email_subject", STARTING_SUBJECT), ("terms_email_message", STARTING_MESSAGE)):
		current = frappe.db.get_single_value(SETTINGS, fieldname)
		if is_blank(current) or (fieldname == "terms_email_subject" and current == OLD_STARTING_SUBJECT):
			frappe.db.set_single_value(SETTINGS, fieldname, text, update_modified=False)


def require_manager():
	if not is_consignment_manager():
		frappe.throw(_("Only a Consignor Manager can share the terms."), frappe.PermissionError)


def check_step(doc):
	if doc.application_status == STATUS and doc.has_value_changed("application_status"):
		require_manager()


def on_step(doc):
	"""The status became Terms Shared."""
	first_time = not doc.get("terms_shared_on")
	if first_time:
		doc.db_set("terms_shared_on", now_datetime(), update_modified=False)
	if frappe.flags.in_import or frappe.flags.in_patch or frappe.flags.in_install or frappe.flags.in_migrate:
		return
	if not first_time:
		frappe.msgprint(
			_("No email was sent, because this applicant was at Terms Shared before. To send the terms, use the button under Terms.")
		)
	elif not frappe.db.get_single_value(SETTINGS, "terms_email_enabled"):
		frappe.msgprint(
			_(
				"No email was sent, because the terms email is off. To turn it on, open Consignor Settings, "
				"review Terms Email Subject and Terms Email Text, tick Send the Terms Email, and save."
			)
		)
	else:
		send_terms_email(doc)


def send_terms_email(doc):
	"""Queue the terms, or raise so that the save is rolled back."""
	from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant import (
		has_outgoing_email,
	)

	settings = frappe.get_doc(SETTINGS)
	if not settings.get("terms_email_enabled"):
		frappe.throw(
			_(
				"The terms email is off. Open Consignor Settings, review Terms Email Subject and "
				"Terms Email Text, tick Send the Terms Email, and save."
			)
		)
	check_settings(settings)
	if not has_outgoing_email():
		frappe.throw(_("The terms were not sent. Set up a default outgoing Email Account, then try again."))
	try:
		queued = frappe.sendmail(
			recipients=[doc.email_id],
			subject=fill_in(settings.terms_email_subject, doc, escape=False),
			message=fill_in(settings.terms_email_message, doc),
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
		if not queued:
			raise RuntimeError("Frappe did not queue the terms email.")
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Send Terms Email Failed", defer_insert=True)
		frappe.throw(_("The terms could not be sent, and nothing was changed. Check the Error Log."))
	doc.db_set("terms_email_sent_on", now_datetime(), update_modified=False)
	doc.add_comment("Info", _("emailed the terms to {0}").format(escape_html(doc.email_id)))
	frappe.msgprint(_("The terms email is queued for {0}.").format(escape_html(doc.email_id)))


@frappe.whitelist(methods=["POST"])
def send_terms(applicant):
	"""Consignor Manager: send the terms on purpose, also a second time."""
	require_manager()
	doc = frappe.get_doc(DOCTYPE, applicant)
	doc.check_permission("write")
	if doc.application_status != STATUS:
		frappe.throw(_("Set the Application Status to {0} first.").format(_(STATUS)))
	send_terms_email(doc)
	return {"sent_on": doc.terms_email_sent_on}
