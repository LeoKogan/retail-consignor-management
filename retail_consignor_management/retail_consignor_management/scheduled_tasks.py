"""Scheduled tasks for Retail Consignor Management."""

import frappe
from frappe.utils import cint, getdate, date_diff, today

from retail_consignor_management.outlets import get_holdings
from retail_consignor_management.pricing import MANUAL, end_expired_manual_prices, sync_item_price


def process_consignment_pricing():
	"""
	Daily job to process tiered discounts and expiry status.

	- Updates days_on_floor for all active products
	- Applies tiered discounts based on settings
	- Updates expiry status and sends notifications
	"""
	settings = frappe.get_single("Consignor Settings")
	end_expired_manual_prices()

	products = frappe.get_all(
		"Consignor Product",
		filters={
			"approval_status": "Approved",
			"expiry_status": ["in", ["Active", "Expiring Soon"]],
			"dropoff_date": ["is", "set"],
		},
		fields=["name", "email_id", "product_name", "original_price", "product_sell_price",
				"dropoff_date", "expiry_date", "days_on_floor", "discount_percent",
				"expiry_status", "expiry_notified", "discount_tier_applied", "qty_on_hand", "item"],
	)

	discount_tiers = []
	if settings.enable_tiered_discounts:
		discount_tiers = frappe.get_all(
			"Consignor Discount Tier",
			filters={"parent": "Consignor Settings", "apply_automatically": 1},
			fields=["days_on_floor", "discount_percent"],
			order_by="days_on_floor desc",
		)

	today_date = getdate(today())

	for product in products:
		try:
			update_product_pricing_and_expiry(
				product, settings, discount_tiers, today_date
			)
		except Exception:
			frappe.log_error(
				title=f"Consignment pricing failed for {product.name}",
				message=frappe.get_traceback(),
			)

	frappe.db.commit()


def update_product_pricing_and_expiry(product, settings, discount_tiers, today_date):
	"""Update a single product's pricing and expiry status."""
	updates = {}
	dropoff = getdate(product.dropoff_date)
	days = date_diff(today_date, dropoff)

	if days != product.days_on_floor:
		updates["days_on_floor"] = days

	expired = False

	# Check expiry
	if product.expiry_date:
		expiry = getdate(product.expiry_date)
		days_until_expiry = date_diff(expiry, today_date)

		if days_until_expiry < 0:
			expired = True
			if product.expiry_status != "Expired":
				updates["expiry_status"] = handle_expiry_action(product, settings) or "Expired"
		elif days_until_expiry <= settings.expiry_warning_days:
			if product.expiry_status != "Expiring Soon":
				updates["expiry_status"] = "Expiring Soon"
			if not product.expiry_notified:
				send_expiry_warning(product, days_until_expiry)
				updates["expiry_notified"] = 1
		else:
			if product.expiry_status != "Active":
				updates["expiry_status"] = "Active"

	# Apply tiered discount, unless a manager set the price
	is_manual = product.get("discount_tier_applied") == MANUAL
	if not expired and not is_manual and discount_tiers and product.original_price:
		applicable_tier = None
		for tier in discount_tiers:
			if days >= tier.days_on_floor:
				applicable_tier = tier
				break

		if applicable_tier:
			new_discount = applicable_tier.discount_percent
			tier_label = f"{applicable_tier.days_on_floor} days - {int(new_discount)}%"

			if product.discount_percent != new_discount:
				new_price = product.original_price * (1 - new_discount / 100)
				updates["product_sell_price"] = round(new_price, 2)
				updates["discount_percent"] = new_discount
				updates["discount_tier_applied"] = tier_label

				if settings.discount_notification:
					send_discount_notification(product, new_discount, new_price)

	if updates:
		frappe.db.set_value("Consignor Product", product.name, updates)
		if "product_sell_price" in updates:
			sync_item_price(product.get("item"), updates["product_sell_price"])


def handle_expiry_action(product, settings):
	"""Handle expired product based on settings. Return its final status, if not Expired."""
	action = settings.expiry_action

	if action == "Notify Only":
		send_expiry_notification(product)
	elif action == "Auto Return":
		return create_auto_return(product)
	elif action == "Auto Donate":
		mark_as_donated(product, settings.donation_discount_percent)
		return "Donated"
	elif action == "Auto Discount":
		apply_final_discount(product, settings.donation_discount_percent)


