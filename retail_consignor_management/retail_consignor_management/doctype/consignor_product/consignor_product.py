# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from retail_consignor_management.permissions import is_consignment_manager, is_manager
from retail_consignor_management.pricing import apply_manual_price, set_consignor_price, sync_item_price
from retail_consignor_management.sku import with_consignor_code
from retail_consignor_management.variants import (
	decide_waiting_variants,
	get_barcode,
	get_item_attributes,
	is_ean,
	validate_variants,
)

PENDING = "Pending Manager Approval"
DEFAULT_UOM = "Unit"
# Consignors can edit their own products, but not these fields.
MANAGER_FIELDS = (
	"email_id",
	"qty_on_hand",
	"quantity_in_stock",
	"use_manual_pricing",
	"manual_price_override",
	"manual_discount_percent",
	"manual_discount_expiry",
	"discount_offered_by",
	"consignor_price",
	"consignor_rate",
	"online_url",
	"external_product_id",
)
STOCK_FIELDS = ("qty_on_hand", "quantity_in_stock")
PRICE_FIELDS = ("sale_price", "product_sell_price", "original_price")


def keeps_sku(doc):
	"""Keep existing SKUs of imported products exactly as printed on labels and used for syncing.
	Products imported from another system carry external_product_id, which only managers can set.
	Only products newly created in ERPNext receive the consignor prefix. Staff file imports
	also keep their SKUs."""
	return bool(doc.flags.keep_sku or (is_manager() and (doc.get("external_product_id") or frappe.flags.in_import)))


