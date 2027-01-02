# Copyright (c) 2026, Nardo and contributors
"""In-app electronic signing of Consignor Applicant contracts.

Setting an applicant to Contract Sent issues a private, expiring signing link.
Only the SHA-256 hash of the link token is stored. The applicant opens
/consignor-contract-sign?token=..., reads the contract, types their name, draws a
signature and agrees. The signed PDF is attached privately, the status becomes
Contract Signed, and the existing creation logic creates the Consignor.
"""

import base64
import binascii
import hashlib
import hmac
import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_days, cint, escape_html, get_datetime, now_datetime
from frappe.utils.file_manager import save_file

from retail_consignor_management.permissions import is_manager
from retail_consignor_management.site_url import public_url
CONTRACT_PRINT_FORMAT = "Consignor Applicant Contract"
from retail_consignor_management.validation import EMAIL_RE

DOCTYPE = "Consignor Applicant"
SIGN_ROUTE = "/consignor-contract-sign"
TOKEN_LENGTH = 64
DEFAULT_EXPIRY_DAYS = 30
MAX_SIGNATURE_BYTES = 400 * 1024
# The contract page is made for paper. Fit it to the signing page, also on a phone.
SCREEN_STYLE = """<style>
.action-banner{display:none}
.print-format-gutter,.print-format,body{padding:0!important;margin:0!important;background:#fff!important}
.print-format{width:auto!important;min-width:0!important;max-width:none!important;min-height:0!important;box-shadow:none!important}
.consignment-agreement{padding:16px!important;max-width:none!important;box-shadow:none!important;overflow-wrap:anywhere}
.contract-logo{width:180px!important;max-width:70%!important;height:auto!important}
</style>"""
PNG_PREFIX = "data:image/png;base64,"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TOKEN_RE = re.compile(r"^[0-9a-f]{%d}$" % TOKEN_LENGTH)
SIGNED_STATUSES = ("Contract Signed", "Consignor Created")

MESSAGES = {
	"invalid": "This signing link is not valid. Please use the link in the latest contract email, or contact {wordmark} for a new one.",
	"expired": "This signing link has expired. Please contact {wordmark} and ask for a new contract link.",
	"signed": "This contract has already been signed. Thank you!",
	"unavailable": "This contract is no longer open for signing. Please contact {wordmark} if you have questions.",
	"declined": "You declined this contract. Please contact {brand} if you have questions.",
}


def branded(message):
	"""Translate a signing message and insert this site's brand."""
	from retail_consignor_management.branding import brand_names

	if "{wordmark}" not in message and "{brand}" not in message:
		return _(message)
	name, short = brand_names()
	return _(message).format(wordmark=short.upper() or "us", brand=name or "us")


class SigningLinkError(frappe.ValidationError):
	pass


def hash_token(token):
	return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def expiry_days():
	days = cint(frappe.db.get_single_value("Consignor Settings", "contract_link_expiry_days"))
	return days if days > 0 else DEFAULT_EXPIRY_DAYS


def signing_link_html(link, days):
	"""Appended to a contract email whose template does not include the signing link."""
	safe = escape_html(link)
	return (
		'<p>To review and sign your contract online, open your private signing link:</p>'
		'<p><a href="{0}" style="display:inline-block;padding:10px 18px;background:#2490ef;color:#ffffff;'
		'text-decoration:none;border-radius:6px;font-weight:bold">Review and sign your contract</a></p>'
		'<p><a href="{0}">{0}</a></p>'
		'<p>This link is personal to you and expires in {1} days.</p>'
	).format(safe, int(days))


def signing_link(token):
	return public_url(SIGN_ROUTE + "?token=" + quote(token, safe=""))


def issue_signing_token(doc):
	"""Create a new link token for this applicant and invalidate any earlier one.

	Only the hash is stored. The raw token is kept in memory on the document so
	the contract email sent in the same save can include the link.
	"""
	token = frappe.generate_hash(length=TOKEN_LENGTH)
	expires_on = add_days(now_datetime(), expiry_days())
	doc.contract_signing_token = token
	doc.contract_signing_token_hash = hash_token(token)
	doc.contract_signing_expires_on = expires_on
	doc.contract_link_sent_on = now_datetime()
	if frappe.db.exists(DOCTYPE, doc.name):
		frappe.db.set_value(
			DOCTYPE,
			doc.name,
			{
				"contract_signing_token": token,
				"contract_signing_token_hash": doc.contract_signing_token_hash,
				"contract_signing_expires_on": expires_on,
				"contract_link_sent_on": doc.contract_link_sent_on,
			},
			update_modified=False,
		)
	return token


