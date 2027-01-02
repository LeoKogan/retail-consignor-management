# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt
"""/consignor-applicants: staff review applications and move each one to its next step.

Who may open it and change something follows the rights on the Consignor Applicant document.
The steps themselves, and everything a step sends or creates, are in the document's own code.
"""

import os

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_consignor_management import contract_signing, terms
from retail_consignor_management.permissions import is_consignment_manager, is_staff
from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant import (
	ALLOWED_TRANSITIONS,
	FINAL_STATUSES,
	has_outgoing_email,
	retry_consignor_conversion,
)

DOCTYPE = "Consignor Applicant"
REJECTED_NOTICE = "Consignor Applicant Rejected"
# The usual way from an application to a consignor. Hold, Rejected and the others leave it.
STEPS = ("Received", "Terms Shared", "Accepted", "Contract Sent", "Contract Signed", "Consignor Created")
# In the order of the work, for the list.
STATUS_ORDER = (*STEPS[:4], "Contract Received", *STEPS[4:5], "Hold", *STEPS[5:], "Declined Terms", "Rejected")
NEXT_STEP = {
	"Received": "Review the application",
	"Terms Shared": "Wait for an answer, then accept",
	"Hold": "On hold",
	"Accepted": "Send the contract",
	"Contract Sent": "Wait for the signature",
	"Contract Received": "Upload the signed contract",
	"Contract Signed": "Create the consignor",
}
# The button that stands out at each step.
MAIN_ACTION = {
	"Received": "Terms Shared",
	"Terms Shared": "Accepted",
	"Hold": "Received",
	"Accepted": "Contract Sent",
	"Contract Received": "upload",
	"Contract Signed": "convert",
}
# The contract shows these, so they only change before it goes out, or on hold.
EDITABLE_STATUSES = ("Received", "Terms Shared", "Hold", "Accepted")
UPLOAD_STATUSES = ("Accepted", "Contract Sent", "Contract Received")
CONTRACT_TYPES = (".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png")
MAX_CONTRACT_BYTES = 10 * 1024 * 1024


def can_open(ptype="read"):
	return bool(is_staff() and frappe.has_permission(DOCTYPE, ptype))


def require(ptype="read"):
	if not can_open(ptype):
		frappe.throw(_("You don't have access to consignor applications."), frappe.PermissionError)


def get_applicant(name, ptype="read", current_status=None):
	"""For a change, lock the application and make sure that the person saw its current step."""
	require(ptype)
	if not name or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("This application doesn't exist."), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name, for_update=ptype == "write")
	doc.check_permission(ptype)
	if current_status is not None and doc.application_status != current_status:
		frappe.throw(
			_("This application is now at {0}. Reload the page to see its next steps. Nothing was changed.").format(
				_(doc.application_status)
			)
		)
	return doc


def rejection_is_emailed():
	return has_outgoing_email() and bool(frappe.db.get_value("Notification", REJECTED_NOTICE, "enabled"))


def missing_details(doc):
	"""The contract states the locations and the share. An empty share would say that the consignor gets 0%."""
	if not doc.get("locations"):
		return _("Choose the locations under Contract details first, and save.")
	if flt(doc.get("consignor_rate")) <= 0:
		return _("Set the consignor's share under Contract details first, and save.")
	return None


def describe_move(doc, status):
	"""(button, what happens, whether it emails the applicant, why it can't be done yet)"""
	email = doc.email_id
	if status == "Received":
		return _("Back to Received"), _("No email goes out."), False, None
	if status == "Terms Shared":
		if doc.get("terms_shared_on"):
			return _("Share the terms"), _("No email goes out, because the terms were shared before. You can send them again in the next step."), False, None
		if not cint(frappe.db.get_single_value("Consignor Settings", "terms_email_enabled")):
			return _("Mark terms as shared"), _("No email goes out, because the terms email is off in Consignor Settings."), False, None
		return _("Share the terms"), _("Emails the terms to {0}.").format(email), True, None
	if status == "Accepted":
		return _("Accept"), _("Marks the application as accepted. No email goes out."), False, None
	if status == "Contract Sent":
		blocked = missing_details(doc)
		if blocked:
			pass
		elif not has_outgoing_email():
			blocked = _("This site can't send email yet. Set up a default outgoing Email Account first.")
		return _("Send the contract"), _("Emails the contract and a private signing link to {0}.").format(email), True, blocked
	if status == "Contract Received":
		return _("Mark contract as received"), _("For a contract that came back on paper. No email goes out."), False, None
	if status == "Hold":
		effect = _("No email goes out. You can continue later.")
		if doc.application_status == "Contract Sent":
			effect = _("No email goes out, but the applicant can't sign while on hold. To continue, send the contract again.")
		return _("Put on hold"), effect, False, None
	if status == "Rejected":
		if rejection_is_emailed():
			return _("Reject"), _("Emails {0} that the application was not accepted. This can't be undone.").format(email), True, None
		return _("Reject"), _("No email goes out. This can't be undone."), False, None
	return _("Mark as declined"), _("The applicant said no to the contract. No email goes out. This can't be undone."), False, None