class ConsignorProduct(Document):
	def before_insert(self):
		# Before the product is named after its SKU. Products made before this rule keep their SKU.
		if self.product_sku and self.email_id and not keeps_sku(self):
			self.product_sku = with_consignor_code(self.product_sku, self.email_id)
		# Uppercase SKU rule: every new product gets its SKU in capital letters, including
		# imported SKUs kept as written. Runs before the product is named after its SKU.
		if self.product_sku:
			self.product_sku = self.product_sku.strip().upper()
		if not self.approval_status:
			self.approval_status = "Pending Manager Approval"
		if not self.status:
			self.status = self.approval_status

	def validate(self):
		from retail_consignor_management.product_photos import sync_photos

		sync_photos(self)
		check_rate_change(self)
		check_manager_changes(self)
		validate_variants(self)
		self.online_url = (self.online_url or "").strip() or None
		if self.online_url and not re.match(r"https?://[^\s<>\"']+$", self.online_url):
			frappe.throw(_("The website address must start with http:// or https://."))
		if not self.is_new() and self.email_id and self.product_sku and self.has_value_changed("product_sku") and not keeps_sku(self):
			self.product_sku = with_consignor_code(self.product_sku, self.email_id)
		if not 0 <= flt(self.discount_request) < 100:
			frappe.throw(_("The discount must be more than 0% and less than 100%."))
		# Default units come from ERPNext's setup wizard; drop them if the site lacks them.
		for fieldname in ("weight_unit", "dimensions_unit"):
			unit = self.get(fieldname)
			if unit and not frappe.db.exists("UOM", unit):
				self.set(fieldname, None)
		self.uom = get_uom(self)
		if self.email_id and not self.consignor_code:
			code = frappe.db.get_value("Store Consignor", self.email_id, "prefix")
			self.consignor_code = code or self.email_id
		if self.sale_price and not self.product_sell_price:
			self.product_sell_price = self.sale_price
		if self.product_sell_price and not self.sale_price:
			self.sale_price = self.product_sell_price
		if not self.original_price:
			self.original_price = self.product_sell_price
		apply_manual_price(self)
		set_consignor_price(self)
		if not self.product_description and self.description:
			self.product_description = self.description
		elif not self.description and self.product_description:
			self.description = self.product_description

	def on_update(self):
		"""Auto-create Item when product is approved."""
		if self.has_value_changed("approval_status") and self.approval_status == "Approved":
			self.create_item()
		if self.approval_status == "Approved" and self.get("item"):
			from retail_consignor_management.product_photos import sync_item_image

			sync_item_image(self)
		if self.has_variants and self.has_value_changed("approval_status") and self.approval_status != PENDING:
			decide_waiting_variants(self)
		# A product being linked to an existing Item for the first time keeps that Item's price.
		before = self.get_doc_before_save()
		if self.approval_status == "Approved" and before and before.get("item"):
			if self.has_value_changed("approval_status") or self.has_value_changed("product_sell_price"):
				sync_item_price(self.item, self.product_sell_price)

	def create_item(self):
		"""Create an ERPNext Item from this Consignor Product."""
		template = None
		if self.variant_of:
			main = frappe.db.get_value(
				"Consignor Product", self.variant_of, ["approval_status", "item", "product_image"], as_dict=True
			)
			template = main.item
			if main.approval_status != "Approved" or not template:
				frappe.throw(_("Approve the product {0} before its variants.").format(self.variant_of))
		# Check if Item already exists
		if frappe.db.exists("Item", self.product_sku):
			existing_item = frappe.get_doc("Item", self.product_sku)
			# Link it if not already linked
			if not self.get("item"):
				if bool(existing_item.has_variants) != bool(self.has_variants) or (
					self.variant_of and existing_item.variant_of != template
				):
					frappe.throw(
						_("Item {0} already exists in ERPNext with different variant settings. Use another SKU.").format(
							existing_item.name
						)
					)
				self.db_set("item", existing_item.name, update_modified=False)
				self.db_set("uom", existing_item.stock_uom, update_modified=False)
			frappe.msgprint(_("Item {0} already exists and has been linked.").format(self.product_sku))
			return existing_item.name

		# Get default item group from Stock Settings
		item_group = frappe.db.get_single_value("Stock Settings", "item_group")
		if not item_group:
			item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name", order_by="name asc")
		if not item_group:
			item_group = "Products"
			if not frappe.db.exists("Item Group", item_group):
				frappe.get_doc({
					"doctype": "Item Group",
					"item_group_name": item_group,
					"parent_item_group": "All Item Groups",
				}).insert(ignore_permissions=True)

		# Build Item document
		item_doc = frappe.get_doc({
			"doctype": "Item",
			"item_code": self.product_sku,
			"item_name": self.product_name,
			"item_group": item_group,
			"stock_uom": get_uom(self),
			"is_stock_item": 1,
			"include_item_in_manufacturing": 0,
			"brand": self.brand if self.brand and frappe.db.exists("Brand", self.brand) else None,
			"description": self.product_description or self.description or self.product_name,
			"image": self.product_image or (main.product_image if template else None),
			"has_variants": 1 if self.has_variants else 0,
			"variant_of": template,
		})
		if self.has_variants or template:
			for row in get_item_attributes(self):
				item_doc.append("attributes", row)

		# Add weight if specified
		if self.weight and self.weight_unit:
			item_doc.weight_per_unit = flt(self.weight)
			item_doc.weight_uom = self.weight_unit

		# Add barcode if specified
		barcode = get_barcode(self)
		if barcode:
			item_doc.append("barcodes", {
				"barcode": barcode,
				"barcode_type": "EAN" if is_ean(barcode) else "",
			})

		try:
			item_doc.insert(ignore_permissions=True)
			frappe.msgprint(_("Item {0} created successfully.").format(item_doc.name))
		except Exception as e:
			frappe.log_error(
				message=frappe.get_traceback(),
				title=_("Failed to create Item from Consignor Product {0}").format(self.name),
			)
			frappe.throw(_("Failed to create Item: {0}").format(str(e)))

		# Link Item to Consignor Product
		self.db_set("item", item_doc.name, update_modified=False)

		# Create Item Price if price list exists
		self._create_item_price(item_doc.name)

		return item_doc.name

	def _create_item_price(self, item_code):
		"""Create Item Price for the standard selling price list."""
		price = flt(self.product_sell_price or self.sale_price)
		if not price or self.has_variants:  # a template can't have a price
			return

		# Find the default selling price list
		price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
		if not price_list:
			price_list = frappe.db.get_value("Price List", {"selling": 1, "enabled": 1}, "name")
		if not price_list:
			return

		# Check if price already exists
		if frappe.db.exists("Item Price", {"item_code": item_code, "price_list": price_list}):
			return

		try:
			frappe.get_doc({
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": price_list,
				"price_list_rate": price,
			}).insert(ignore_permissions=True)
		except Exception:
			frappe.log_error(
				message=frappe.get_traceback(),
				title=_("Failed to create Item Price for {0}").format(item_code),
			)


