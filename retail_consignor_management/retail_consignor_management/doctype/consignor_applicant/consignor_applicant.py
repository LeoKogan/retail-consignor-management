# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from urllib.parse import unquote

from frappe.utils import escape_html, flt, today

CONTRACT_PRINT_FORMAT = "Consignor Applicant Contract"

from retail_consignor_management import application_photos, terms
from retail_consignor_management.consignor_prefix import assert_prefix_available, unique_prefix
from retail_consignor_management.locations import set_chosen_locations, validate_locations
from retail_consignor_management.print_assets import inline_page_assets
from retail_consignor_management.validation import EMAIL_RE, validate_document


DUPLICATE_EMAIL_MESSAGE = "We already have an application from this email. Please contact us if you need to update it."


FINAL_STATUSES = ("Consignor Created", "Rejected", "Declined Terms")
ALLOWED_TRANSITIONS = {
	"Received": ("Terms Shared", "Hold", "Accepted", "Rejected", "Contract Sent", "Contract Received", "Contract Signed", "Consignor Created"),
	"Terms Shared": ("Hold", "Accepted", "Rejected", "Contract Sent", "Contract Received", "Contract Signed", "Consignor Created"),
	"Hold": ("Received", "Terms Shared", "Accepted", "Rejected", "Contract Sent", "Contract Received", "Contract Signed", "Consignor Created"),
	"Accepted": ("Hold", "Rejected", "Contract Sent", "Contract Received", "Contract Signed", "Consignor Created"),
	"Contract Sent": ("Hold", "Contract Signed", "Contract Received", "Declined Terms", "Consignor Created"),
	"Contract Received": ("Hold", "Contract Signed", "Consignor Created", "Declined Terms"),
	"Contract Signed": ("Consignor Created",),
	"Consignor Created": (),
	"Rejected": (),
	"Declined Terms": (),
}


def is_system_manager():
	user = frappe.session.user
	if user == "Administrator":
		return True
	roles = frappe.get_roles(user) if hasattr(frappe, "get_roles") else []
	return "System Manager" in roles


def validate_status_transition(doc):
	if doc.flags.get("contract_signing") or frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_import:
		return
	changed = getattr(doc, "has_value_changed", None)
	if doc.get("__islocal") or not callable(changed) or not changed("application_status"):
		return
	before = doc.get_doc_before_save()
	previous = (before.get("application_status") if before else None) or "Received"
	current = doc.application_status
	if previous == current:
		return
	if is_system_manager():
		return
	allowed = ALLOWED_TRANSITIONS.get(previous, ())
	if current not in allowed:
		frappe.throw(
			_("Cannot change Application Status from {0} to {1}.").format(_(previous), _(current))
		)


def check_duplicate_email(doc):
	email = (doc.get("email_id") or "").strip()
	if not email:
		return
	existing = frappe.db.exists("Consignor Applicant", email) or frappe.db.exists(
		"Consignor Applicant", {"email_id": email}
	)
	if not existing:
		return
	checker = getattr(doc, "is_new", None)
	new = checker() if callable(checker) else True
	if new:
		frappe.throw(_(DUPLICATE_EMAIL_MESSAGE))


def enabled_users_with_role(role):
	users = []
	for row in frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, fields=["parent"]):
		name = row.get("parent") if isinstance(row, dict) else row.parent
		user = frappe.db.get_value("User", name, ["name", "email", "enabled"], as_dict=True)
		if user and user.get("enabled") and user.get("email"):
			users.append(user)
	return users


def staff_notification_targets():
	"""Configured addresses win. Otherwise Consignor Managers, then Store Managers."""
	configured = parse_notification_emails(
		frappe.db.get_single_value("Consignor Settings", "applicant_notification_email")
	)
	if configured and all(EMAIL_RE.fullmatch(email) for email in configured):
		users = []
		for email in configured:
			name = frappe.db.get_value("User", {"email": email, "enabled": 1}, "name")
			if name:
				users.append(name)
		return configured, users
	for role in ("Consignor Manager", "Store Manager"):
		found = enabled_users_with_role(role)
		if found:
			return [user.email for user in found], [user.name for user in found]
	return [], []


