# Copyright (c) 2026, Nardo and contributors
import frappe
from frappe.utils import cint

from retail_consignor_management import applicants, contract_signing
from retail_consignor_management import portal_lists as lists
from retail_consignor_management.applicant_links import social_url
from retail_consignor_management.locations import get_location_warehouses
from retail_consignor_management.outlets import get_label
from retail_consignor_management.portal import apply_portal_context
from retail_consignor_management.sku import get_link_code

no_cache = 1
ROUTE = "/consignor-applicants"
OPEN = "In progress"
SOCIALS = (("website", "Website"), ("instagram", "Instagram"), ("etsy", "Etsy"), ("facebook", "Facebook"), ("tiktok", "TikTok"))


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + ROUTE
		raise frappe.Redirect
	applicants.require("read")
	apply_portal_context(context, None)
	context.title = "Consignor Applicants"
	context.doc = None
	name = (frappe.form_dict.get("applicant") or "").strip()
	if name and not lists.is_export(context):
		get_detail(context, name)
	else:
		get_list(context)


def get_list(context):
	# Without a choice, show the applications that still need something.
	if frappe.form_dict.get("status") is None:
		frappe.form_dict["status"] = OPEN
	rows = applicants.get_rows()
	counts = {}
	for row in rows:
		counts[row.status] = counts.get(row.status, 0) + 1
	statuses = [*applicants.STATUS_ORDER, *sorted(set(counts) - set(applicants.STATUS_ORDER))]
	status = (frappe.form_dict.get("status") or "").strip()
	context.tabs = [
		frappe._dict(label=label, count=count, active=status == value, url=lists.make_url(ROUTE, {"status": value}, ("status",)))
		for label, value, count in [
			(OPEN, OPEN, sum(row.is_open for row in rows)),
			*((s, s, counts[s]) for s in statuses if counts.get(s)),
			("All", "", len(rows)),
		]
	]
	context.rows, _filtered = lists.apply(
		context, rows, path=ROUTE, kind="applicants", consignor=None,
		filters=[
			lists.search("search", "Search",
			             lambda r: [r.brand_name, r.person, r.email_id, r.phone_number], "Brand, person, email or phone"),
			lists.choice("status", "Status", [OPEN, *statuses], lambda r: [r.status, OPEN] if r.is_open else r.status),
			lists.choice("location", "Location", sorted({p for r in rows for p in r.places}), lambda r: r.places),
		] + lists.dates(lambda r: r.creation),
		columns=[
			lists.column("brand", "Brand", lambda r: r.brand_name),
			lists.column("person", "Applicant", lambda r: r.person),
			lists.column("email", "Email", lambda r: r.email_id),
			lists.column("locations", "Locations", lambda r: ", ".join(r.places)),
			lists.column("applied", "Applied on", lambda r: str(r.creation or "")[:10]),
			lists.column("status", "Status", lambda r: r.status),
			lists.column("next_step", "Next step", lambda r: r.next_step),
		],
		default_sort=("applied", "desc"),
		base_filters={"status": ""},
		keep_empty=("status",),
	)


def get_detail(context, name):
	doc = applicants.get_applicant(name)
	context.doc = doc
	context.title = doc.brand_name
	context.can_write = applicants.can_open("write")
	context.steps = applicants.get_steps(doc)
	context.actions = applicants.get_actions(doc) if context.can_write else []
	context.editable = context.can_write and doc.application_status in applicants.EDITABLE_STATUSES
	context.emails_muted = bool(frappe.are_emails_muted())
	context.signing_status = contract_signing.signing_status(doc)
	context.rate = applicants.get_rate(doc)
	context.chosen = [row.location for row in doc.get("locations") or []]
	# A store that closed since then stays visible while it is chosen.
	stores = get_location_warehouses() if context.editable else []
	context.stores = [(w, get_label(w)) for w in [*stores, *(c for c in context.chosen if c not in stores)]]
	context.categories = frappe.get_all("Consignor Category", pluck="name", order_by="name asc") if context.editable else []
	context.socials = [(label, doc.get(field), social_url(field, doc.get(field))) for field, label in SOCIALS if doc.get(field)]
	photos = [row.image for row in doc.get("product_photos") or [] if row.image]
	if doc.get("attach_product_image") and doc.attach_product_image not in photos:
		photos.append(doc.attach_product_image)
	context.photos = photos
	context.notes = applicants.get_notes(doc)
	context.open_in_desk = cint(frappe.db.get_value("User", frappe.session.user, "user_type") == "System User")
	context.consignor_link = None
	if doc.get("consignor_id") and frappe.db.exists("Store Consignor", doc.consignor_id):
		prefix = frappe.db.get_value("Store Consignor", doc.consignor_id, "prefix")
		context.consignor_link = get_link_code(doc.consignor_id, prefix)