def get_uom(doc):
	"""The unit of measure of a product: its Item's, or for a variant its main product's, which must be the same."""
	if doc.get("item"):
		uom = frappe.db.get_value("Item", doc.item, "stock_uom")
		if uom:
			return uom
	if doc.variant_of:
		main = frappe.db.get_value("Consignor Product", doc.variant_of, ["item", "uom"], as_dict=True)
		if main:
			uom = (main.item and frappe.db.get_value("Item", main.item, "stock_uom")) or main.uom
			if uom:
				return uom
	if doc.get("uom") and frappe.db.exists("UOM", doc.uom):
		return doc.uom
	if not frappe.db.exists("UOM", DEFAULT_UOM):
		frappe.get_doc({"doctype": "UOM", "uom_name": DEFAULT_UOM, "must_be_whole_number": 1}).insert(
			ignore_permissions=True
		)
	return DEFAULT_UOM


def check_rate_change(doc):
	"""A product can have its own rate. Only consignor managers set it."""
	before = doc.get_doc_before_save()
	rate = flt(doc.consignor_rate)
	if rate == flt(before.consignor_rate if before else 0):
		return
	if is_manager() and not is_consignment_manager():
		frappe.throw(_("Only consignor managers can change a product's rate."), frappe.PermissionError)
	# Old rows can hold a fraction (0.5 for 50%), so 1 or less would be read as one.
	if rate and not 1 < rate <= 100:
		frappe.throw(_("The rate must be more than 1% and at most 100%, or 0 to use the consignor's overall rate."))


def check_stock_change(doc):
	"""Drop-offs, returns, sales, adjustments and counts write stock directly, with a ledger entry.
	A quantity that arrives with the product itself has none, so only a consignor manager may send one."""
	if is_consignment_manager():
		return
	before = doc.get_doc_before_save() or {}
	if any(flt(doc.get(f)) != flt(before.get(f)) for f in STOCK_FIELDS):
		frappe.throw(_("Only consignor managers can change stock. Use an adjustment."), frappe.PermissionError)


def check_manager_changes(doc):
	"""Only managers approve products, or change stock. Others' price changes need approval."""
	if is_manager():
		check_stock_change(doc)
		return
	if doc.is_new():
		doc.approval_status = doc.status = PENDING
		for fieldname in MANAGER_FIELDS:
			if fieldname != "email_id":  # has_permission limits new products to the user's own
				doc.set(fieldname, None if fieldname in ("manual_discount_expiry", "discount_offered_by", "online_url", "external_product_id") else 0)
		return
	if doc.has_value_changed("approval_status") and doc.approval_status != PENDING:
		frappe.throw(_("Only managers can approve products."), frappe.PermissionError)
	for fieldname in MANAGER_FIELDS:
		if doc.has_value_changed(fieldname):
			frappe.throw(
				_("Only managers can change {0}.").format(doc.meta.get_label(fieldname)), frappe.PermissionError
			)
	if any(doc.has_value_changed(fieldname) for fieldname in PRICE_FIELDS):
		doc.approval_status = doc.status = PENDING