def send_expiry_warning(product, days_until_expiry):
	"""Send email warning about upcoming expiry."""
	consignor = frappe.get_doc("Store Consignor", product.email_id)
	if not consignor.email_id:
		return

	frappe.sendmail(
		recipients=[consignor.email_id],
		subject=f"Consignment Expiring Soon: {product.product_name}",
		message=f"""
		<p>Hello {consignor.first_name or 'Consignor'},</p>
		<p>Your consigned item <strong>{product.product_name}</strong> (SKU: {product.name})
		will expire in <strong>{days_until_expiry} days</strong>.</p>
		<p>Please contact us if you would like to:</p>
		<ul>
			<li>Pick up the item</li>
			<li>Extend the consignment period</li>
			<li>Authorize a price reduction</li>
			<li>Donate the item</li>
		</ul>
		<p>If we don't hear from you, the item will be processed according to our policy.</p>
		""",
		now=True,
	)


def send_expiry_notification(product):
	"""Send email that item has expired."""
	consignor = frappe.get_doc("Store Consignor", product.email_id)
	if not consignor.email_id:
		return

	frappe.sendmail(
		recipients=[consignor.email_id],
		subject=f"Consignment Expired: {product.product_name}",
		message=f"""
		<p>Hello {consignor.first_name or 'Consignor'},</p>
		<p>Your consigned item <strong>{product.product_name}</strong> (SKU: {product.name})
		has reached the end of its consignment period.</p>
		<p>Please contact us to arrange pickup or discuss next steps.</p>
		""",
		now=True,
	)


def send_discount_notification(product, discount_percent, new_price):
	"""Send email about automatic price reduction."""
	consignor = frappe.get_doc("Store Consignor", product.email_id)
	if not consignor.email_id:
		return

	frappe.sendmail(
		recipients=[consignor.email_id],
		subject=f"Price Reduced: {product.product_name}",
		message=f"""
		<p>Hello {consignor.first_name or 'Consignor'},</p>
		<p>As per our tiered pricing policy, your item <strong>{product.product_name}</strong>
		(SKU: {product.name}) has been reduced by {int(discount_percent)}%.</p>
		<p><strong>Original Price:</strong> ${product.original_price:.2f}<br>
		<strong>New Price:</strong> ${new_price:.2f}</p>
		<p>The store gives this discount, so you are still paid your share of the full price.</p>
		<p>This helps ensure your items sell before the consignment period ends.</p>
		""",
		now=True,
	)


def create_auto_return(product):
	"""Create a return for the stock on hand, for the consignor to approve."""
	qty = cint(product.qty_on_hand)
	if qty <= 0:
		return None
	# One return for each outlet that holds the product.
	held = {outlet: at for outlet, at in get_holdings([product.name])[product.name].items() if at > 0}
	for outlet, at_outlet in (held or {None: qty}).items():
		frappe.get_doc({
			"doctype": "Consignor Return",
			"naming_series": "RET-.YYYY.-",
			"consignor": product.email_id,
			"return_date": today(),
			"return_warehouse": outlet,
			"status": "Pending Approval",
			"items": [{
				"product": product.name,
				"product_name": product.product_name,
				"qty": at_outlet,
				"reason": "Consignment Period Expired",
			}],
		}).insert(ignore_permissions=True)
	return "Returned"


def mark_as_donated(product, final_discount_percent):
	"""Mark product as donated."""
	frappe.db.set_value("Consignor Product", product.name, {
		"expiry_status": "Donated",
		"discount_percent": final_discount_percent,
		"product_sell_price": 0,
	})


def apply_final_discount(product, final_discount_percent):
	"""Apply final discount to expired product."""
	if product.original_price:
		new_price = product.original_price * (1 - final_discount_percent / 100)
		frappe.db.set_value("Consignor Product", product.name, {
			"product_sell_price": round(new_price, 2),
			"discount_percent": final_discount_percent,
			"discount_tier_applied": f"Final - {int(final_discount_percent)}%",
		})
		sync_item_price(product.get("item"), new_price)