def current_signing_token(doc):
	token = doc.get("contract_signing_token")
	if token and hmac.compare_digest(hash_token(token), doc.get("contract_signing_token_hash") or ""):
		return token
	return None


def clear_signing_token(doc):
	"""Stop the link from signing again. The hash stays so a reused link is recognized."""
	doc.contract_signing_token = None


def find_by_token(token, for_update=False):
	token = (token or "").strip()
	if not TOKEN_RE.match(token):
		return None
	digest = hash_token(token)
	name = frappe.db.get_value(DOCTYPE, {"contract_signing_token_hash": digest}, "name", for_update=for_update)
	if not name:
		return None
	doc = frappe.get_doc(DOCTYPE, name)
	if not hmac.compare_digest(doc.get("contract_signing_token_hash") or "", digest):
		return None
	return doc


def lock_applicant(name):
	"""Serialize concurrent submissions for the same applicant until this request ends."""
	frappe.db.sql("select name from `tabConsignor Applicant` where name = %s for update", (name,))


def link_state(doc):
	"""Return one of: ok, signed, expired, unavailable."""
	if doc.get("contract_signed_on") or doc.application_status in SIGNED_STATUSES:
		return "signed"
	if doc.application_status == "Declined Terms":
		return "declined"
	if doc.application_status != "Contract Sent":
		return "unavailable"
	expires_on = doc.get("contract_signing_expires_on")
	if not expires_on or get_datetime(expires_on) < now_datetime():
		return "expired"
	return "ok"


class as_administrator:
	"""Render contract output for a Guest without granting the Guest any permission."""

	def __enter__(self):
		self.user = frappe.session.user
		if self.user == "Guest":
			frappe.set_user("Administrator")
		return self

	def __exit__(self, *exc):
		if frappe.session.user != self.user:
			frappe.set_user(self.user)
		return False


def render_contract_html(doc):
	with as_administrator():
		return applicant_helpers().print_contract(doc, no_letterhead=1) + SCREEN_STYLE


