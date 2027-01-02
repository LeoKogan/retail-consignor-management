# koganyyc01 / 2026-09-05 — consignor portal experience v1
# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import nowdate, flt, cint, getdate

from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.permissions import get_store_consignor_for_user, is_staff, is_manager, is_consignment_manager, is_associate, can_move_stock, is_consignor
from retail_consignor_management.sku import find_consignor, get_consignor_code, get_link_code, with_consignor_code
from retail_consignor_management.consignment_dropoff import get_default_store_warehouse
from retail_consignor_management.outlets import check_available, choose_outlet, get_holdings, transfer
from retail_consignor_management.stock import assert_no_pending_returns, has_pending_returns, adjust_product_stock, change_account_balance, create_ledger_entry
from retail_consignor_management.variants import create_variant, get_variants


def _cache_key():
	return "consignor_portal_pick:" + (frappe.session.user or "")


def list_store_consignors(include_status=False):
	if not is_staff():
		return []
	from retail_consignor_management.statuses import effective_status, get_status_colours

	fields = ["name", "brand_name", "prefix", "email_id", "consignor_status", "contract_status"]
	rows = frappe.get_all(
		"Store Consignor",
		fields=fields,
		order_by="name asc",
		# Get every row before filtering by status, so terminated consignors
		# cannot take the place of consignors that are still active.
		limit_page_length=0 if include_status else 500,
	)
	# Look up all colours together, rather than querying for each consignor.
	colours = get_status_colours() if rows else {}
	for row in rows:
		row["consignor_name"] = row.get("brand_name") or row.name
		row["consignor_code"] = row.get("prefix")
		row["email"] = row.get("email_id")
		row["link_code"] = get_link_code(row.name, row.prefix)
		status = effective_status(row)
		row["picker_status"] = status
		row["picker_colour"] = colours.get(status, "") if status else ""
	# Case-insensitive order by displayed name, including a leading "The".
	rows.sort(key=lambda row: (
		str(row["consignor_name"] or row.name).casefold(),
		str(row.get("consignor_code") or "").casefold(),
		str(row.name),
	))
	return rows


def _set_staff_consignor(name):
	if name and frappe.db.exists("Store Consignor", name):
		frappe.cache().set_value(_cache_key(), name, expires_in_sec=60 * 60 * 24 * 30)
		return name
	return None


def resolve_staff_consignor():
	"""Staff can impersonate a Store Consignor on the website (not Desk)."""
	if not is_staff():
		return get_store_consignor_for_user()
	picked = (frappe.form_dict.get("consignor") or "").strip()
	if picked:
		return _set_staff_consignor(find_consignor(picked))
	cached = frappe.cache().get_value(_cache_key())
	if cached and frappe.db.exists("Store Consignor", cached):
		return cached
	linked = get_store_consignor_for_user()
	if linked:
		return _set_staff_consignor(linked)
	return None


def get_portal_rights():
	"""What the logged-in person sees and does in the portal. The menu uses it too."""
	manager, staff, consignment_manager = is_manager(), is_staff(), is_consignment_manager()
	return {
		"can_approve": manager,
		"can_adjust": consignment_manager,
		"can_set_rate": consignment_manager,
		"can_create_return": can_move_stock(),
		"can_transfer": can_move_stock(),
		"can_send_reports": consignment_manager,
		# Applications hold personal data: only for those who can read them in Desk.
		"can_see_applicants": staff and bool(frappe.has_permission("Consignor Applicant", "read")),
		"can_see_ledger": manager or not staff,
		"can_see_sales": manager or not staff or "Sales Associate" in frappe.get_roles(),
		"can_create_product": manager or not staff,
	}


def get_show_terminated(remember=False):
	"""Staff choice to show terminated consignors, carried between portal pages."""
	if not is_staff():
		return False
	form = getattr(frappe, "form_dict", None) or {}
	key = "consignor_portal_show_terminated:" + (frappe.session.user or "")
	value = form.get("show_terminated")
	if value is not None or form.get("picker_filter"):
		show = str(value or "") == "1"
		if remember:
			frappe.cache().set_value(key, "1" if show else "0", expires_in_sec=60 * 60 * 24 * 30)
		return show
	return str(frappe.cache().get_value(key) or "") == "1"


def apply_portal_context(context, consignor):
	context.no_cache = 1
	context.retail_menu_page = True  # the menu, from Retail Store
	context.consignor_name = consignor
	context.sku_code = get_consignor_code(consignor) if consignor else None
	context.consignor_label = (
		(frappe.db.get_value("Store Consignor", consignor, "brand_name") or get_link_code(consignor, context.sku_code))
		if consignor else None
	)
	context.link_code = get_link_code(consignor, context.sku_code) if consignor else None
	context.is_staff = is_staff()
	context.is_manager = is_manager()
	context.is_associate = is_associate()
	context.portal_role = (
		"manager" if is_manager() else ("associate" if is_associate() else "consignor")
	)
	context.consignor_list = []
	if is_staff():
		# Every page with the consignor picker gets the same status colours and the
		# "Show terminated" checkbox. Terminated consignors stay hidden unless it is ticked,
		# except the one currently open.
		from retail_consignor_management.statuses import effective_status

		context.status_filter_enabled = True
		context.show_terminated = get_show_terminated(remember=True)
		for row in list_store_consignors(include_status=True):
			row["is_terminated"] = effective_status(row) == "Terminated"
			if not row["is_terminated"] or context.show_terminated or row.name == consignor:
				context.consignor_list.append(row)
	context.has_pending_returns = has_pending_returns(consignor) if consignor else False
	context.update(get_portal_rights())


