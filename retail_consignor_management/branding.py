"""Site branding for Consignor emails, contracts and website pages.

Values come from Consignor Settings, then standard ERPNext Company, Address and
Website Settings records. Nothing is assumed for a new site.
"""

import json
import re
from urllib.parse import quote, urlencode

import frappe
from markupsafe import Markup, escape

SETTINGS = "Consignor Settings"
ADDRESS_FIELDS = ["name", "address_title", "address_line1", "address_line2", "city", "state", "pincode", "disabled"]


def text(value):
	return str(value).strip() if value is not None and str(value).strip() else ""


def setting(field):
	return text(frappe.db.get_single_value(SETTINGS, field))


def company_name():
	company = setting("company") or text(frappe.db.get_single_value("Global Defaults", "default_company"))
	if not company:
		companies = frappe.get_all("Company", pluck="name", order_by="creation asc", limit_page_length=2)
		if len(companies) == 1:
			company = companies[0]
	return company or ""


def web_url(value):
	value = text(value)
	if not value:
		return ""
	if re.match(r"^https?://", value, re.I):
		return value
	if re.match(r"^[a-z][a-z0-9+.-]*://", value, re.I) or value.lower().startswith(("javascript:", "data:", "mailto:")):
		return ""
	return "https://" + value


def display_url(value, keep_www=False):
	value = re.sub(r"^https?://", "", text(value), flags=re.I).rstrip("/")
	if not keep_www and value.lower().startswith("www."):
		value = value[4:]
	return value


def instagram_handle(value):
	value = text(value)
	match = re.search(r"instagram\.com/([^/?#]+)", value, re.I)
	if match:
		value = match.group(1)
	return value.lstrip("@").strip("/")


def join_words(values):
	values = [v for v in values if v]
	if len(values) <= 1:
		return "".join(values)
	return ", ".join(values[:-1]) + " and " + values[-1]


def format_address(address):
	if not address:
		return ""
	street = ", ".join(v for v in (text(address.get("address_line1")), text(address.get("address_line2"))) if v)
	place = " ".join(v for v in (text(address.get("city")), text(address.get("state")), text(address.get("pincode"))) if v)
	return ", ".join(v for v in (street, place) if v)


def company_addresses(company):
	if not company:
		return []
	names = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "link_doctype": "Company", "link_name": company},
		pluck="parent",
		order_by="creation asc",
	)
	result = []
	for name in dict.fromkeys(names or []):
		address = frappe.db.get_value("Address", name, ADDRESS_FIELDS, as_dict=True)
		if address and not address.get("disabled"):
			result.append(address)
	return result


def map_url(address):
	return "https://www.google.com/maps/search/?" + urlencode({"api": "1", "query": address.replace(",", "")}) if address else ""


def locations(company):
	rows = frappe.get_all(
		"Consignor Store Location",
		filters={"parent": SETTINGS, "parenttype": SETTINGS, "parentfield": "store_locations"},
		fields=["location_name", "location_code", "address", "location_address", "footer_order", "idx"],
		order_by="idx asc",
	)
	result = []
	for index, row in enumerate(rows or []):
		address = ""
		if row.get("address"):
			address = format_address(frappe.db.get_value("Address", row.get("address"), ADDRESS_FIELDS, as_dict=True))
		address = address or text(row.get("location_address"))
		name = text(row.get("location_name"))
		code = text(row.get("location_code"))
		if not (address or name or code):
			continue
		try:
			footer_order = int(row.get("footer_order") or 0)
		except (TypeError, ValueError):
			footer_order = 0
		result.append({
			"name": name,
			"code": code or name,
			"address": address,
			"map_url": map_url(address),
			"footer_order": footer_order or index + 1,
		})
	if rows:
		return result
	for index, address in enumerate(company_addresses(company)):
		formatted = format_address(address)
		if formatted:
			title = text(address.get("address_title"))
			result.append({
				"name": title,
				"code": title,
				"address": formatted,
				"map_url": map_url(formatted),
				"footer_order": index + 1,
			})
	return result


