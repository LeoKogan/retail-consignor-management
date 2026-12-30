# Copyright (c) 2026, Nardo and contributors
"""The signed contract on a Store Consignor: a private file for that consignor and staff."""

import frappe
from frappe import _

from retail_consignor_management.permissions import (
	get_store_consignor_for_user,
	is_consignment_manager,
	is_consignor,
	is_manager,
	is_staff,
)
from retail_consignor_management.sku import find_consignor

EXTENSIONS = (".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png")


def get_contract_file(consignor, file_url):
	"""The File of this consignor. Identical uploads share one address, so match the consignor first."""
	name = file_url and (
		frappe.db.get_value(
			"File",
			{"file_url": file_url, "attached_to_doctype": "Store Consignor", "attached_to_name": consignor},
			"name",
		)
		or frappe.db.get_value("File", {"file_url": file_url}, "name")
	)
	return frappe.get_doc("File", name) if name else None


def make_private(consignor, file_url):
	"""Anyone with the address can open a public file, so move a public contract. Returns its address."""
	if not (file_url or "").startswith("/files/"):
		return file_url
	file = get_contract_file(consignor, file_url)
	if not file:
		return file_url
	file.is_private = 1
	file.save(ignore_permissions=True)
	return file.file_url


@frappe.whitelist(methods=["POST"])
def save_contract(consignor, file_url):
	"""Consignor manager: use an uploaded private file as the consignor's signed contract."""
	if not is_consignment_manager():
		frappe.throw(_("Only consignor managers can add a contract."), frappe.PermissionError)
	file = get_contract_file(consignor, file_url)
	if not file or file.attached_to_doctype != "Store Consignor" or file.attached_to_name != consignor:
		frappe.throw(_("Upload the contract for this consignor first."))
	if not (file.file_name or "").lower().endswith(EXTENSIONS):
		frappe.throw(_("The contract must be a PDF, Word document or picture."))
	doc = frappe.get_doc("Store Consignor", consignor)
	doc.contract = file.file_url
	doc.save()
	return {"consignor": consignor}


@frappe.whitelist(methods=["GET"])
def download_contract(consignor=None):
	"""Consignors always get their own contract, whichever consignor is asked for."""
	if not is_staff():
		consignor = get_store_consignor_for_user() if is_consignor() else None
	else:
		consignor = find_consignor(consignor)
	file_url = consignor and frappe.db.get_value("Store Consignor", consignor, "contract")
	file = get_contract_file(consignor, file_url)
	if not file:
		frappe.throw(_("There is no contract to download."), frappe.DoesNotExistError)
	frappe.local.response.filename = file.file_name
	frappe.local.response.filecontent = file.get_content()
	frappe.local.response.type = "download"


def has_file_permission(doc, ptype=None, user=None):
	"""Consignor contracts and applicant files stay with staff and the owning consignor."""
	user = user or frappe.session.user
	attached_dt = doc.get("attached_to_doctype")
	attached_name = doc.get("attached_to_name")
	if attached_dt == "Consignor Applicant":
		return is_staff(user)
	if attached_dt == "Store Consignor":
		if is_staff(user):
			allowed = True
		elif is_consignor(user):
			consignor = get_store_consignor_for_user(user)
			allowed = bool(consignor) and attached_name == consignor
		else:
			allowed = False
		if not allowed:
			return False
		if ptype in ("read", "select") or is_manager(user):
			return True
		return not frappe.db.exists(
			"Store Consignor", {"name": attached_name, "contract": doc.get("file_url")}
		)
	if ptype in ("read", "select") or attached_dt != "Store Consignor" or is_manager(user):
		return True
	return not frappe.db.exists(
		"Store Consignor", {"name": attached_name, "contract": doc.get("file_url")}
	)