def require_consignor_user():
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/consignor/home"
		raise frappe.Redirect
	if is_staff():
		return resolve_staff_consignor()
	if not is_consignor():
		frappe.throw(_("You need the Consignor role to use this portal."), frappe.PermissionError)
	consignor = get_store_consignor_for_user()
	if not consignor:
		frappe.throw(_("No Store Consignor is linked to your login. Ask staff to set portal_user."), frappe.PermissionError)
	return consignor


def _default_brand_for_consignor(consignor):
	brand_name = frappe.db.get_value("Store Consignor", consignor, "brand_name")
	if brand_name and frappe.db.exists("Brand", brand_name):
		return brand_name
	# fallback: any brand already used by this consignor, else create from brand_name
	existing = frappe.db.get_value("Consignor Product", {"email_id": consignor}, "brand")
	if existing:
		return existing
	name = brand_name or consignor
	if not frappe.db.exists("Brand", name):
		frappe.get_doc({"doctype": "Brand", "brand": name}).insert(ignore_permissions=True)
	return name


@frappe.whitelist()
def create_portal_user(store_consignor, email=None, send_welcome=1):
	"""Staff helper: create a Website User with role Consignor and link portal_user."""
	if not is_staff():
		frappe.throw(_("Only staff can create a portal user."), frappe.PermissionError)

	doc = frappe.get_doc("Store Consignor", store_consignor)
	email = (email or doc.email_id or "").strip()
	if not email:
		frappe.throw(_("Set an email on Store Consignor or pass email."))

	if doc.portal_user:
		frappe.throw(_("This consignor already has portal user {0}.").format(doc.portal_user))

	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
		if user.user_type != "Website User":
			frappe.throw(_("User {0} already exists and is not a Website User.").format(email))
	else:
		first = (doc.first_name or doc.brand_name or email.split("@")[0])[:140]
		user = frappe.get_doc({
			"doctype": "User",
			"email": email,
			"first_name": first,
			"send_welcome_email": 0,
			"user_type": "Website User",
		})
		user.append("roles", {"role": "Consignor"})
		user.insert(ignore_permissions=True)
		if frappe.utils.cint(send_welcome):
			from retail_consignor_management.welcome import send_portal_welcome

			send_portal_welcome(user)

	if "Consignor" not in [r.role for r in user.roles]:
		user.append("roles", {"role": "Consignor"})
		user.save(ignore_permissions=True)

	doc.db_set("portal_user", user.name)
	return {"user": user.name, "store_consignor": doc.name}


@frappe.whitelist()
def create_product(
	product_name, product_sku=None, sale_price=None, retail_price=None, description=None,
	barcode=None, options=None, variants=None, sell_online=0, photo_count=0,
):
	"""Create a product, with its variants if it has options. Everything waits for approval."""
	from retail_consignor_management.product_photos import check_count

	check_count(cint(photo_count))
	return _create_product(product_name, product_sku, sale_price, retail_price, description, barcode, options, variants, sell_online)


def _create_product(
	product_name, product_sku=None, sale_price=None, retail_price=None, description=None,
	barcode=None, options=None, variants=None, sell_online=0, keep_sku=False,
):
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	if not (product_name or "").strip():
		frappe.throw(_("Product name is required."))
	sku = (product_sku or "").strip()
	if not sku:
		frappe.throw(_("SKU is required."))
	if not keep_sku:
		sku = with_consignor_code(sku, consignor)
	if frappe.db.exists("Consignor Product", sku):
		frappe.throw(_("SKU {0} is already used.").format(sku))
	desc = (description or "").strip()
	if not desc:
		frappe.throw(_("Description is required."))
	if sale_price in (None, "") and retail_price in (None, ""):
		frappe.throw(_("Retail price is required."))
	price = flt(sale_price if sale_price not in (None, "") else retail_price)
	sc = frappe.db.get_value(
		"Store Consignor",
		consignor,
		["prefix"],
		as_dict=True,
	)
	brand = _default_brand_for_consignor(consignor)
	options, variants = frappe.parse_json(options) or [], frappe.parse_json(variants) or []
	if options and not variants:
		frappe.throw(_("Add at least one variant."))
	if len(variants) > MAX_VARIANTS:
		frappe.throw(_("A product can have up to {0} variants at once.").format(MAX_VARIANTS))
	# desc validated above
	doc = frappe.get_doc({
		"doctype": "Consignor Product",
		"email_id": consignor,
		"product_name": product_name,
		"product_sku": sku,
		"consignor_code": (sc.prefix if sc else None) or consignor,
		"consignor_prefix": (sc.prefix if sc else None),
		"brand": brand,
		"product_sell_price": price or 0,
		"sale_price": price or 0,
		"description": desc,
		"product_description": desc,
		"qty_on_hand": 0,
		"quantity_in_stock": 0,
		"approval_status": "Pending Manager Approval",
		"status": "Pending Manager Approval",
		"active": 0,
		"can_be_sold_online": cint(sell_online),
		"product_barcode": (barcode or "").strip() or None if not options else None,
		"has_variants": 1 if options else 0,
		"variant_options": [{"option_name": name} for name in options],
	})
	doc.flags.keep_sku = keep_sku
	doc.insert()
	for row in variants if options else []:
		_add_variant(doc, row, keep_sku)
	return {"name": doc.name, "approval_status": doc.approval_status}


