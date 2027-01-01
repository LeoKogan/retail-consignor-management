# Copyright (c) 2026, Nardo and contributors
"""Desk PDF downloads that do not fetch assets from the public site URL."""

import frappe

from retail_consignor_management.print_assets import inline_page_assets

APP_MODULE = "Retail Consignor Management"


def is_app_print(doctype, print_format=None):
	if print_format:
		module = frappe.db.get_value("Print Format", print_format, "module")
		if module == APP_MODULE:
			return True
	try:
		return frappe.get_meta(doctype).module == APP_MODULE
	except Exception:
		return False


def render_pdf(doctype, name, print_format=None, doc=None, no_letterhead=0, language=None, letterhead=None, **kwargs):
	from frappe.utils.pdf import get_pdf
	from frappe.utils.print_utils import get_print

	html = get_print(
		doctype,
		name,
		print_format,
		doc=doc,
		no_letterhead=no_letterhead,
		letterhead=letterhead,
		as_pdf=False,
	)
	return get_pdf(inline_page_assets(html))


def _monthly_print_format():
	from retail_consignor_management.report_stock import PRINT_FORMAT

	return PRINT_FORMAT


@frappe.whitelist(allow_guest=True)
def download_pdf(
	doctype: str,
	name: str,
	format: str | None = None,
	doc=None,
	no_letterhead=0,
	language: str | None = None,
	letterhead: str | None = None,
	pdf_generator=None,
	style: str | None = None,
	settings: str | None = None,
):
	"""Same Desk download as Frappe, with local assets inlined for this app's prints."""
	if doctype == "Consignor Sales Report" and (not format or format == _monthly_print_format()):
		from frappe.utils.print_format import download_pdf as frappe_download_pdf

		from retail_consignor_management.report_stock import PRINT_FORMAT, permitted_print

		report = frappe.get_doc(doctype, name)
		with permitted_print(report):
			return frappe_download_pdf(
				doctype,
				name,
				format=PRINT_FORMAT,
				doc=report,
				no_letterhead=no_letterhead,
				language=language,
				letterhead=letterhead,
				pdf_generator=None,
				style=style,
				settings=settings,
			)

	if not is_app_print(doctype, format):
		from frappe.utils.print_format import download_pdf as frappe_download_pdf

		return frappe_download_pdf(
			doctype,
			name,
			format=format,
			doc=doc,
			no_letterhead=no_letterhead,
			language=language,
			letterhead=letterhead,
			pdf_generator=pdf_generator,
			style=style,
			settings=settings,
		)

	from frappe.utils.print_format import validate_print_permission

	doc = doc or frappe.get_doc(doctype, name)
	validate_print_permission(doc)
	pdf_file = render_pdf(
		doctype,
		name,
		print_format=format,
		doc=doc,
		no_letterhead=no_letterhead,
		letterhead=letterhead,
	)
	frappe.local.response.filename = "{name}.pdf".format(name=str(name).replace(" ", "-").replace("/", "-"))
	frappe.local.response.filecontent = pdf_file
	frappe.local.response.type = "pdf"