def get_actions(doc):
	"""What can be done with this application now, the usual next step first."""
	status = doc.application_status or "Received"
	actions = []

	def add(kind, label, effect, emails=False, blocked=None, to=None):
		actions.append(
			frappe._dict(
				kind=kind, label=label, effect=effect, emails=emails, blocked=blocked, to=to,
				main=MAIN_ACTION.get(status) == (to or kind),
				# Ask once more before something that can't be taken back.
				confirm=bool(emails or to in FINAL_STATUSES),
				danger=to in ("Rejected", "Declined Terms"),
			)
		)

	if status == terms.STATUS and is_consignment_manager():
		enabled = cint(frappe.db.get_single_value("Consignor Settings", "terms_email_enabled"))
		sent = doc.get("terms_email_sent_on")
		add(
			"terms",
			_("Send the terms again") if sent else _("Send the terms"),
			_("Emails the terms to {0}.").format(doc.email_id),
			emails=True,
			blocked=None if enabled else _("The terms email is off in Consignor Settings."),
		)
	if status == "Contract Sent":
		add(
			"resend",
			_("Send the contract again"),
			_("Emails a new signing link to {0}. The earlier link stops working.").format(doc.email_id),
			emails=True,
			blocked=describe_move(doc, "Contract Sent")[3],
		)
		if contract_signing.signing_status(doc) == "awaiting":
			add("link", _("Copy the signing link"), _("To send it yourself. No email goes out."))
	if status in UPLOAD_STATUSES:
		add("upload", _("Upload the signed contract"), consignor_effect(), blocked=missing_details(doc))
	if status == "Contract Signed":
		add(
			"convert",
			_("Create the consignor"),
			consignor_effect(),
			emails=True,
			blocked=None if doc.get("signed_contract") else _("The signed contract is missing. Add it in Desk first."),
		)

	allowed = ALLOWED_TRANSITIONS.get(status, ())
	for to in ("Terms Shared", "Accepted", "Contract Sent", "Received", "Contract Received", "Hold", "Declined Terms", "Rejected"):
		if to not in allowed or (to == terms.STATUS and not is_consignment_manager()):
			continue
		if to == "Contract Received" and status not in UPLOAD_STATUSES:
			continue
		label, effect, emails, blocked = describe_move(doc, to)
		add("move", label, effect, emails, blocked, to)
	# The sort is stable, so everything else keeps its place.
	return sorted(actions, key=lambda action: not action.main)


def consignor_effect():
	effect = _("Creates the consignor and their portal login.")
	return effect + " " + _("A new login gets a welcome email.") if has_outgoing_email() else effect


def get_steps(doc):
	"""The way to becoming a consignor, for the bar above the application."""
	status = "Contract Sent" if doc.application_status == "Contract Received" else doc.application_status
	if status not in STEPS:
		return []
	current = STEPS.index(status)
	steps = []
	for number, name in enumerate(STEPS):
		state = "done" if number < current or status == STEPS[-1] else "current" if number == current else "next"
		# The terms and accepting can be left out.
		if name == terms.STATUS and state == "done" and not doc.get("terms_shared_on"):
			state = "skipped"
		steps.append(frappe._dict(name=name, state=state))
	return steps


def saved(doc):
	"""The messages that the document's own code showed, as plain text for the page."""
	messages = [
		frappe.utils.strip_html(str(m.get("message") or "")) for m in frappe.local.message_log or [] if isinstance(m, dict)
	]
	frappe.clear_messages()
	doc.reload()
	return {"status": doc.application_status, "message": " ".join(m for m in messages if m)}