MAX_VARIANTS = 100


def _add_variant(main, row, keep_sku=False):
	sku, barcode = (row.get("sku") or "").strip(), (row.get("barcode") or "").strip()
	if not sku:
		frappe.throw(_("Each variant needs its own SKU."))
	if not keep_sku:
		sku = with_consignor_code(sku, main.email_id)
	if frappe.db.exists("Consignor Product", sku):
		frappe.throw(_("SKU {0} is already used.").format(sku))
	if flt(row.get("price")) <= 0:
		frappe.throw(_("Give variant {0} a price above zero.").format(sku))
	if barcode and (
		frappe.db.exists("Consignor Product", {"product_barcode": barcode})
		or frappe.db.exists("Item Barcode", {"barcode": barcode})
	):
		frappe.throw(_("Barcode {0} is already used.").format(barcode))
	return create_variant(main, row.get("values"), sku, flt(row.get("price"), 2), barcode, keep_sku)


@frappe.whitelist(methods=["POST"])
def add_variant(product, values, sku, price, barcode=None):
	"""Add a variant to an existing product with variants."""
	doc = _get_product(product)
	if is_staff() and not is_manager():
		frappe.throw(_("Only consignors and managers can add variants."), frappe.PermissionError)
	if not doc.has_variants:
		frappe.throw(_("{0} has no variants.").format(doc.product_name))
	values = frappe.parse_json(values)
	variant = _add_variant(doc, {"values": values, "sku": sku, "price": price, "barcode": barcode})
	return {"name": variant.name, "approval_status": variant.approval_status}


@frappe.whitelist()
def approve_product(product, approval_status="Approved"):
	"""Staff: set product approval_status to Approved or Rejected."""
	if not is_manager():
		frappe.throw(_("Only store managers can approve products."), frappe.PermissionError)
	if approval_status not in ("Approved", "Rejected", "Pending Manager Approval"):
		frappe.throw(_("Invalid approval status"))
	doc = frappe.get_doc("Consignor Product", product)
	doc.approval_status = approval_status
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "approval_status": doc.approval_status}


@frappe.whitelist()
def attach_product_photo(product, file_url, caption=None, as_main=0):
	from retail_consignor_management.product_photos import attach_legacy

	return attach_legacy(product, file_url, caption, as_main)


@frappe.whitelist(methods=["POST"])
def set_sell_online(product, sell_online):
	"""The consignor chooses whether a product is also sold on the store's website. It needs no new review."""
	doc = _get_product(product)
	if is_staff() and not is_manager():
		frappe.throw(_("Only consignors and managers can change this."), frappe.PermissionError)
	if doc.variant_of:
		frappe.throw(_("Choose this on the main product."))
	doc.can_be_sold_online = cint(sell_online)
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "sell_online": doc.can_be_sold_online}


@frappe.whitelist(methods=["POST"])
def set_online_url(product, url=None):
	"""Staff: save the page of a product on the website, or clear it once it is offline."""
	if not is_manager():
		frappe.throw(_("Only store managers can change the website address."), frappe.PermissionError)
	doc = _get_product(product)
	if url and (doc.variant_of or doc.approval_status != "Approved" or not doc.can_be_sold_online):
		frappe.throw(_("Only an approved product that is chosen for the website can have a website address."))
	doc.online_url = url
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "url": doc.online_url}


@frappe.whitelist()
def update_product(product, product_name=None, retail_price=None, description=None):
	"""Consignor: update their product. Changes require re-approval."""
	consignor = require_consignor_user()
	doc = frappe.get_doc("Consignor Product", product)
	if not is_staff() and doc.email_id != consignor:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if is_staff() and not is_manager():
		frappe.throw(_("Only store managers and consignor managers can edit products."), frappe.PermissionError)

	changed = False
	if product_name and product_name != doc.product_name:
		doc.product_name = product_name
		changed = True
	if retail_price is not None:
		price = flt(retail_price)
		if price != flt(doc.sale_price):
			doc.sale_price = price
			doc.product_sell_price = price
			doc.original_price = price
			# The daily job works out any age discount again from the new price.
			doc.discount_percent = 0
			doc.discount_tier_applied = None
			changed = True
	if description and description != doc.description:
		doc.description = description
		doc.product_description = description
		changed = True

	if changed:
		doc.approval_status = "Pending Manager Approval"
		doc.status = "Pending Manager Approval"
		doc.save()

	return {"name": doc.name, "approval_status": doc.approval_status}


def _get_product(product):
	consignor = require_consignor_user()
	doc = frappe.get_doc("Consignor Product", product)
	if not is_staff() and doc.email_id != consignor:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return doc


