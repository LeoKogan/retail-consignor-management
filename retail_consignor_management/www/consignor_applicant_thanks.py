# Copyright (c) 2026, Nardo and contributors
"""Guest-accessible thank-you page after a consignor application is submitted."""

from retail_consignor_management.assets import set_asset_context

no_cache = 1


def get_context(context):
	set_asset_context(context)
	context.no_cache = 1
	context.no_breadcrumbs = 1
	context.show_sidebar = 0
	context.title = "Thank you for your application"
	from markupsafe import escape
	from retail_consignor_management.branding import brand_names

	context.brand_html = escape(brand_names()[0])
	return context