@frappe.whitelist(methods=["POST"])
def move(applicant, status, current_status):
	doc = get_applicant(applicant, "write", current_status)
	action = next((a for a in get_actions(doc) if a.kind == "move" and a.to == status), None)
	if not action:
		frappe.throw(_("Cannot change Application Status from {0} to {1}.").format(_(current_status), _(status)))
	if action.blocked:
		frappe.throw(action.blocked)
	doc.application_status = status
	doc.save()
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def send_terms(applicant, current_status):
	doc = get_applicant(applicant, "write", current_status)
	terms.send_terms(doc.name)
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def resend_contract(applicant, current_status):
	doc = get_applicant(applicant, "write", current_status)
	contract_signing.resend_contract(doc.name)
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def create_consignor(applicant, current_status):
	doc = get_applicant(applicant, "write", current_status)
	retry_consignor_conversion(doc.name)
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def upload_contract(applicant, current_status):
	"""A contract that was signed on paper. Saving it creates the consignor."""
	doc = get_applicant(applicant, "write", current_status)
	if doc.application_status not in UPLOAD_STATUSES:
		frappe.throw(_("A signed contract can't be added at this step."))
	if missing_details(doc):
		frappe.throw(missing_details(doc))
	upload = frappe.request.files.get("file")
	if not upload or not upload.filename:
		frappe.throw(_("Choose the signed contract first."))
	extension = os.path.splitext(upload.filename)[1].lower()
	if extension not in CONTRACT_TYPES:
		frappe.throw(_("Use a PDF, Word, JPG or PNG file."))
	content = upload.stream.read(MAX_CONTRACT_BYTES + 1)
	if not content:
		frappe.throw(_("This file is empty."))
	if len(content) > MAX_CONTRACT_BYTES:
		frappe.throw(_("The file is larger than {0} MB.").format(MAX_CONTRACT_BYTES // 1024 // 1024))
	name = contract_signing.safe_filename(doc.brand_name) + "_Signed_Contract" + extension
	try:
		file = contract_signing.attach_signed_pdf(doc, content, name)
	except frappe.ValidationError:
		raise
	except Exception:
		# Frappe reads a PDF before saving it, and a damaged one stops it.
		frappe.throw(_("This file can't be read. Check that it opens on your computer, then try again."))
	doc.signed_contract = file.file_url
	doc.application_status = "Contract Signed"
	doc.save()
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def save_terms(applicant, current_status, locations=None, consignor_rate=None, consignor_prefix=None, consignor_category=None):
	"""What the contract and the new consignor get."""
	doc = get_applicant(applicant, "write", current_status)
	if doc.application_status not in EDITABLE_STATUSES:
		frappe.throw(_("The contract is already out. Put the application on hold to change this, then send the contract again."))
	try:
		rate = float(str(consignor_rate).strip())
	except ValueError:
		rate = 0
	if not 0 < rate <= 100:
		frappe.throw(_("The consignor's share must be more than 0% and at most 100%."))
	doc.consignor_rate = rate
	doc.consignor_prefix = (consignor_prefix or "").strip()
	doc.consignor_category = consignor_category or None
	doc.set("locations", [{"location": location} for location in frappe.parse_json(locations or "[]")])
	doc.save()
	return saved(doc)


@frappe.whitelist(methods=["POST"])
def add_note(applicant, note):
	doc = get_applicant(applicant, "write")
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write a note first."))
	doc.add_comment("Comment", frappe.utils.escape_html(note).replace("\n", "<br>"))
	return {"message": _("Note added.")}


def get_notes(doc):
	rows = frappe.get_all(
		"Comment",
		filters={"reference_doctype": DOCTYPE, "reference_name": doc.name, "comment_type": ["in", ["Comment", "Info"]]},
		fields=["content", "creation", "comment_by", "comment_email", "comment_type"],
		order_by="creation desc",
		limit_page_length=50,
	)
	from retail_consignor_management.email_thread import html_to_text

	for row in rows:
		row.text = html_to_text(row.content)
		row.by = row.comment_by or row.comment_email or ""
	return rows


def get_rows():
	rows = frappe.get_all(
		DOCTYPE,
		fields=["name", "brand_name", "first_name", "last_name", "email_id", "phone_number", "application_status", "creation"],
		order_by="creation desc",
		limit_page_length=0,
	)
	places = {}
	for row in frappe.get_all(
		"Consignor Location",
		filters={"parenttype": DOCTYPE},
		fields=["parent", "location", "location_name"],
		order_by="idx asc",
		limit_page_length=0,
	):
		places.setdefault(row.parent, []).append(row.location_name or row.location)
	for row in rows:
		row.status = row.application_status or "Received"
		row.is_open = row.status not in FINAL_STATUSES
		row.person = " ".join(part for part in (row.first_name, row.last_name) if part)
		row.places = places.get(row.name, [])
		row.next_step = NEXT_STEP.get(row.status, "")
	return rows


def get_rate(doc):
	return flt(doc.get("consignor_rate")) or 50