def _with_variants(doc):
	"""A discount on a main product is for all its variants."""
	return [doc, *(get_variants(doc.name) if doc.has_variants else [])]


def _apply_discount(doc, percent, expiry, offered_by):
	doc.discount_offered_by = offered_by
	doc.use_manual_pricing = 1
	doc.manual_price_override = 0
	doc.manual_discount_percent = percent
	doc.manual_discount_expiry = expiry
	doc.discount_request, doc.discount_request_expiry = 0, None


@frappe.whitelist(methods=["POST"])
def set_product_discount(product, percent, expiry=None, offered_by="Store"):
	"""A manager's discount applies at once. A consignor's waits, and the product keeps selling at its price.

	offered_by is for managers, who can also enter a discount that the consignor asked them for."""
	if offered_by not in ("Store", "Consignor"):
		frappe.throw(_("Choose who gives the discount: the store or the consignor."))
	doc = _get_product(product)
	if is_staff() and not is_manager():
		frappe.throw(_("Only consignors and managers can discount a product."), frappe.PermissionError)
	percent, expiry = flt(percent, 2), expiry or None
	if not 0 < percent < 100:
		frappe.throw(_("The discount must be more than 0% and less than 100%."))
	if expiry and getdate(expiry) < getdate(nowdate()):
		frappe.throw(_("The last day of the discount can't be in the past."))
	for each in _with_variants(doc):
		if is_manager():
			_apply_discount(each, percent, expiry, offered_by)
		else:
			each.discount_request, each.discount_request_expiry = percent, expiry
		each.save()
	return {"name": doc.name, "applied": is_manager(), "price": doc.product_sell_price}


@frappe.whitelist(methods=["POST"])
def respond_to_discount(product, action):
	"""Manager: approve or decline the discount a consignor asked for."""
	if not is_manager():
		frappe.throw(_("Only managers can approve discounts."), frappe.PermissionError)
	doc = _get_product(product)
	if not flt(doc.discount_request):
		frappe.throw(_("There is no discount waiting for approval."))
	if action not in ("approve", "decline"):
		frappe.throw(_("Invalid action"))
	for each in _with_variants(doc):
		if not flt(each.discount_request):
			continue
		if action == "approve":
			if each.discount_request_expiry and getdate(each.discount_request_expiry) < getdate(nowdate()):
				frappe.throw(_("The requested last day has passed. Decline it, or set a new discount."))
			_apply_discount(each, flt(each.discount_request), each.discount_request_expiry, "Consignor")
		else:
			each.discount_request, each.discount_request_expiry = 0, None
		each.save()
	return {"name": doc.name, "price": doc.product_sell_price}


@frappe.whitelist(methods=["POST"])
def end_product_discount(product):
	"""Manager: go back to the original price. Consignor: withdraw a request."""
	doc = _get_product(product)
	if is_staff() and not is_manager():
		frappe.throw(_("Only consignors and managers can discount a product."), frappe.PermissionError)
	for each in _with_variants(doc):
		if is_manager():
			each.use_manual_pricing = each.manual_price_override = each.manual_discount_percent = 0
			each.manual_discount_expiry = each.discount_offered_by = None
		each.discount_request, each.discount_request_expiry = 0, None
		each.save()
	return {"name": doc.name, "price": doc.product_sell_price}


@frappe.whitelist(methods=["POST"])
def set_product_rate(product, rate=None):
	"""Consignor manager: this product's own rate for new sales. Blank goes back to the overall rate."""
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can change a product's rate."), frappe.PermissionError)
	doc = _get_product(product)
	doc.consignor_rate = flt(rate, 2)
	doc.save()
	return {"name": doc.name, "rate": get_consignor_rate(doc)}


@frappe.whitelist()
def create_dropoff(items, dropoff_date=None, notes=None, location_name=None, outlet=None, delivery_date=None):
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	from retail_consignor_management.retail_consignor_management.doctype.consignor_dropoff.consignor_dropoff import parse_delivery_date

	# Older callers send the chosen date as dropoff_date; never fill in a date the consignor didn't enter.
	delivery = parse_delivery_date(delivery_date if delivery_date is not None else dropoff_date)
	assert_no_pending_returns(consignor)
	if isinstance(items, str):
		items = frappe.parse_json(items)
	if not items:
		frappe.throw(_("Add at least one item."))
	rows = []
	for row in items:
		product = row.get("product")
		if not product:
			frappe.throw(_("Each consignor stock drop-off item needs a product."))
		prod = frappe.get_doc("Consignor Product", product)
		if not is_staff() and prod.email_id != consignor:
			frappe.throw(_("Product is not yours."), frappe.PermissionError)
		if (prod.approval_status or "") != "Approved":
			frappe.throw(_("Only Approved products can be dropped off."))
		rows.append({
			"product": product,
			"item_description": row.get("item_description") or prod.product_name or product,
			"quantity": row.get("quantity") or 1,
			"estimated_value": row.get("estimated_value") or flt(prod.sale_price or prod.product_sell_price) * cint(row.get("quantity") or 1),
			"condition": row.get("condition") or "Good",
		})
	doc = frappe.get_doc({
		"doctype": "Consignor Dropoff",
		"naming_series": "DROP-.YYYY.-",
		"consignor": consignor,
		"dropoff_date": str(delivery),
		"delivery_date": delivery,
		"status": "Created",
		"notes": notes,
		"location_name": location_name,
		"custom_target_warehouse": choose_outlet(outlet),
		"items_section": rows,
	})
	doc.insert()
	return {"name": doc.name}