def page_state(token):
	"""What the public signing page should show for this token."""
	doc = find_by_token(token)
	if not doc:
		return {"state": "invalid", "message": branded(MESSAGES["invalid"])}
	state = link_state(doc)
	if state != "ok":
		return {"state": state, "message": branded(MESSAGES[state])}
	try:
		contract_html = render_contract_html(doc)
	except Exception:
		frappe.log_error(
			message=frappe.get_traceback(),
			title="Consignor Contract Signing Page Failed",
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
		return {
			"state": "unavailable",
			"message": branded("The contract could not be displayed. Please contact {wordmark}."),
		}
	return {
		"state": "ok",
		"contract_html": contract_html,
		"brand_name": doc.brand_name,
		"suggested_name": " ".join(part for part in (doc.first_name, doc.last_name) if part),
		"expires_on": doc.contract_signing_expires_on,
	}


def validate_signature_image(signature):
	signature = (signature or "").strip()
	if not signature.startswith(PNG_PREFIX):
		frappe.throw(_("Please draw your signature before signing."), SigningLinkError)
	try:
		raw = base64.b64decode(signature[len(PNG_PREFIX) :], validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("The signature image could not be read. Please clear it and sign again."), SigningLinkError)
	if not raw.startswith(PNG_MAGIC) or len(raw) > MAX_SIGNATURE_BYTES:
		frappe.throw(_("The signature image could not be read. Please clear it and sign again."), SigningLinkError)
	return PNG_PREFIX + base64.b64encode(raw).decode("ascii")


def _header(request, name):
	headers = getattr(request, "headers", None) if request else None
	if not headers:
		return ""
	try:
		return headers.get(name) or headers.get(name.lower()) or ""
	except Exception:
		return ""


def request_ip():
	"""Prefer the applicant's address from the proxy headers, then Frappe's request IP."""
	local = getattr(frappe, "local", None)
	request = getattr(local, "request", None) if local else None
	forwarded = _header(request, "X-Forwarded-For")
	if forwarded:
		first = forwarded.split(",")[0].strip()
		if first:
			return first[:140]
	real_ip = (_header(request, "X-Real-IP") or "").strip()
	if real_ip:
		return real_ip[:140]
	return ((getattr(local, "request_ip", None) if local else None) or "")[:140]


def request_user_agent():
	request = getattr(frappe.local, "request", None)
	try:
		return (request.headers.get("User-Agent") or "")[:500] if request else ""
	except Exception:
		return ""


def attach_signed_pdf(doc, pdf, fname):
	file = save_file(fname, pdf, DOCTYPE, doc.name, is_private=1, df="signed_contract")
	if not file.is_private or not (file.file_url or "").startswith("/private/files/"):
		file.is_private = 1
		file.save(ignore_permissions=True)
	if file.attached_to_doctype != DOCTYPE or file.attached_to_name != doc.name:
		file = file.create_attachment_copy(DOCTYPE, doc.name, attached_to_field="signed_contract", ignore_permissions=True)
	return file


def safe_filename(value):
	return re.sub(r"[^A-Za-z0-9._-]+", "_", value or "Contract").strip("_") or "Contract"


def sign_contract(token=None, signed_name=None, signature=None, agreed=None):
	"""Record an electronic signature and create the Consignor. Idempotent."""
	doc = find_by_token(token, for_update=True)
	if not doc:
		return {"ok": False, "state": "invalid", "message": branded(MESSAGES["invalid"])}
	lock_applicant(doc.name)
	doc.reload()

	state = link_state(doc)
	if state == "signed":
		return {"ok": True, "state": "signed", "already_signed": True, "message": branded(MESSAGES["signed"])}
	if state != "ok":
		return {"ok": False, "state": state, "message": branded(MESSAGES[state])}

	signed_name = " ".join((signed_name or "").split())
	if not signed_name or len(signed_name) > 140:
		frappe.throw(_("Please type your full legal name."), SigningLinkError)
	if str(agreed).strip().lower() not in ("1", "true", "yes", "on"):
		frappe.throw(_("Please tick the box to confirm that you have read and agree to the contract."), SigningLinkError)
	signature = validate_signature_image(signature)

	if not frappe.db.exists("Print Format", CONTRACT_PRINT_FORMAT):
		frappe.throw(branded("The contract could not be signed right now. Please contact {wordmark}."), SigningLinkError)

	signed_on = now_datetime()
	doc.contract_signature = signature
	doc.contract_signed_name = signed_name
	doc.contract_signed_on = signed_on
	doc.contract_signed_ip = request_ip()
	doc.contract_signed_user_agent = request_user_agent()

	try:
		with as_administrator():
			pdf = applicant_helpers().make_contract_pdf(doc)
		if not pdf:
			raise RuntimeError("The print format returned an empty PDF.")
	except Exception:
		frappe.log_error(
			message=frappe.get_traceback(),
			title="Consignor Contract Signing Failed",
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
		frappe.throw(
			branded("The signed contract could not be created. Nothing was signed. Please try again or contact {wordmark}."),
			SigningLinkError,
		)

	doc.contract_document_hash = hashlib.sha256(pdf).hexdigest()
	fname = f"{signed_on:%Y-%m-%d}_{safe_filename(doc.brand_name)}_Signed_Contract.pdf"
	file = attach_signed_pdf(doc, pdf, fname)

	doc.signed_contract = file.file_url
	clear_signing_token(doc)
	doc.contract_signing_expires_on = None
	doc.application_status = "Contract Signed"
	doc.flags.ignore_permissions = True
	doc.flags.contract_signing = True
	# Saving runs the existing Contract Signed logic, which creates or links the Consignor.
	doc.save(ignore_permissions=True)
	doc.reload()
	if not doc.get("contract_signed_on"):
		# Never thank someone for a signature that wasn't saved. This undoes the whole request.
		frappe.throw(
			branded("The signed contract could not be saved. Nothing was signed. Please try again or contact {wordmark}."),
			SigningLinkError,
		)
	if doc.application_status not in SIGNED_STATUSES:
		frappe.throw(
			branded("The signed contract could not be saved. Nothing was signed. Please try again or contact {wordmark}."),
			SigningLinkError,
		)

	emailed = send_signed_confirmations(doc, pdf, fname)
	if doc.application_status != "Consignor Created":
		return {
			"ok": True,
			"state": "signed",
			"already_signed": False,
			"message": _("Thank you. Your contract is signed. We'll be in touch."),
		}
	return {
		"ok": True,
		"state": "signed",
		"already_signed": False,
		"message": _("Thank you. Your contract is signed. A copy of the signed contract has been emailed to you.")
		if emailed
		else _("Thank you. Your contract is signed. You can download it from your consignor portal."),
	}


def decline_contract(token=None, confirmed=None):
	"""Applicant declines the contract from the same private signing link."""
	doc = find_by_token(token, for_update=True)
	if not doc:
		return {"ok": False, "state": "invalid", "message": branded(MESSAGES["invalid"])}
	lock_applicant(doc.name)
	doc.reload()
	state = link_state(doc)
	if state == "declined":
		return {"ok": True, "state": "declined", "message": branded(MESSAGES["declined"])}
	if state != "ok":
		return {"ok": False, "state": state, "message": branded(MESSAGES[state])}
	if str(confirmed).strip().lower() not in ("1", "true", "yes", "on"):
		frappe.throw(_("Please confirm that you want to decline this contract."), SigningLinkError)

	clear_signing_token(doc)
	doc.contract_signing_expires_on = None
	doc.application_status = "Declined Terms"
	doc.flags.ignore_permissions = True
	doc.flags.contract_signing = True
	doc.save(ignore_permissions=True)
	doc.reload()
	if doc.application_status != "Declined Terms":
		frappe.throw(
			branded("The decline could not be saved. Please try again or contact {brand}."),
			SigningLinkError,
		)
	notify_staff_of_decline(doc)
	return {"ok": True, "state": "declined", "message": branded(MESSAGES["declined"])}


def notify_staff_of_decline(doc):
	helpers = applicant_helpers()
	recipients, users = helpers.staff_notification_targets()
	subject = _("{0} declined the consignment contract").format(doc.brand_name)
	message = _(
		"<p><b>{0}</b> declined the consignment contract.</p>"
		"<p>Contact: {1} {2}<br>Email: {3}</p>"
		"<p><a href=\"{4}\">Open the Consignor Applicant</a></p>"
	).format(
		escape_html(doc.brand_name or ""),
		escape_html(doc.first_name or ""),
		escape_html(doc.last_name or ""),
		escape_html(doc.email_id or ""),
		escape_html(public_url("/app/consignor-applicant/" + quote(str(doc.name), safe=""))),
	)
	helpers.create_staff_notifications(users, subject, message, doc)
	if not recipients or not helpers.has_outgoing_email():
		return
	try:
		frappe.sendmail(
			recipients=recipients,
			subject=subject,
			message=message,
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
	except Exception:
		frappe.log_error(
			message=frappe.get_traceback(),
			title="Declined Consignor Contract Notice Failed",
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)


def send_signed_confirmations(doc, pdf, fname):
	"""Email the signed PDF to the applicant and notify the configured staff addresses.

	The signature is already saved, so an email problem is logged but never undoes it.
	Returns whether the applicant's copy was queued.
	"""
	helpers = applicant_helpers()
	if not helpers.has_outgoing_email():
		return False
	emailed = False
	desk_link = public_url("/app/consignor-applicant/" + quote(str(doc.name), safe=""))
	signed_on = frappe.utils.format_datetime(doc.contract_signed_on) if hasattr(frappe.utils, "format_datetime") else str(doc.contract_signed_on)
	try:
		from retail_consignor_management.branding import brand_names

		brand, short = brand_names()
		subject = _("Your signed {0} consignment contract").format(brand) if brand else _("Your signed consignment contract")
		if brand:
			thanks = _("Thank you for signing your consignment contract with {0}.").format(escape_html(brand))
		else:
			thanks = _("Thank you for signing your consignment contract.")
		signature = "<br>" + escape_html(f"{short} Team") if short else ""
		queued = frappe.sendmail(
			recipients=[doc.email_id],
			subject=subject,
			message=_(
				"<p>Hello {0},</p><p>{1} "
				"A copy of the signed contract is attached for your records.</p>"
				"<p>Kind regards,{2}</p>"
			).format(escape_html(doc.first_name or ""), thanks, signature),
			attachments=[{"fname": fname, "fcontent": pdf}],
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
		if not queued:
			raise RuntimeError("Frappe did not queue the signed contract confirmation.")
		emailed = True
	except Exception:
		frappe.log_error(
			message=frappe.get_traceback(),
			title="Signed Consignor Contract Confirmation Failed",
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)

	recipients = helpers.parse_notification_emails(
		frappe.db.get_single_value("Consignor Settings", "applicant_notification_email")
	)
	recipients = [email for email in recipients if EMAIL_RE.fullmatch(email)]
	if not recipients:
		return emailed
	try:
		frappe.sendmail(
			recipients=recipients,
			subject=_("{0} signed the consignment contract").format(doc.brand_name),
			message=_(
				"<p><b>{0}</b> signed the consignment contract online.</p>"
				"<p>Signed by: {1}<br>Signed on: {2}<br>Status: {3}</p>"
				"<p><a href=\"{4}\">Open the Consignor Applicant</a></p>"
			).format(
				escape_html(doc.brand_name or ""),
				escape_html(doc.contract_signed_name or ""),
				escape_html(str(signed_on)),
				escape_html(_(doc.application_status or "")),
				escape_html(desk_link),
			),
			attachments=[{"fname": fname, "fcontent": pdf}],
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
	except Exception:
		frappe.log_error(
			message=frappe.get_traceback(),
			title="Signed Consignor Contract Notice Failed",
			reference_doctype=DOCTYPE,
			reference_name=doc.name,
		)
	return emailed


def applicant_helpers():
	from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant import (
		consignor_applicant,
	)

	return consignor_applicant


def require_manager():
	if frappe.session.user == "Guest" or not is_manager():
		frappe.throw(_("Only store managers and consignor managers can manage contract signing links."), frappe.PermissionError)


def signing_status(doc):
	if doc.get("contract_signed_on"):
		return "signed"
	if doc.get("signed_contract") and doc.application_status in SIGNED_STATUSES:
		return "signed_manually"
	if doc.application_status != "Contract Sent":
		return "not_sent" if not doc.get("contract_signing_token_hash") else "unavailable"
	if not doc.get("contract_signing_token_hash"):
		return "no_link"
	expires_on = doc.get("contract_signing_expires_on")
	if not expires_on or get_datetime(expires_on) < now_datetime():
		return "expired"
	return "awaiting"


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=60)
def submit_signature(token=None, signed_name=None, signature=None, agreed=None):
	return sign_contract(token=token, signed_name=signed_name, signature=signature, agreed=agreed)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=60)
def submit_decline(token=None, confirmed=None):
	return decline_contract(token=token, confirmed=confirmed)


@frappe.whitelist(methods=["POST"])
def resend_contract(applicant):
	"""Manager: issue a new signing link and email the contract again."""
	require_manager()
	doc = frappe.get_doc(DOCTYPE, applicant)
	if not frappe.has_permission(DOCTYPE, "write", doc.name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if doc.application_status != "Contract Sent":
		frappe.throw(_("Set the Application Status to Contract Sent to send the contract."))
	doc.send_contract_email()
	return {"expires_on": doc.contract_signing_expires_on}


@frappe.whitelist()
def get_signing_status(applicant):
	require_manager()
	doc = frappe.get_doc(DOCTYPE, applicant)
	if not frappe.has_permission(DOCTYPE, "read", doc.name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return {
		"status": signing_status(doc),
		"expires_on": doc.get("contract_signing_expires_on"),
		"sent_on": doc.get("contract_link_sent_on"),
		"signed_on": doc.get("contract_signed_on"),
	}


@frappe.whitelist()
def get_signing_link(applicant):
	"""Manager: return the current signing link, if it is still active."""
	require_manager()
	doc = frappe.get_doc(DOCTYPE, applicant)
	if not frappe.has_permission(DOCTYPE, "read", doc.name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	status = signing_status(doc)
	token = current_signing_token(doc) if status == "awaiting" else None
	return {
		"status": status,
		"link": signing_link(token) if token else None,
		"expires_on": doc.get("contract_signing_expires_on"),
	}