def create_staff_notifications(users, subject, message, doc):
	if not users:
		return
	payload = {
		"type": "Alert",
		"document_type": doc.doctype,
		"document_name": doc.name,
		"subject": subject,
		"email_content": message,
	}
	try:
		from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

		enqueue_create_notification(users, payload)
		return
	except Exception:
		pass
	for user in users:
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"document_type": doc.doctype,
				"document_name": doc.name,
				"subject": subject,
				"email_content": message,
			}
		).insert(ignore_permissions=True)


def parse_notification_emails(value):
	emails = []
	for part in (value or "").replace("\n", ",").split(","):
		email = part.strip()
		if email and email.lower() not in [e.lower() for e in emails]:
			emails.append(email)
	return emails


def has_outgoing_email():
	if frappe.db.exists("Email Account", {"enable_outgoing": 1}):
		return True
	return bool(frappe.conf.get("mail_server"))


def print_contract(doc, no_letterhead=0):
	"""The contract as a page, with the signature once it is signed."""
	try:
		return frappe.get_print(
			doctype="Consignor Applicant",
			name=doc.name,
			print_format=CONTRACT_PRINT_FORMAT,
			doc=doc,
			no_letterhead=no_letterhead,
		)
	finally:
		# Frappe marks a printed document, and then silently ignores every save of it.
		doc.flags.in_print = False


def make_contract_pdf(doc):
	from frappe.utils.pdf import get_pdf

	return get_pdf(inline_page_assets(print_contract(doc)))


def protect_signing_fields(doc):
	"""Only the app's own code writes the signature record, the signing link and when terms were shared."""
	if doc.flags.get("contract_signing") or frappe.flags.in_install or frappe.flags.in_migrate:
		return
	fields = (
		"contract_signing_token",
		"contract_signing_token_hash",
		"contract_signing_expires_on",
		"contract_link_sent_on",
		"contract_signature",
		"contract_signed_name",
		"contract_signed_on",
		"contract_signed_ip",
		"contract_signed_user_agent",
		"contract_document_hash",
		"contract_has_old_rent",
		"terms_shared_on",
		"terms_email_sent_on",
		"contract_rent_per_location",
	)
	before = None if doc.get("__islocal") else doc.get_doc_before_save()
	for fieldname in fields:
		if before is not None:
			doc.set(fieldname, before.get(fieldname))
		elif doc.get("__islocal") and doc.get(fieldname):
			doc.set(fieldname, None)


def get_standard_rent():
	return flt(frappe.db.get_single_value("Consignor Settings", "rent_per_location"), 2)


def has_other_locations(doc):
	before = doc.get_doc_before_save()
	return bool(before) and {r.location for r in before.get("locations") or []} != {r.location for r in doc.get("locations") or []}


def staff_can_set_prefix():
	user = frappe.session.user
	if user == "Administrator":
		return True
	roles = frappe.get_roles(user) if hasattr(frappe, "get_roles") else []
	return bool(set(roles).intersection(("System Manager", "Consignor Manager", "Store Manager")))


def protect_staff_prefix(doc):
	"""The public application form must not set the consignor prefix."""
	if doc.flags.get("contract_signing") or frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_import:
		return
	if staff_can_set_prefix():
		return
	before = None if doc.get("__islocal") else doc.get_doc_before_save()
	if before is not None:
		doc.set("consignor_prefix", before.get("consignor_prefix"))
	else:
		doc.set("consignor_prefix", None)


def validate_staff_prefix(doc):
	prefix = (doc.get("consignor_prefix") or "").strip()
	if not prefix:
		doc.consignor_prefix = None
		return
	if doc.application_status == "Consignor Created":
		return
	doc.consignor_prefix = assert_prefix_available(prefix, ignore_applicant=doc.name)


def conversion_traceback():
	getter = getattr(frappe, "get_traceback", None)
	return getter() if callable(getter) else ""


