# Copyright (c) 2026, Nardo and contributors
"""Public page where a Consignor applicant reads and signs the contract from a private link."""

import frappe

from retail_consignor_management.assets import set_asset_context
from retail_consignor_management import contract_signing

no_cache = 1


def get_context(context):
	set_asset_context(context)
	context.no_cache = 1
	context.no_breadcrumbs = 1
	context.show_sidebar = 0
	context.title = "Sign your consignment contract"
	token = (frappe.form_dict.get("token") or "").strip()
	context.token = token
	context.update(contract_signing.page_state(token))
	return context