def get_branding():
	company = company_name()
	company_data = {}
	if company:
		company_data = frappe.db.get_value(
			"Company", company, ["company_name", "company_logo", "website", "phone_no", "email"], as_dict=True
		) or {}

	name = setting("site_brand_name")
	if not name:
		website_name = text(frappe.db.get_single_value("Website Settings", "app_name"))
		if website_name and website_name not in ("Frappe", "ERPNext"):
			name = website_name
	short = setting("brand_short_name") or name
	wordmark = short.upper()

	website = web_url(setting("brand_website_url") or company_data.get("website"))
	handle = instagram_handle(setting("brand_instagram"))

	logo = setting("brand_logo")
	print_logo = setting("brand_print_logo")
	standard_logo = (
		text(company_data.get("company_logo"))
		or text(frappe.db.get_single_value("Website Settings", "app_logo"))
	)
	logo = logo or standard_logo
	print_logo = print_logo or setting("brand_logo") or standard_logo

	stores = locations(company)
	heading = setting("store_locations_heading")
	ordered = sorted(stores, key=lambda row: row["footer_order"])
	footer_names = join_words([row["name"] for row in ordered])
	if heading:
		# Several locations that share a name are shown after that common heading.
		location_summary = " ".join(v for v in (heading, footer_names) if v)
	else:
		location_summary = footer_names

	website_display = display_url(website)
	footer = " · ".join(v for v in (name, location_summary, website_display) if v)

	# The contract email has always read the phone from the selected or default company.
	phone_company = setting("company") or text(frappe.db.get_single_value("Global Defaults", "default_company"))
	phone = ""
	if phone_company:
		phone = (company_data.get("phone_no") if phone_company == company else
		         frappe.db.get_value("Company", phone_company, "phone_no")) or ""

	legal = setting("legal_entity_name") or text(company_data.get("company_name"))
	if legal and name and (setting("legal_entity_name") or legal != name):
		legal_line = f"{legal} operating as {name}"
	else:
		legal_line = legal or name

	contacts = []
	link_style = 'style="color:#8a6d3b;text-decoration:none;font-weight:bold" rel="noopener noreferrer"'
	if phone:
		contacts.append(Markup(escape(phone)))
	if website:
		contacts.append(Markup('<a href="{0}" {1}>{2}</a>').format(website, Markup(link_style), website_display))
	instagram_url = "https://www.instagram.com/" + quote(handle, safe="._") + "/" if handle else ""
	if handle:
		contacts.append(Markup('<a href="{0}" {1}>@{2}</a>').format(instagram_url, Markup(link_style), handle))
	# Keep the original line break between the phone and the following links.
	if len(contacts) > 1 and phone:
		contact_html = contacts[0] + Markup(" &nbsp;|&nbsp;\n") + Markup(" &nbsp;|&nbsp;\n").join(contacts[1:])
	else:
		contact_html = Markup("\n") + Markup(" &nbsp;|&nbsp;\n").join(contacts)

	heading_html = html_text(heading)
	for store in stores:
		store["name_html"] = html_text(store["name"])
		store["address_html"] = html_text(store["address"])
	return {
		"heading_html": heading_html,
		"name": name,
		"short": short,
		"wordmark": wordmark,
		"signature": f"{short} Team" if short else "",
		"tagline": setting("brand_tagline"),
		"website": website,
		"website_display": website_display,
		"instagram": handle,
		"instagram_url": instagram_url,
		"logo": logo,
		"print_logo": print_logo,
		"legal": legal,
		"legal_line": legal_line,
		"phone": phone,
		"email": text(company_data.get("email")),
		"heading": heading,
		"locations": stores,
		"location_summary": location_summary,
		"location_codes": join_words([row["code"] for row in stores]),
		"footer": footer,
		"contacts": Markup(contact_html),
	}


def consignor_branding():
	"""Jinja helper."""
	return get_branding()


def update_website_context(context):
	"""Pass public branding to the Consignor portal and application form scripts."""
	try:
		path = frappe.request.path or ""
	except Exception:
		path = ""
	path = path or text(context.get("path"))
	if not path.startswith("/"):
		path = "/" + path
	if not path.startswith(("/consignor",)):
		return
	b = get_branding()
	public = {key: b[key] for key in ("name", "short", "wordmark", "footer", "logo")}
	payload = json.dumps(public).replace('<', chr(92) + 'u003c').replace('>', chr(92) + 'u003e').replace('&', chr(92) + 'u0026')
	script = '<script type="application/json" id="consignor-branding">' + payload + '</' + 'script>'
	return {"head_include": Markup(str(context.get("head_include") or "") + script), "no_cache": 1}


def brand_names():
	"""(brand name, short brand name), without loading locations."""
	name = setting("site_brand_name")
	if not name:
		website_name = text(frappe.db.get_single_value("Website Settings", "app_name"))
		if website_name and website_name not in ("Frappe", "ERPNext"):
			name = website_name
	return name, setting("brand_short_name") or name


def html_text(value):
	return Markup(str(escape(value or "")).replace("&#39;", "'"))