def notify_staff_of_conversion_failure(doc, error):
	recipients, users = staff_notification_targets()
	subject = _("{0} signed, but the consignor could not be created").format(doc.brand_name)
	from urllib.parse import quote

	from retail_consignor_management.site_url import public_url

	message = _(
		"<p><b>{0}</b> signed the consignment contract, but creating the Store Consignor failed.</p>"
		"<p>{1}</p>"
		"<p>Open the applicant and use <b>Retry consignor conversion</b> after fixing the problem.</p>"
		"<p><a href=\"{2}\">Open the Consignor Applicant</a></p>"
	).format(
		escape_html(doc.brand_name or ""),
		escape_html(str(error) or _("See the Error Log.")),
		escape_html(public_url("/app/consignor-applicant/" + quote(str(doc.name), safe=""))),
	)
	create_staff_notifications(users, subject, message, doc)
	if recipients and has_outgoing_email():
		try:
			frappe.sendmail(
				recipients=recipients,
				subject=subject,
				message=message,
				reference_doctype=doc.doctype,
				reference_name=doc.name,
			)
		except Exception:
			frappe.log_error(
				message=conversion_traceback(),
				title="Consignor Conversion Failure Notice Failed",
				reference_doctype=doc.doctype,
				reference_name=doc.name,
			)


def applicant_doc(doc):
	"""Use the controller methods even when a test double is a plain document."""
	cls = ConsignorApplicant
	if not callable(getattr(doc, "get_signed_contract_file", None)):
		doc.get_signed_contract_file = lambda: cls.get_signed_contract_file(doc)
	if not callable(getattr(doc, "copy_signed_contract", None)):
		doc.copy_signed_contract = lambda file, consignor: cls.copy_signed_contract(doc, file, consignor)
	if not callable(getattr(doc, "create_consignor", None)):
		doc.create_consignor = lambda: cls.create_consignor(doc)
	return doc


def retry_stuck_conversions():
	"""Idempotent: convert signed applicants that never became a Store Consignor."""
	converted = []
	for row in frappe.get_all(
		"Consignor Applicant",
		filters={"application_status": ["in", ["Contract Sent", "Contract Signed"]]},
		fields=["name", "signed_contract", "consignor_id", "application_status"],
		limit_page_length=0,
	):
		if row.get("consignor_id") or not (row.get("signed_contract") or "").strip():
			continue
		doc = applicant_doc(frappe.get_doc("Consignor Applicant", row.name))
		try:
			doc.create_consignor()
			converted.append(doc.name)
		except Exception:
			frappe.log_error(
				message=conversion_traceback(),
				title="Retry Consignor Conversion Failed",
				reference_doctype="Consignor Applicant",
				reference_name=doc.name,
			)
	return converted