def _own_portal_dropoff(dropoff):
	consignor = require_consignor_user()
	# Lock the record so a send and an edit can't cross each other.
	frappe.db.get_value("Consignor Dropoff", dropoff, "name", for_update=True)
	doc = frappe.get_doc("Consignor Dropoff", dropoff)
	if not consignor or doc.consignor != consignor:
		frappe.throw(_("This consignor stock drop-off is not yours."), frappe.PermissionError)
	if doc.docstatus != 0 or doc.status != "Created":
		frappe.throw(_("This consignor stock drop-off has already been sent and can no longer be changed."), frappe.PermissionError)
	return doc


@frappe.whitelist(methods=["POST"])
def send_dropoff(dropoff):
	"""The consignor sends a saved drop-off to the store for review."""
	doc = _own_portal_dropoff(dropoff)
	from retail_consignor_management.retail_consignor_management.doctype.consignor_dropoff.consignor_dropoff import parse_delivery_date

	parse_delivery_date(doc.get("delivery_date"))
	doc.status = "Sent"
	if doc.get("workflow_state"):
		doc.workflow_state = "Sent"
	doc.save()
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist(methods=["POST"])
def update_dropoff(dropoff, delivery_date=None, notes=None, quantities=None):
	"""The consignor edits a drop-off before sending it."""
	doc = _own_portal_dropoff(dropoff)
	from retail_consignor_management.retail_consignor_management.doctype.consignor_dropoff.consignor_dropoff import parse_delivery_date

	delivery = parse_delivery_date(delivery_date)
	doc.delivery_date = delivery
	doc.dropoff_date = str(delivery)
	if notes is not None:
		doc.notes = notes
	if quantities is not None:
		if isinstance(quantities, str):
			quantities = frappe.parse_json(quantities)
		rows = doc.get("items_section") or []
		if not isinstance(quantities, list) or len(quantities) != len(rows):
			frappe.throw(_("Enter a quantity for every product."))
		kept = []
		for row, value in zip(rows, quantities):
			try:
				qty = int(str(value).strip())
			except (TypeError, ValueError):
				frappe.throw(_("Enter a whole quantity for every product."))
			if qty < 0:
				frappe.throw(_("Consignor Stock Drop-off quantity cannot be negative."))
			if qty:
				old_qty = cint(row.quantity)
				if old_qty and row.get("estimated_value"):
					row.estimated_value = flt(row.estimated_value) * qty / old_qty
				row.quantity = qty
				kept.append(row)
		if not kept:
			frappe.throw(_("Add at least one item."))
		if len(kept) != len(rows):
			doc.set("items_section", kept)
	doc.save()
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist()
def approve_dropoff(dropoff, status="Received"):
	"""Staff review a sent dropoff; receiving it increases stock via controller."""
	from retail_consignor_management.retail_consignor_management.doctype.consignor_dropoff.consignor_dropoff import REVIEW_STATUSES

	# Keep accepting the values older pages sent.
	legacy = {"Accepted": "Received", "Completed": "Received", "Approved": "Received"}
	cancelling = status == "Cancelled"
	status = legacy.get(status, status)
	if not is_staff():
		frappe.throw(_("Only store staff can review consignor stock drop-offs."), frappe.PermissionError)
	if not cancelling and status not in REVIEW_STATUSES:
		frappe.throw(_("Invalid consignor stock drop-off status"))
	if status != "On Hold" and not is_manager():
		frappe.throw(_("Only store managers can approve consignor stock drop-offs."), frappe.PermissionError)
	doc = frappe.get_doc("Consignor Dropoff", dropoff)
	doc.flags.ignore_permissions = True
	if cancelling:
		if doc.docstatus == 1:
			doc.workflow_state = "Cancelled"
			doc.cancel()
		elif doc.docstatus == 0:
			doc.workflow_state = "Rejected" if doc.get("workflow_state") else None
			doc.status = "Rejected"
			doc.submit()
		return {"name": doc.name, "status": doc.status}
	if doc.docstatus == 1:
		if doc.status == status:
			return {"name": doc.name, "status": doc.status}
		frappe.throw(_("This consignor stock drop-off has already been reviewed."))
	if doc.docstatus == 2:
		frappe.throw(_("This consignor stock drop-off is cancelled."))
	if doc.status not in ("Sent", "On Hold"):
		frappe.throw(_("Only a Sent or On Hold consignor stock drop-off can be reviewed."))
	doc.status = status
	if doc.get("workflow_state"):
		doc.workflow_state = status
	if status == "On Hold":
		if is_manager():
			doc.flags.ignore_permissions = True
		else:
			doc.flags.ignore_permissions = False
		doc.save()
	else:
		if status in ("Received", "Received Adjusted"):
			doc.received_by = frappe.session.user
		doc.submit()
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist()
def create_return(items, return_date=None, remarks=None, outlet=None):
	"""A consignor manager creates a return; status becomes Pending Approval."""
	if not can_move_stock():
		frappe.throw(_("Only store managers and consignor managers can create consignor stock returns."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	if isinstance(items, str):
		items = frappe.parse_json(items)
	if not items:
		frappe.throw(_("Add at least one item."))
	rows = []
	for row in items:
		product = row.get("product")
		product_name = None
		if product and frappe.db.exists("Consignor Product", product):
			prod = frappe.get_doc("Consignor Product", product)
			if prod.email_id != consignor:
				frappe.throw(_("Product is not yours."), frappe.PermissionError)
			product_name = prod.product_name
		rows.append({
			"product": product,
			"product_name": product_name,
			"qty": row.get("qty") or 1,
			"reason": row.get("reason"),
		})
	outlet = choose_outlet(outlet)
	wanted = {}
	for row in rows:
		wanted[row["product"]] = wanted.get(row["product"], 0) + cint(row["qty"])
	check_available(wanted, outlet)

	doc = frappe.get_doc({
		"doctype": "Consignor Return",
		"naming_series": "RET-.YYYY.-",
		"consignor": consignor,
		"return_date": return_date or nowdate(),
		"return_warehouse": outlet or get_default_store_warehouse(),
		"status": "Pending Approval",
		"remarks": remarks,
		"items": rows,
	})
	doc.insert(ignore_permissions=True)
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist()
def respond_to_return(return_name, action):
	"""A consignor manager approves or rejects a pending return."""
	if not can_move_stock():
		frappe.throw(_("Only store managers and consignor managers can approve or reject consignor stock returns."), frappe.PermissionError)
	doc = frappe.get_doc("Consignor Return", return_name)
	if doc.status not in ("Draft", "Pending Approval"):
		frappe.throw(_("This consignor stock return is already {0}.").format(_(doc.status)))
	action = (action or "").lower()
	if action == "approve":
		doc.status = "Approved"
	elif action == "reject":
		doc.status = "Rejected"
	else:
		frappe.throw(_("Action must be approve or reject"))
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "status": doc.status}



@frappe.whitelist()
def create_inventory_adjustment(items, notes=None, posting_date=None, warehouse=None, reason=None):
	"""Staff: adjust qty for one or more products; each line posts a ledger entry.

	The store pays the consignor for Lost and Damage. Found takes that payment back. Correction
	only changes the quantity.
	"""
	from retail_consignor_management.consignment_dropoff import get_consignor_rate, post_quantity_changes
	from retail_consignor_management.losses import get_found_amount, get_loss_amount

	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can post inventory adjustments."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	notes = (notes or "").strip()
	if not notes:
		frappe.throw(_("A note is required for adjustments."))
	if isinstance(items, str):
		items = frappe.parse_json(items)
	if not items:
		frappe.throw(_("Add at least one product line."))
	if reason and reason not in ("Lost", "Damage", "Found", "Correction"):
		frappe.throw(_("Choose why the quantity changes."))

	outlet = choose_outlet(warehouse)
	posted, changes, removed = [], [], {}
	for row in items:
		product = row.get("product")
		qty_delta = cint(row.get("qty_delta") or 0)
		if not product:
			frappe.throw(_("Each adjustment line needs a product."))
		if qty_delta == 0:
			continue
		prod = frappe.get_doc("Consignor Product", product)
		if prod.email_id != consignor:
			frappe.throw(_("Product {0} does not belong to this consignor.").format(product), frappe.PermissionError)
		if qty_delta < 0:
			removed[product] = removed.get(product, 0) - qty_delta
		adjust_product_stock(product, qty_delta)
		changes.append((prod, qty_delta))
		label = prod.product_name or product
		adj_type = reason or ("Add" if qty_delta > 0 else "Damage" if "damage" in notes.lower() else "Lost")
		amount, remarks = 0, f"{notes} · {label}"
		if adj_type in ("Lost", "Damage"):
			if qty_delta > 0:
				frappe.throw(_("Lost and damaged products lower the quantity. Use a quantity below zero."))
			amount = get_loss_amount(prod, -qty_delta)
			remarks += " · paid by the store"
		elif adj_type == "Found":
			if qty_delta < 0:
				frappe.throw(_("Found products raise the quantity. Use a quantity above zero."))
			adj_type, amount = "Lost", get_found_amount(prod, qty_delta)
			remarks += " · found again, payment taken back"
		elif adj_type == "Correction":
			adj_type = "Adjustment"
		entry = create_ledger_entry(
			consignor=consignor,
			entry_type=adj_type,
			qty=qty_delta,
			amount=amount,
			reference_doctype="Consignor Product",
			reference_name=product,
			remarks=remarks,
			posting_date=posting_date or nowdate(),
			consignor_rate=get_consignor_rate(prod) if amount else None,
			outlet=outlet,
		)
		if amount:
			change_account_balance(consignor, amount)
		posted.append({"product": product, "qty_delta": qty_delta, "amount": amount, "ledger": entry})

	if not posted:
		frappe.throw(_("Add at least one product with a non-zero qty change."))
	check_available(removed, outlet)
	stock_entries = post_quantity_changes(changes, outlet, _("Consignment adjustment: {0}").format(notes))
	return {"count": len(posted), "entries": posted, "stock_entries": stock_entries}


@frappe.whitelist(methods=["POST"])
def create_inventory_count(items, notes=None, warehouse=None, pay_missing=1):
	"""Set stock to the counted quantities and record every count in the ledger, even without a difference.

	With outlets, a count is of one outlet and leaves the others as they are.
	The store pays the consignor for what is missing, unless pay_missing is off.
	"""
	from retail_consignor_management.consignment_dropoff import get_consignor_rate, post_quantity_changes
	from retail_consignor_management.losses import get_loss_amount

	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can post inventory counts."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	if isinstance(items, str):
		items = frappe.parse_json(items)
	if not items:
		frappe.throw(_("Add at least one product line."))

	notes = (notes or "").strip()
	outlet = choose_outlet(warehouse)
	holdings = get_holdings([row.get("product") for row in items]) if outlet else {}
	seen, changes = set(), []
	for row in items:
		product, counted = row.get("product"), str(row.get("counted") or "0").strip()
		if row.get("counted") in (None, "") or not counted.isdecimal():
			frappe.throw(_("Enter the counted quantity as a whole number for each product."))
		if product in seen:
			frappe.throw(_("Product {0} is listed twice.").format(product))
		seen.add(product)
		prod = frappe.get_doc("Consignor Product", product)
		if prod.email_id != consignor:
			frappe.throw(_("Product {0} does not belong to this consignor.").format(product), frappe.PermissionError)
		counted, expected = cint(counted), holdings[product].get(outlet, 0) if outlet else cint(prod.qty_on_hand)
		if counted != expected:
			adjust_product_stock(product, counted - expected)
			changes.append((prod, counted - expected))
		remarks = f"{prod.product_name or product}: counted {counted}, expected {expected}"
		amount = 0
		if counted < expected and cint(pay_missing):
			amount = get_loss_amount(prod, expected - counted)
			remarks += " · missing, paid by the store"
		create_ledger_entry(
			consignor=consignor,
			entry_type="Inventory Count",
			qty=counted - expected,
			amount=amount,
			consignor_rate=get_consignor_rate(prod) if amount else None,
			reference_doctype="Consignor Product",
			reference_name=product,
			remarks=f"{remarks} · {notes}" if notes else remarks,
			outlet=outlet,
		)
		if amount:
			change_account_balance(consignor, amount)
	stock_entries = post_quantity_changes(changes, outlet, _("Consignment inventory count"))
	return {"count": len(items), "stock_entries": stock_entries}


@frappe.whitelist(methods=["POST"])
def transfer_stock(items, from_outlet, to_outlet, notes=None):
	"""Move a consignor's products from one outlet to another."""
	if not can_move_stock():
		frappe.throw(_("Only store managers and consignor managers can transfer stock."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	source, target = choose_outlet(from_outlet), choose_outlet(to_outlet)
	if not source:
		frappe.throw(_("Turn on stock posting in Consignor Settings to use outlets."))
	quantities = {}
	for row in frappe.parse_json(items) or []:
		product, qty = row.get("product"), str(row.get("qty") or "").strip()
		if not qty.isdecimal() or not cint(qty):
			frappe.throw(_("Enter a whole number above zero for each product."))
		if frappe.db.get_value("Consignor Product", product, "email_id") != consignor:
			frappe.throw(_("Product {0} does not belong to this consignor.").format(product), frappe.PermissionError)
		quantities[product] = quantities.get(product, 0) + cint(qty)
	if not quantities:
		frappe.throw(_("Add at least one product line."))
	return {"stock_entry": transfer(quantities, source, target, (notes or "").strip())}


APPLY_ROUTE = "/consignor-applicant"
APPLY_LABEL = "Apply to consign"


def _nav_label(item):
	return getattr(item, "label", None) or (item.get("label") if isinstance(item, dict) else None)


def _nav_url(item):
	return getattr(item, "url", None) or (item.get("url") if isinstance(item, dict) else None)


def add_apply_link(context):
	"""Put Apply to consign on the website top bar and footer, including the login page."""
	items = list(context.get("top_bar_items") or [])
	if not any(_nav_url(item) == APPLY_ROUTE or _nav_label(item) == APPLY_LABEL for item in items):
		items.append({"label": APPLY_LABEL, "url": APPLY_ROUTE, "right": 1})
	context["top_bar_items"] = items
	footer = list(context.get("footer_items") or [])
	if not any(_nav_url(item) == APPLY_ROUTE or _nav_label(item) == APPLY_LABEL for item in footer):
		footer.append({"label": APPLY_LABEL, "url": APPLY_ROUTE})
	context["footer_items"] = footer


def update_website_context(context):
	"""Website portals (employees + consignors): Use site brand, not Label Creator."""
	add_apply_link(context)
	path = ""
	try:
		path = frappe.request.path or ""
	except Exception:
		path = ""
	if not (path == "/consignor" or path.startswith("/consignor/") or path.startswith("/consignor-") or path.startswith("/consignor_")):
		return
	from markupsafe import escape
	from retail_consignor_management.branding import brand_names

	site_brand, short_brand = brand_names()
	context["brand_html"] = escape(site_brand)
	try:
		staff_filter = is_staff() and get_show_terminated()
	except Exception:
		staff_filter = False
	if staff_filter:
		from markupsafe import Markup

		previous = context.get("head_include") or ""
		context["head_include"] = Markup(str(previous) + '<meta name="consignor-show-terminated" content="1">')
	user = frappe.session.user
	if user and user != "Guest" and not is_staff() and set(frappe.get_roles(user)).intersection(("Consignor", "Consignor User")):
		from markupsafe import Markup

		# Frappe renders the banner at the top of every website page, including pages
		# without the shared menu. Keep any existing site banner below this title.
		label = (short_brand.upper() + " CONSIGNOR PORTAL") if short_brand else "CONSIGNOR PORTAL"
		title = Markup(
			'<header class="cx-portal-header"><a href="/consignor/home" class="cx-portal-title">'
			"{0}</a></header>"
		).format(label)
		existing = context.get("banner_html") or ""
		context["banner_html"] = title + Markup(existing)
		classes = context.get("body_class") or ""
		context["body_class"] = (str(classes) + " cx-consignor-user").strip()
		context["no_cache"] = 1
	# Top-bar "Products" from Website Settings is shop chrome — hide on portals
	context["top_bar_items"] = [
		i for i in (context.get("top_bar_items") or [])
		if (getattr(i, "label", None) or (i.get("label") if isinstance(i, dict) else None)) != "Products"
	]


@frappe.whitelist(methods=["POST"])
def import_products(create=0, only=None, sell_online=0):
	"""Check an uploaded product file, or create its products.

	In our own template one bad row stops the whole file. A Shopify export is taken as it is: products that
	don't fit are skipped with a reason, and `only` lists the SKUs to create.
	"""
	from retail_consignor_management.order_import import read_rows
	from retail_consignor_management.product_import import match_products
	from retail_consignor_management.shopify_import import is_shopify_file, read_shopify

	if is_staff() and not is_manager():
		frappe.throw(_("Only consignors and managers can create products."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	upload = frappe.request.files.get("file")
	if not upload:
		frappe.throw(_("Choose a file first."))
	rows, error = read_rows(upload.filename, upload.stream, max_bytes=15 * 1024 * 1024, max_rows=20000)
	# Staff bring in products that already have labels, so their SKUs stay as they are.
	keep_sku = is_manager()
	if not error and is_shopify_file(rows):
		products, skipped = read_shopify(rows, consignor, keep_sku)
		if cint(create):
			wanted = set(frappe.parse_json(only) or [])
			products = [p for p in products if p["sku"] in wanted]
			_create_products([{**p, "sell_online": cint(sell_online)} for p in products], keep_sku)
		return {"shopify": 1, "products": products, "skipped": skipped, "errors": [], "created": cint(create)}
	products, errors = ([], [error]) if error else match_products(rows, consignor, keep_sku)
	if errors:
		return {"products": [], "errors": errors}
	if cint(create):
		_create_products(products, keep_sku)
	return {"products": products, "errors": [], "created": cint(create)}


def _create_products(products, keep_sku=False):
	for product in products:
		if product["existing"]:
			main = _get_product(product["sku"])
			for variant in product["variants"]:
				_add_variant(main, variant, keep_sku)
		else:
			_create_product(
				product["name"], product["sku"], retail_price=product["price"], description=product["description"],
				barcode=product["barcode"], options=product["options"], variants=product["variants"],
				sell_online=product.get("sell_online"), keep_sku=keep_sku,
			)


@frappe.whitelist(methods=["POST"])
def copy_shopify_picture(product, url):
	"""Copy one picture of an imported product from Shopify's server."""
	from retail_consignor_management.shopify_import import download_picture
	from retail_consignor_management.product_photos import check_count, current_photos, editable_product, verify_image

	doc = editable_product(product)
	check_count(len(current_photos(doc)) + 1)
	filename, content = download_picture(url)
	verify_image(content)
	picture = frappe.get_doc({
		"doctype": "File",
		"file_name": filename,
		"attached_to_doctype": "Consignor Product",
		"attached_to_name": doc.name,
		"is_private": 0,
		"content": content,
	}).insert(ignore_permissions=True)
	return attach_product_photo(doc.name, picture.file_url)


@frappe.whitelist(methods=["POST"])
def read_order_file(order_type, outlet=None):
	"""Read an uploaded SKU and Qty file into order lines. Nothing is saved."""
	from retail_consignor_management.order_import import match_rows, read_rows

	if order_type not in ("Dropoff", "Return"):
		frappe.throw(_("Invalid order type"))
	if order_type == "Return" and not can_move_stock():
		frappe.throw(_("Only store managers and consignor managers can create consignor stock returns."), frappe.PermissionError)
	consignor = require_consignor_user()
	if not consignor:
		frappe.throw(_("Pick a consignor first."))
	upload = frappe.request.files.get("file")
	if not upload:
		frappe.throw(_("Choose a file first."))
	rows, error = read_rows(upload.filename, upload.stream)
	if error:
		return {"items": [], "errors": [error]}
	items, errors = match_rows(rows, consignor, order_type, choose_outlet(outlet) if order_type == "Return" else None)
	return {"items": [] if errors else items, "errors": errors}
