# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt
"""Product photos on a Consignor Applicant.

The application form is public, so the browser's checks count for nothing. Each photo arrives
inside the application itself, is opened and saved again as a new JPEG (which also drops the
location a phone stores in it), and becomes a private file that only staff can open.
"""

import base64
import binascii
import io

import frappe
from frappe import _
from frappe.utils import cint

DOCTYPE = "Consignor Applicant"
FIELD = "product_photos"
MAX_PHOTOS = 10
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 30_000_000
MAX_SIDE = 2000
# People who aren't signed in: applications with photos per address in an hour, and in total in a day.
GUEST_LIMIT_PER_HOUR = 10
GUEST_LIMIT_PER_DAY = 100


def check_count(rows):
	if len(rows) > MAX_PHOTOS:
		frappe.throw(_("Add up to {0} photos.").format(MAX_PHOTOS))


def is_data_url(value):
	return (value or "").startswith("data:")


def read_photo(value, number):
	"""Return the photo in a data URL as a clean JPEG, or raise with the number of the bad photo."""
	header, _comma, content = (value or "").partition(",")
	if not header.startswith("data:image/") or not header.endswith(";base64"):
		frappe.throw(_("Photo {0} is not a picture. Use a JPG, PNG or WebP file.").format(number))
	if len(content) > MAX_BYTES * 4 // 3 + 4:
		frappe.throw(
			_("Photo {0} is larger than {1} MB. Choose a smaller one.").format(number, MAX_BYTES // 1024 // 1024)
		)
	try:
		raw = base64.b64decode(content, validate=True)
	except (binascii.Error, ValueError):
		raw = b""
	photo = clean_photo(raw)
	if not photo:
		frappe.throw(
			_("Photo {0} could not be read, or it has too many pixels. Use a JPG, PNG or WebP file.").format(number)
		)
	return photo


def clean_photo(raw):
	"""Save a picture again as a JPEG without anything else that was in the file. None if it isn't one."""
	from PIL import Image, ImageOps

	try:
		image = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP"))
		# The size is known before the pixels are unpacked, so a tiny file can't fill the memory.
		if image.width * image.height > MAX_PIXELS:
			return None
		image.draft("RGB", (MAX_SIDE, MAX_SIDE))
		image = ImageOps.exif_transpose(image)
		image.thumbnail((MAX_SIDE, MAX_SIDE))
		if image.mode in ("RGBA", "LA", "P", "PA"):
			image = image.convert("RGBA")
			white = Image.new("RGBA", image.size, "white")
			image = Image.alpha_composite(white, image)
		output = io.BytesIO()
		image.convert("RGB").save(output, "JPEG", quality=85, optimize=True)
		return output.getvalue()
	except Exception:
		return None


def count_up(key, seconds):
	key = frappe.cache.make_key(key)
	frappe.cache.set(key, 0, ex=seconds, nx=True)
	return cint(frappe.cache.incrby(key, 1))


def limit_guests():
	if frappe.session.user != "Guest":
		return
	ip = getattr(frappe.local, "request_ip", None) or "unknown"
	if (
		count_up(f"consignor_application_photos:{ip}", 60 * 60) > GUEST_LIMIT_PER_HOUR
		or count_up("consignor_application_photos", 24 * 60 * 60) > GUEST_LIMIT_PER_DAY
	):
		frappe.throw(
			_("We can't take more photos right now. Remove the photos to send your application without them, or try again later.")
		)


def take_submitted_photos(doc):
	"""Before a new application is saved: check its photos and keep them out of the database row."""
	rows = doc.get(FIELD) or []
	if not rows or not (frappe.flags.in_web_form or any(is_data_url(row.get("image")) for row in rows)):
		return
	check_count(rows)
	limit_guests()
	photos = []
	for number, row in enumerate(rows, 1):
		photo = read_photo(row.get("image"), number)
		if photo not in photos:
			photos.append(photo)
	# Drops everything else that was sent with the rows too.
	doc.set(FIELD, [])
	doc.flags.submitted_photos = photos


def save_submitted_photos(doc):
	"""After the application is saved: attach its photos as private files."""
	for number, photo in enumerate(doc.flags.get("submitted_photos") or [], 1):
		row = doc.append(FIELD, {"image": add_private_file(doc, f"application-photo-{number}.jpg", photo)})
		row.db_insert()
	doc.flags.submitted_photos = None


def add_private_file(doc, file_name, content):
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": file_name,
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": doc.name,
			"attached_to_field": FIELD,
			"is_private": 1,
			"content": content,
		}
	)
	file.insert(ignore_permissions=True)
	return file.file_url


def check_photos(doc):
	rows = doc.get(FIELD) or []
	check_count(rows)
	for number, row in enumerate(rows, 1):
		if not (row.get("image") or "").startswith(("/private/files/", "/files/")):
			frappe.throw(_("Upload photo {0} as a file.").format(number))


def make_photos_private(doc):
	"""Staff can add photos in Desk too, and may have uploaded them as public files."""
	for row in doc.get(FIELD) or []:
		url = row.get("image") or ""
		if not url.startswith("/files/"):
			continue
		files = frappe.get_all(
			"File", filters={"file_url": url}, fields=["name", "attached_to_doctype", "attached_to_name"]
		)
		if not files:
			continue
		public = frappe.get_doc("File", files[0].name)
		# Saved as a new picture: Frappe leaves a public file on the disk while another File has the same content.
		photo = clean_photo(public.get_content())
		if not photo:
			frappe.throw(_("Photo {0} could not be read, or it has too many pixels. Use a JPG, PNG or WebP file.").format(row.idx))
		row.db_set("image", add_private_file(doc, f"application-photo-{row.idx}.jpg", photo), update_modified=False)
		for file in files:
			# A file that something else uses stays. One not attached yet was just uploaded in this form.
			if (file.attached_to_doctype, file.attached_to_name) in ((DOCTYPE, doc.name), (None, None)):
				frappe.delete_doc("File", file.name, ignore_permissions=True)