@frappe.whitelist()
def retry_consignor_conversion(applicant):
	"""Staff: create or link the Store Consignor for a signed applicant."""
	from retail_consignor_management.permissions import is_consignment_manager

	if frappe.session.user == "Guest" or not is_consignment_manager():
		frappe.throw(_("Only Consignor Managers can retry consignor conversion."), frappe.PermissionError)
	doc = applicant_doc(frappe.get_doc("Consignor Applicant", applicant))
	if not frappe.has_permission("Consignor Applicant", "write", doc.name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if doc.application_status == "Consignor Created" and doc.get("consignor_id"):
		return {"ok": True, "already_created": True, "consignor": doc.consignor_id}
	if doc.application_status not in ("Contract Sent", "Contract Signed", "Consignor Created"):
		frappe.throw(_("Retry conversion after the contract is signed."))
	if not (doc.get("signed_contract") or "").strip():
		frappe.throw(_("Attach the signed contract before retrying conversion."))
	name = doc.create_consignor()
	return {"ok": True, "already_created": False, "consignor": name}


class ConsignorApplicant(Document):
	def before_insert(self):
		check_duplicate_email(self)
		application_photos.take_submitted_photos(self)

	def validate(self):
		"""Validate all fields and show all errors at once."""
		check_duplicate_email(self)
		validate_status_transition(self)
		validate_document(self)
		if self.is_new():
			set_chosen_locations(self)
		validate_locations(self)
		if self.get("contract_signed_on") and has_other_locations(self):
			frappe.throw(_("This contract is signed, so its locations can't change. Change them on the consignor."))
		# Notification conditions are restricted expressions, so store the result in a field.
		self.notification_email_available = 1 if has_outgoing_email() else 0

		protect_signing_fields(self)
		protect_staff_prefix(self)
		validate_staff_prefix(self)
		application_photos.check_photos(self)
		terms.check_step(self)
		if self.application_status in ("Contract Signed", "Consignor Created") and not self.get("contract_rent_per_location"):
			self.contract_rent_per_location = get_standard_rent()

		if self.application_status in ("Contract Signed", "Consignor Created") and (
			self.has_value_changed("application_status") or self.has_value_changed("signed_contract")
		):
			if not (self.get("signed_contract") or "").strip():
				frappe.throw(
					_("Attach the signed contract in Signed Contract before setting the status to {0}.").format(
						_(self.application_status)
					)
				)

	def after_insert(self):
		"""Save the photos, then notify only the addresses configured in Consignor Settings."""
		application_photos.save_submitted_photos(self)

		if frappe.flags.in_import or frappe.flags.in_patch or frappe.flags.in_install:
			return

		notification = None
		if frappe.db.exists("Notification", "New Consignor Application"):
			notification = frappe.get_doc("Notification", "New Consignor Application")
			if not notification.enabled:
				return

		# Creating a signed applicant changes its status later in this insert.
		# The original New notification only applied to applications received.
		if self.application_status != "Received":
			return

		configured = parse_notification_emails(
			frappe.db.get_single_value("Consignor Settings", "applicant_notification_email")
		)
		if configured and any(not EMAIL_RE.fullmatch(email) for email in configured):
			frappe.log_error(
				title="New Consignor Application Not Notified",
				message=(
					"No notification email was sent. Set a valid Applicant Notification Email "
					"in Consignor Settings (separate multiple addresses with commas)."
				),
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			return

		recipients, users = staff_notification_targets()
		if not recipients:
			frappe.log_error(
				title="New Consignor Application Not Notified",
				message=(
					"No notification email was sent. Set Applicant Notification Email in Consignor Settings, "
					"or enable a user with the Consignor Manager or Store Manager role."
				),
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			return

		try:
			from urllib.parse import quote

			if notification:
				context = {"doc": self}
				subject = frappe.render_template(notification.subject, context)
				message = frappe.render_template(notification.message, context)
			else:
				from frappe.utils import escape_html
				from retail_consignor_management.site_url import public_url

				subject = _("{0} has applied to be a Consignor").format(self.brand_name)
				message = "<p><b>{0}</b></p><p><a href=\"{1}\">{2}</a></p>".format(
					escape_html(_("New Consignor Application Received")),
					escape_html(public_url("/app/consignor-applicant/" + quote(str(self.name), safe=""))),
					escape_html(_("Review the application")),
				)
			create_staff_notifications(users, subject, message, self)
			if not self.notification_email_available:
				return
			queued = frappe.sendmail(
				recipients=recipients,
				subject=subject,
				message=message,
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			if not queued:
				raise RuntimeError("Frappe did not queue the new application notification.")
		except Exception:
			# Keep the applicant's submission even if the staff notification fails.
			frappe.log_error(
				message=frappe.get_traceback(),
				title="New Consignor Application Notification Failed",
				reference_doctype=self.doctype,
				reference_name=self.name,
			)

	def on_update(self):
		"""Handle status changes: share the terms, send contract or create consignor."""
		application_photos.make_photos_private(self)
		if self.has_value_changed("application_status"):
			if self.application_status == terms.STATUS:
				terms.on_step(self)
			elif self.application_status == "Contract Sent":
				self.send_contract_email()
			elif self.application_status in ("Contract Signed", "Consignor Created"):
				self.create_consignor_keeping_signature()

	def send_contract_email(self):
		"""Send the contract with its PDF and a private signing link, or raise so the save is rolled back."""
		from retail_consignor_management import contract_signing

		print_format = CONTRACT_PRINT_FORMAT
		if not frappe.db.exists("Print Format", print_format):
			frappe.throw(
				_("Contract was not sent. The Print Format {0} is missing.").format(print_format)
			)

		if not self.get("locations"):
			frappe.throw(_("Contract was not sent. Choose the consignor's Locations first, because the contract lists them with the rent."))
		if self.get("consignor_prefix"):
			assert_prefix_available(self.consignor_prefix, ignore_applicant=self.name)
		# Not signed yet, so a contract that is sent again has today's text and rent. The rent stays with this contract.
		terms = {"contract_has_old_rent": 0, "contract_rent_per_location": get_standard_rent()}
		self.update(terms)
		frappe.db.set_value(self.doctype, self.name, terms, update_modified=False)

		try:
			pdf_output = make_contract_pdf(self)
			if not pdf_output:
				raise RuntimeError("The print format returned an empty PDF.")
		except Exception:
			frappe.log_error(
				message=frappe.get_traceback(),
				title="Send Contract Email Failed",
				defer_insert=True,
			)
			frappe.throw(
				_("Contract was not sent. Failed to generate the contract PDF with Print Format {0}.").format(
					print_format
				)
			)

		if not has_outgoing_email():
			frappe.throw(
				_(
					"Contract was not sent. Configure a default outgoing Email Account, then send the contract again."
				)
			)

		# A new link every time the contract is sent; any earlier link stops working.
		token = contract_signing.issue_signing_token(self)
		signing_link = contract_signing.signing_link(token)
		context = {
			"first_name": self.first_name,
			"doc": self,
			"signing_link": signing_link,
			"signing_link_expiry_days": contract_signing.expiry_days(),
			"signing_link_expires_on": self.contract_signing_expires_on,
		}
		today_date = today()
		subject = f"{today_date} {self.brand_name} Contract for Review"
		try:
			if frappe.db.exists("Email Template", "Contract to New Consignor"):
				template = frappe.get_doc("Email Template", "Contract to New Consignor")
				source = template.response_html if template.use_html else template.response
				email_content = frappe.render_template(source, context)
			else:
				email_content = frappe.render_template(
					"<p>Hello {{ first_name }},</p><p>Your consignment contract is ready for review. "
					"Please contact us if you have any questions.</p>",
					context,
				)
			if signing_link not in email_content and escape_html(signing_link) not in email_content:
				# A customized template without the link still gets a working signing button.
				email_content += contract_signing.signing_link_html(signing_link, context["signing_link_expiry_days"])

			queued = frappe.sendmail(
				recipients=[self.email_id],
				subject=subject,
				message=email_content,
				attachments=[
					{
						"fname": f"{today_date}_{self.brand_name}_Contract.pdf",
						"fcontent": pdf_output,
					}
				],
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			if not queued:
				raise RuntimeError("Frappe did not queue the contract email.")
		except Exception:
			frappe.log_error(
				message=frappe.get_traceback(),
				title="Send Contract Email Failed",
				defer_insert=True,
			)
			frappe.throw(
				_(
					"Contract was not sent because the contract email could not be sent. "
					"The application status was not changed. Check the Error Log."
				)
			)

		frappe.msgprint(_("Contract email queued for {0}").format(self.email_id))

	def get_signed_contract_file(self):
		"""Return the uploaded signed contract belonging to this applicant."""
		url = (self.get("signed_contract") or "").strip()
		if not url:
			frappe.throw(
				_("Attach the signed contract in Signed Contract before creating or linking a Consignor.")
			)

		url = unquote(url)
		files = []
		if url.startswith(("/files/", "/private/files/")):
			files = frappe.get_all(
				"File",
				filters={"file_url": url},
				fields=["name", "attached_to_doctype", "attached_to_name", "owner", "is_folder"],
			)
		for f in files:
			if (
				not f.get("is_folder")
				and f.get("attached_to_doctype") == "Consignor Applicant"
				and f.get("attached_to_name") == self.name
			):
				return frappe.get_doc("File", f.name)

		# Frappe may attach a newly uploaded file only after the controller's on_update.
		for f in files:
			if (
				not f.get("is_folder")
				and not f.get("attached_to_doctype")
				and not f.get("attached_to_name")
				and f.get("owner") == frappe.session.user
			):
				file = frappe.get_doc("File", f.name)
				frappe.db.set_value(
					"File",
					file.name,
					{
						"attached_to_doctype": "Consignor Applicant",
						"attached_to_name": self.name,
						"attached_to_field": "signed_contract",
					},
					update_modified=False,
				)
				file = frappe.get_doc("File", f.name)
				return file

		frappe.throw(
			_("The signed contract file was not found on this application. Upload it again in Signed Contract.")
		)

	def create_consignor_keeping_signature(self):
		"""Create the consignor. After online signing, keep the signature if conversion fails."""
		if not self.flags.get("contract_signing"):
			return self.create_consignor()
		savepoint = "consignor_conversion"
		db = frappe.db
		started = False
		if hasattr(db, "savepoint"):
			try:
				db.savepoint(savepoint)
				started = True
			except Exception:
				started = False
		try:
			return self.create_consignor()
		except Exception as error:
			if started and hasattr(db, "rollback"):
				try:
					db.rollback(save_point=savepoint)
				except TypeError:
					pass
			frappe.log_error(
				message=conversion_traceback() or str(error),
				title="Consignor Conversion Failed After Signing",
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			if self.application_status == "Consignor Created":
				self.db_set("application_status", "Contract Signed", update_modified=False)
			notify_staff_of_conversion_failure(self, error)
			self.flags.conversion_failed = True
			return None

	def create_consignor(self):
		"""Create or link the Brand, Store Consignor, and portal User after the contract is signed."""
		file = self.get_signed_contract_file()
		if file.file_url.startswith("/files/"):
			file.is_private = 1
			file.save(ignore_permissions=True)
		signed_url = file.file_url
		if signed_url != self.get("signed_contract"):
			self.db_set("signed_contract", signed_url, update_modified=False)

		existing = frappe.db.get_value("Store Consignor", {"email_id": self.email_id}, "name")
		if existing:
			self.db_set("consignor_id", existing, update_modified=False)
			self.db_set("application_status", "Consignor Created", update_modified=False)
			if not frappe.db.get_value("Store Consignor", existing, "contract"):
				self.copy_signed_contract(file, existing)
			frappe.msgprint(_("Store Consignor with email {0} already exists.").format(self.email_id))
			return existing

		if not frappe.db.exists("Brand", self.brand_name):
			frappe.get_doc(
				{
					"doctype": "Brand",
					"brand": self.brand_name,
					"description": self.brand_description,
				}
			).insert(ignore_permissions=True)

		prefix = unique_prefix(
			self.brand_name,
			preferred=self.get("consignor_prefix"),
			ignore_applicant=self.name,
		)

		values = {
			"doctype": "Store Consignor",
			"prefix": prefix,
			"enabled": 1,
			"active_external_pos": 0,
		}
		for fieldname in (
			"address",
			"brand_description",
			"brand_name",
			"city",
			"email_id",
			"first_name",
			"instagram",
			"etsy",
			"facebook",
			"tiktok",
			"last_name",
			"notes",
			"phone_number",
			"postal_code",
			"province",
			"website",
			"bank_account_number",
			"bank_institution_number",
			"bank_transit_number",
			"company_name",
			"e_transfer_email",
			"gst",
			"gst_number",
			"payment_method",
			"consignor_category",
		):
			values[fieldname] = self.get(fieldname)
		rate = self.get("consignor_rate")
		values["locations"] = [{"location": row.location} for row in self.get("locations") or []]
		values["consignor_rate"] = 50 if rate is None or rate == "" else rate

		# Only link a new or existing website user; never change a staff account.
		user = None
		if frappe.db.exists("User", self.email_id):
			existing_user = frappe.get_doc("User", self.email_id)
			if existing_user.user_type == "Website User":
				user = existing_user
				if "Consignor" not in [r.role for r in user.roles]:
					user.add_roles("Consignor")
			else:
				frappe.msgprint(
					_("User {0} is a Desk user, so no portal user was linked.").format(self.email_id)
				)
		else:
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": self.email_id,
					"first_name": self.first_name,
					"last_name": self.last_name,
					"phone": self.phone_number,
					"send_welcome_email": 0,
					"user_type": "Website User",
					"roles": [{"role": "Consignor"}],
				}
			)
			user.insert(ignore_permissions=True)
			if has_outgoing_email():
				from retail_consignor_management.welcome import send_portal_welcome

				send_portal_welcome(user)

		if user and not frappe.db.exists("Store Consignor", {"portal_user": user.name}):
			values["portal_user"] = user.name
			values["cosignor_portal_access"] = 1

		consignor_doc = frappe.get_doc(values)
		consignor_doc.insert(ignore_permissions=True)
		self.copy_signed_contract(file, consignor_doc.name)

		self.db_set("consignor_id", consignor_doc.name, update_modified=False)
		self.db_set("application_status", "Consignor Created", update_modified=False)
		frappe.msgprint(_("Consignor '{0}' created successfully!").format(self.brand_name))
		return consignor_doc.name

	def copy_signed_contract(self, file, consignor):
		file.create_attachment_copy(
			"Store Consignor", consignor, attached_to_field="contract", ignore_permissions=True
		)
		frappe.db.set_value("Store Consignor", consignor, "contract", file.file_url, update_modified=False)
