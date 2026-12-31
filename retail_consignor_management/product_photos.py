# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt
"""Ordered pictures of a Consignor Product. The first one is always the main picture."""

import io
import json
import os

import frappe
from frappe import _

from retail_consignor_management.permissions import is_manager, is_staff

DOCTYPE = "Consignor Product"
MAX_PHOTOS = 10
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 30_000_000
MAX_SIDE = 2000
MAX_PENDING_UPLOADS = 20
EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
FORMATS = ("JPEG", "PNG", "WEBP", "GIF")


def ordered_photos(main, rows):
	"""Main picture first, then the other pictures in their saved order, without duplicates."""
	captions = {}
	for row in rows or []:
		url = row.get("image")
		if url and (url not in captions or not captions[url]):
			captions[url] = row.get("caption")
	urls = ([main] if main else []) + list(captions)
	return [{"image": url, "caption": captions.get(url)} for url in dict.fromkeys(urls) if url]


def current_photos(doc):
	return ordered_photos(doc.get("product_image"), doc.get("photos") or [])


def urls_of(photos):
	return [p.get("image") for p in photos or []]


def check_count(count):
	if count > MAX_PHOTOS:
		frappe.throw(_("A product can have up to {0} pictures.").format(MAX_PHOTOS))


def write_photos(doc, photos, reuse=True):
	"""Set both the ordered child table and the main image field."""
	existing = {}
	if reuse:
		for row in doc.get("photos") or []:
			existing.setdefault(row.get("image"), row)
	rows = []
	for idx, photo in enumerate(photos, 1):
		row = existing.pop(photo["image"], None)
		if row is not None:
			row["caption"] = photo.get("caption")
			row["idx"] = idx
			rows.append(row)
		else:
			rows.append({"image": photo["image"], "caption": photo.get("caption")})
	doc.set("photos", [])
	for idx, row in enumerate(rows, 1):
		# Existing child documents keep their names; only new pictures create rows.
		added = doc.append("photos", row)
		added["idx"] = idx
	doc.product_image = photos[0]["image"] if photos else None


def sync_photos(doc):
	"""Keep Desk edits, imports and portal edits consistent."""
	before = None if doc.is_new() else doc.get_doc_before_save()
	main = doc.get("product_image") or None
	rows = doc.get("photos") or []

	if not before:
		photos = current_photos(doc)
		old = []
	else:
		old = current_photos(before)
		old_main = before.get("product_image") or None
		old_rows = urls_of(before.get("photos"))
		new_rows = urls_of(rows)
		main_changed = main != old_main
		rows_changed = new_rows != old_rows

		if doc.flags.get("portal_photo_order"):
			photos = ordered_photos(None, rows)
		elif main_changed and not rows_changed:
			# Staff changed Main Photo in Desk.
			photos = ordered_photos(
				main,
				[p for p in old if p["image"] != main and (main or p["image"] != old_main)],
			)
			if main:
				captions = {p["image"]: p.get("caption") for p in old}
				photos[0]["caption"] = captions.get(main)
		elif rows_changed and not main_changed:
			# Staff reordered, added or removed rows in the Photos table.
			retained_main = old_main if old_main and old_main not in old_rows else None
			photos = ordered_photos(retained_main, rows)
		else:
			photos = current_photos(doc)

	old_urls = urls_of(old)
	new_urls = urls_of(photos)
	added = [url for url in new_urls if url not in old_urls]
	if len(photos) > MAX_PHOTOS:
		# Older products may already have more. Keep their pictures, but allow no additions.
		if not before or added or len(photos) > len(old):
			check_count(len(photos))

	if added and not is_staff() and frappe.session.user not in (None, "", "Administrator"):
		for url in added:
			validate_stored_photo(doc, url, allow_unattached=True)

	stored = [(r.get("image"), r.get("caption") or None) for r in rows]
	desired = [(p["image"], p.get("caption") or None) for p in photos]
	if stored != desired:
		write_photos(doc, photos)
	if (doc.get("product_image") or None) != (photos[0]["image"] if photos else None):
		doc.product_image = photos[0]["image"] if photos else None


def clean_image(raw, filename=None):
	"""Check the actual image and return clean bytes and an extension."""
	if not raw:
		frappe.throw(_("Choose a picture to upload."))
	if len(raw) > MAX_BYTES:
		frappe.throw(_("Each picture must be {0} MB or smaller.").format(MAX_BYTES // 1024 // 1024))
	if filename is not None and os.path.splitext(str(filename))[1].lower() not in EXTENSIONS:
		frappe.throw(_("Use a JPG, PNG, WebP or GIF picture."))

	from PIL import Image, ImageOps

	try:
		image = Image.open(io.BytesIO(raw), formats=FORMATS)
		if image.width * image.height > MAX_PIXELS:
			raise ValueError("too many pixels")
		image.draft("RGB", (MAX_SIDE, MAX_SIDE))
		image = ImageOps.exif_transpose(image)
		image.thumbnail((MAX_SIDE, MAX_SIDE))
		output = io.BytesIO()
		transparent = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
		if transparent:
			image = image.convert("RGBA")
			transparent = image.getchannel("A").getextrema()[0] < 255
		if transparent:
			image.save(output, "PNG", optimize=True)
			return output.getvalue(), "png"
		image.convert("RGB").save(output, "JPEG", quality=88, optimize=True)
		return output.getvalue(), "jpg"
	except Exception:
		frappe.throw(_("This picture could not be read, or it has too many pixels. Use a JPG, PNG, WebP or GIF picture."))


def read_stored(file):
	if (file.get("file_size") or 0) > MAX_BYTES:
		frappe.throw(_("Each picture must be {0} MB or smaller.").format(MAX_BYTES // 1024 // 1024))
	content = file.get_content()
	if isinstance(content, str):
		content = content.encode()
	return content


def validate_stored_photo(doc, url, allow_unattached=False):
	"""Only files uploaded to this product can become its pictures."""
	if not isinstance(url, str) or not url.startswith(("/files/", "/private/files/")):
		frappe.throw(_("Upload the picture as a file."))
	files = frappe.get_all(
		"File",
		filters={"file_url": url},
		fields=["name", "attached_to_doctype", "attached_to_name", "owner", "is_folder"],
	)
	found = None
	for f in files:
		if f.get("is_folder"):
			continue
		if f.attached_to_doctype == DOCTYPE and doc.name and str(f.attached_to_name or "") == str(doc.name):
			found = f
			break
		if allow_unattached and not f.attached_to_name and f.owner == frappe.session.user:
			found = f
	if not found:
		frappe.throw(_("This picture was not uploaded to this product."), frappe.PermissionError)
	file = frappe.get_doc("File", found.name)
	verified = doc.flags.get("verified_photos") or []
	if url not in verified:
		raw = read_stored(file)
		# Existing Shopify and Desk uploads are kept as they are after checking them.
		verify_image(raw)
		doc.flags["verified_photos"] = [*verified, url]
	return file


def verify_image(raw):
	if not raw:
		frappe.throw(_("Choose a picture to upload."))
	if len(raw) > MAX_BYTES:
		frappe.throw(_("Each picture must be {0} MB or smaller.").format(MAX_BYTES // 1024 // 1024))
	from PIL import Image

	try:
		image = Image.open(io.BytesIO(raw), formats=FORMATS)
		if image.width * image.height > MAX_PIXELS:
			raise ValueError("too many pixels")
		image.load()
	except Exception:
		frappe.throw(_("This picture could not be read, or it has too many pixels. Use a JPG, PNG, WebP or GIF picture."))


def editable_product(product):
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Please log in to change pictures."), frappe.PermissionError)
	from retail_consignor_management.portal import require_consignor_user

	consignor = require_consignor_user()
	if not isinstance(product, str) or not product:
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	# Lock the product so two saves at the same time cannot exceed the limit.
	info = frappe.db.get_value(DOCTYPE, product, ["name", "email_id"], as_dict=True, for_update=True)
	if not info:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if is_staff():
		if not is_manager():
			frappe.throw(_("Only managers and consignors can change product pictures."), frappe.PermissionError)
	elif not consignor or info.email_id != consignor:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return frappe.get_doc(DOCTYPE, info.name)


def parse_list(value):
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			value = None
	if not isinstance(value, list):
		frappe.throw(_("The list of pictures is not valid."))
	return value


def pending_uploads(doc):
	used = set(urls_of(current_photos(doc)))
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": DOCTYPE, "attached_to_name": doc.name, "attached_to_field": "photos"},
		fields=["name", "file_url", "owner"],
	)
	return [f for f in files if f.file_url not in used]


@frappe.whitelist(methods=["POST"])
def upload_product_photo(product, photo_count=None):
	"""Store one checked picture. save_product_photos then puts it in the gallery."""
	doc = editable_product(product)
	if photo_count is not None:
		try:
			count = int(photo_count)
		except (TypeError, ValueError):
			frappe.throw(_("The list of pictures is not valid."))
		if count < 0:
			frappe.throw(_("The list of pictures is not valid."))
		check_count(count)
	request = getattr(frappe.local, "request", None)
	upload = request.files.get("file") if request is not None and getattr(request, "files", None) else None
	if not upload:
		frappe.throw(_("Choose a picture to upload."))
	pending = pending_uploads(doc)
	if len(pending) >= MAX_PENDING_UPLOADS:
		from datetime import timedelta

		from frappe.utils import get_datetime, now_datetime

		cutoff = now_datetime() - timedelta(hours=1)
		for f in pending:
			creation = frappe.db.get_value("File", f.name, "creation")
			if creation and get_datetime(creation) < cutoff:
				remove_unused_attachments(doc, f.file_url)
		pending = pending_uploads(doc)
	if len(pending) >= MAX_PENDING_UPLOADS:
		frappe.throw(_("There are too many unsaved pictures for this product. Try again in an hour."))

	raw = upload.stream.read(MAX_BYTES + 1)
	content, extension = clean_image(raw, upload.filename or "")
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"product-photo-{frappe.generate_hash(length=10)}.{extension}",
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": doc.name,
			"attached_to_field": "photos",
			"is_private": 0,
			"content": content,
		}
	).insert(ignore_permissions=True)
	return {"name": file.name, "file_url": file.file_url}


@frappe.whitelist(methods=["POST"])
def save_product_photos(product, photos, original=None, discard=None):
	"""Save the whole gallery in order. The first picture becomes the main picture."""
	doc = editable_product(product)
	entries = parse_list(photos)
	check_count(len(entries))
	old = current_photos(doc)
	old_by_url = {p["image"]: p for p in old}
	if original is not None and parse_list(original) != urls_of(old):
		frappe.throw(_("The pictures of this product were changed by someone else. Reload the page and try again."))

	verified = []
	result = []
	seen = set()
	for entry in entries:
		if not isinstance(entry, dict):
			frappe.throw(_("The list of pictures is not valid."))
		if entry.get("file"):
			file_id = entry["file"]
			if not isinstance(file_id, str) or not frappe.db.exists("File", file_id):
				frappe.throw(_("This picture was not uploaded to this product."), frappe.PermissionError)
			file = frappe.get_doc("File", file_id)
			if (
				file.get("attached_to_doctype") != DOCTYPE
				or str(file.get("attached_to_name") or "") != str(doc.name)
				or file.get("attached_to_field") != "photos"
			):
				frappe.throw(_("This picture was not uploaded to this product."), frappe.PermissionError)
			if not is_manager() and file.get("owner") != frappe.session.user:
				frappe.throw(_("This picture was not uploaded to this product."), frappe.PermissionError)
			url = file.file_url
			verify_image(read_stored(file))
			verified.append(url)
		else:
			url = entry.get("image")
			if not isinstance(url, str) or url not in old_by_url:
				frappe.throw(_("This picture is not one of this product's pictures."), frappe.PermissionError)
		if url not in seen:
			seen.add(url)
			result.append({"image": url, "caption": (old_by_url.get(url) or {}).get("caption")})

	discarded = parse_list(discard) if discard is not None else []
	changed = urls_of(result) != urls_of(old)
	if changed:
		write_photos(doc, result)
		doc.flags["portal_photo_order"] = True
		doc.flags["verified_photos"] = verified
		doc.approval_status = "Pending Manager Approval"
		doc.status = "Pending Manager Approval"
		doc.save()

	removed = [url for url in urls_of(old) if url not in seen]
	for url in removed:
		remove_unused_attachments(doc, url)
	for file_id in discarded:
		if not isinstance(file_id, str) or not frappe.db.exists("File", file_id):
			continue
		file = frappe.get_doc("File", file_id)
		if (
			file.get("attached_to_doctype") == DOCTYPE
			and str(file.get("attached_to_name") or "") == str(doc.name)
			and file.get("attached_to_field") == "photos"
			and (is_manager() or file.get("owner") == frappe.session.user)
			and file.file_url not in seen
			and file.file_url not in old_by_url
		):
			remove_unused_attachments(doc, file.file_url)

	return {"name": doc.name, "photos": urls_of(current_photos(doc))}


def image_in_use(url):
	checks = [
		(DOCTYPE, "product_image"),
		(DOCTYPE, "images"),
		("Consignor Product Photo", "image"),
		("Item", "image"),
	]
	for doctype, field in (("Website Item", "website_image"), ("Website Slideshow Item", "image")):
		if frappe.db.exists("DocType", doctype):
			checks.append((doctype, field))
	return any(frappe.db.exists(doctype, {field: url}) for doctype, field in checks)


def remove_unused_attachments(doc, url):
	"""Remove this product's attachment unless another record still shows the same picture."""
	if image_in_use(url):
		return
	# Leave unrelated attachments of the product alone.
	files = frappe.get_all(
		"File",
		filters={"file_url": url, "attached_to_doctype": DOCTYPE, "attached_to_name": doc.name},
		fields=["name", "attached_to_field"],
	)
	for f in files:
		if f.attached_to_field in (None, "", "photos", "product_image"):
			frappe.delete_doc("File", f.name, ignore_permissions=True)


def sync_item_image(doc):
	"""After approval, labels, the register and the webshop use Item.image."""
	before = doc.get_doc_before_save()
	new = doc.get("product_image") or None
	approved_now = doc.get("approval_status") == "Approved" and doc.has_value_changed("approval_status")
	main_changed = bool(before) and (before.get("product_image") or None) != new
	if doc.get("approval_status") != "Approved" or not (approved_now or main_changed):
		return
	item = doc.get("item")
	if not item or not frappe.db.exists("Item", item):
		return

	current = frappe.db.get_value("Item", item, "image") or None
	if current == new:
		return
	# Preserve a separate image that staff gave the Item.
	known = set(urls_of(current_photos(doc)))
	if before:
		known.update(urls_of(current_photos(before)))
	if current and current not in known:
		# The previous main picture may have been removed over several portal saves.
		owned = frappe.db.exists(
			"File", {"file_url": current, "attached_to_doctype": DOCTYPE, "attached_to_name": doc.name}
		)
		if not owned:
			return
	frappe.db.set_value("Item", item, "image", new)
	if not doc.get("variant_of") and doc.get("has_variants") and current:
		for variant in frappe.get_all("Item", filters={"variant_of": item, "image": current}, pluck="name"):
			frappe.db.set_value("Item", variant, "image", new)
	if current:
		remove_unused_attachments(doc, current)


def attach_legacy(product, file_url, caption=None, as_main=0):
	doc = editable_product(product)
	photos = current_photos(doc)
	existing = next((p for p in photos if p["image"] == file_url), None)
	if existing:
		if frappe.utils.cint(as_main):
			photos = [existing] + [p for p in photos if p is not existing]
		else:
			return {"name": doc.name, "photos": len(photos)}
	else:
		check_count(len(photos) + 1)
		validate_stored_photo(doc, file_url)
		photo = {"image": file_url, "caption": caption}
		if frappe.utils.cint(as_main):
			photos.insert(0, photo)
		else:
			photos.append(photo)
	write_photos(doc, photos)
	doc.flags["portal_photo_order"] = True
	doc.save()
	return {"name": doc.name, "photos": len(photos)}
