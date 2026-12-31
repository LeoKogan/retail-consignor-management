"""Offline tests for multiple pictures on consignor products."""

import copy
import importlib
import io
import json
import types
import unittest
from unittest import mock

from PIL import Image

from test_offline import D, Doc, OfflineTest, PermissionError_, ValidationError


def picture(color="red", fmt="PNG"):
	out = io.BytesIO()
	Image.new("RGB", (12, 12), color).save(out, fmt)
	return out.getvalue()


class ProductPhotoTests(OfflineTest):
	ME = "artist@example.com"
	OTHER = "other@example.com"

	def setUp(self):
		super().setUp()
		self.m = importlib.import_module("retail_consignor_management.product_photos")
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.controller = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		).ConsignorProduct
		self.s.add("Store Consignor", name=self.ME, portal_user=self.ME, prefix="ART", brand_name="Alijuna")
		self.s.add("Store Consignor", name=self.OTHER, portal_user=self.OTHER, prefix="OTH")
		self.product = self.s.add(
			"Consignor Product", name="ART-1", product_name="Mug", product_sku="ART-1",
			email_id=self.ME, product_image=None, photos=[], approval_status="Approved", status="Approved",
		)
		self.other = self.s.add(
			"Consignor Product", name="OTH-1", product_name="Cup", product_sku="OTH-1",
			email_id=self.OTHER, product_image="/files/other.jpg", photos=[{"image": "/files/other.jpg"}],
		)
		self.f.local = types.SimpleNamespace(request=None)
		self.f.session.user = self.ME
		self.f.user_roles = ["Consignor"]
		test = self
		original_insert = Doc.insert

		def insert(doc, ignore_permissions=False):
			if doc.doctype == "File":
				doc.owner = test.f.session.user
				test.s.counter += 1
				doc.file_url = "/files/" + doc.file_name
				doc.file_size = len(doc.content)
			result = original_insert(doc, ignore_permissions)
			return result

		def save(doc, ignore_permissions=False):
			before = D(doc._saved)
			before.photos = [D(r) for r in doc._saved.get("photos") or []]
			doc["_before"] = before
			test.m.sync_photos(doc)
			test.remember(doc)
			doc.flags.pop("portal_photo_order", None)
			return doc

		def delete_doc(doctype, name, ignore_permissions=False):
			test.s.rows[doctype] = [r for r in test.s.rows.get(doctype, []) if r.name != name]

		for patch in (
			mock.patch.object(Doc, "insert", insert),
			mock.patch.object(Doc, "save", save, create=True),
			mock.patch.object(Doc, "get_content", lambda doc: doc.content, create=True),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.f.delete_doc = delete_doc
		for doc in (self.product, self.other):
			object.__setattr__(doc, "is_new", lambda: False)
		self.remember(self.product)
		self.remember(self.other)

	def remember(self, doc):
		data = {k: copy.deepcopy(v) for k, v in doc.items() if k not in ("_saved", "_before", "flags")}
		doc["_saved"] = data
		rows = self.s.rows.setdefault("Consignor Product Photo", [])
		self.s.rows["Consignor Product Photo"] = [r for r in rows if r.parent != doc.name]
		for idx, row in enumerate(doc.get("photos") or [], 1):
			self.s.add(
				"Consignor Product Photo", parent=doc.name, parenttype="Consignor Product",
				parentfield="photos", idx=idx, image=row.get("image"), caption=row.get("caption"),
			)

	def upload(self, color="red", product="ART-1", filename="picture.png", raw=None, count=None):
		content = picture(color) if raw is None else raw
		file = types.SimpleNamespace(filename=filename, stream=io.BytesIO(content))
		self.f.local.request = types.SimpleNamespace(files={"file": file})
		return self.m.upload_product_photo(product, photo_count=count)

	def urls(self):
		return [p["image"] for p in self.m.current_photos(self.product)]

	def add_existing(self, n):
		urls = ["/files/existing-%d.jpg" % i for i in range(n)]
		self.product.photos = [D(image=u, caption="Caption %d" % i) for i, u in enumerate(urls)]
		self.product.product_image = urls[0] if urls else None
		self.remember(self.product)
		return urls

	def test_ten_pictures_reorder_remove_and_set_main(self):
		uploaded = [self.upload((i * 20, 10, 30)) for i in range(10)]
		entries = [{"file": u["name"]} for u in uploaded]
		result = self.m.save_product_photos("ART-1", json.dumps(entries), original="[]")
		urls = [u["file_url"] for u in uploaded]
		self.assertEqual(result["photos"], urls)
		self.assertEqual(self.product.product_image, urls[0])
		self.assertEqual(self.product.approval_status, "Pending Manager Approval")
		for f in self.s.find("File"):
			self.assertEqual((f.attached_to_doctype, f.attached_to_name, f.is_private), ("Consignor Product", "ART-1", 0))

		self.m.save_product_photos("ART-1", [{"image": urls[2]}, {"image": urls[1]}])
		self.assertEqual(self.urls(), [urls[2], urls[1]])
		self.assertEqual(self.product.product_image, urls[2])
		self.assertEqual([p.idx for p in self.product.photos], [1, 2])
		self.assertFalse(self.s.find("File", {"file_url": urls[0]}))

		self.m.save_product_photos("ART-1", [])
		self.assertEqual(self.urls(), [])
		self.assertIsNone(self.product.product_image)

	def test_eleventh_picture_is_rejected_everywhere(self):
		urls = self.add_existing(10)
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			self.upload(count=11)
		extra = self.upload()
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			self.m.save_product_photos("ART-1", [{"image": u} for u in urls] + [{"file": extra["name"]}])
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			self.portal.attach_product_photo("ART-1", extra["file_url"])
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			self.portal.create_product("New mug", "NEW", retail_price=10, description="Mug", photo_count=11)
		self.assertEqual(self.urls(), urls)
		self.assertFalse(self.s.find("Consignor Product", "NEW"))

		# A direct Desk or API save cannot bypass the limit.
		self.product["_before"] = D(self.product._saved)
		self.product.is_new = lambda: False
		self.product.photos.append(D(image=extra["file_url"]))
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			self.m.sync_photos(self.product)

	def test_replace_a_picture_when_the_gallery_is_full(self):
		urls = self.add_existing(10)
		new = self.upload()
		self.m.save_product_photos("ART-1", [{"file": new["name"]}] + [{"image": u} for u in urls[1:]])
		self.assertEqual(self.urls(), [new["file_url"]] + urls[1:])
		self.assertEqual(self.product.photos[1].caption, "Caption 1")

	def test_other_consignor_cannot_change_pictures(self):
		upload = self.upload()
		self.f.session.user = self.OTHER
		calls = [
			lambda: self.upload(product="ART-1"),
			lambda: self.m.save_product_photos("ART-1", []),
			lambda: self.m.save_product_photos("ART-1", [{"file": upload["name"]}]),
			lambda: self.portal.attach_product_photo("ART-1", upload["file_url"]),
		]
		before = len(self.s.find("File"))
		for call in calls:
			with self.assertRaises(PermissionError_):
				call()
		self.assertEqual(len(self.s.find("File")), before)
		self.assertEqual(self.urls(), [])

		# Nor can a picture from another product be attached to one's own.
		with self.assertRaises(PermissionError_):
			self.m.save_product_photos("OTH-1", [{"file": upload["name"]}])
		with self.assertRaises(PermissionError_):
			self.m.save_product_photos("OTH-1", [{"image": upload["file_url"]}])
		with self.assertRaises(PermissionError_):
			self.portal.attach_product_photo("OTH-1", upload["file_url"])

	def test_guest_and_sales_associate_cannot_change_pictures(self):
		for user, roles in (("Guest", []), ("sales@example.com", ["Sales Associate"]), ("nobody@example.com", [])):
			self.f.session.user = user
			self.f.user_roles = roles
			with self.assertRaises(PermissionError_):
				self.upload()
			with self.assertRaises(PermissionError_):
				self.m.save_product_photos("ART-1", [])

	def test_manager_can_change_pictures(self):
		self.f.session.user = "manager@example.com"
		self.f.user_roles = ["Store Manager"]
		upload = self.upload()
		self.m.save_product_photos("ART-1", [{"file": upload["name"]}])
		self.assertEqual(self.product.product_image, upload["file_url"])

	def test_invalid_type_and_size_are_rejected(self):
		bad = [
			("picture.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
			("picture.png", b"<script>alert(1)</script>"),
			("picture.png", b""),
			("picture.pdf", picture()),
			("big.png", b"x" * (self.m.MAX_BYTES + 1)),
		]
		for filename, raw in bad:
			with self.subTest(filename=filename, size=len(raw)):
				with self.assertRaises(ValidationError):
					self.upload(filename=filename, raw=raw)
		self.assertEqual(self.s.find("File"), [])

	def test_direct_upload_cannot_bypass_validation(self):
		bad = self.s.add(
			"File", name="BAD", is_folder=0, file_url="/files/bad.jpg", attached_to_doctype="Consignor Product",
			attached_to_name="ART-1", attached_to_field="photos", owner=self.ME, content=b"not an image", file_size=12,
		)
		with self.assertRaises(ValidationError):
			self.m.save_product_photos("ART-1", [{"file": bad.name}])
		self.product["_before"] = D(self.product._saved)
		self.product.is_new = lambda: False
		self.product.photos = [D(image=bad.file_url)]
		with self.assertRaises(ValidationError):
			self.m.sync_photos(self.product)

	def test_stale_gallery_and_unchanged_gallery(self):
		urls = self.add_existing(2)
		self.m.save_product_photos("ART-1", [{"image": u} for u in urls])
		self.assertEqual(self.product.approval_status, "Approved")
		with self.assertRaisesRegex(ValidationError, "Reload"):
			self.m.save_product_photos("ART-1", [], original=[])
		self.assertEqual(self.urls(), urls)

	def test_removed_picture_stays_if_item_still_uses_it(self):
		upload = self.upload()
		self.m.save_product_photos("ART-1", [{"file": upload["name"]}])
		self.s.add("Item", name="ITEM-1", image=upload["file_url"])
		self.m.save_product_photos("ART-1", [])
		self.assertTrue(self.s.find("File", {"file_url": upload["file_url"]}))

	def test_desk_changes_keep_main_picture_first(self):
		self.f.user_roles = ["Store Manager"]
		urls = self.add_existing(3)
		doc = self.product
		doc.is_new = lambda: False
		doc["_before"] = D(copy.deepcopy(doc._saved))
		doc.product_image = urls[2]
		self.m.sync_photos(doc)
		self.assertEqual(self.urls(), [urls[2], urls[0], urls[1]])

		self.remember(doc)
		doc["_before"] = D(copy.deepcopy(doc._saved))
		doc.photos = doc.photos[1:]
		self.m.sync_photos(doc)
		self.assertEqual(doc.product_image, urls[0])

		self.remember(doc)
		doc["_before"] = D(copy.deepcopy(doc._saved))
		doc.photos = []
		self.m.sync_photos(doc)
		self.assertIsNone(doc.product_image)

	def test_approved_main_picture_updates_the_item(self):
		first, second = self.upload("red"), self.upload("blue")
		self.s.add("Item", name="ITEM-1", image=first["file_url"])
		self.product.item = "ITEM-1"
		self.m.save_product_photos("ART-1", [{"file": first["name"]}, {"file": second["name"]}])
		self.m.save_product_photos("ART-1", [{"file": second["name"]}])
		self.assertEqual(self.s.find("Item", "ITEM-1")[0].image, first["file_url"])

		self.product.approval_status = "Approved"
		self.product["_before"] = D(copy.deepcopy(self.product._saved))
		object.__setattr__(self.product, "has_value_changed", lambda field: field == "approval_status")
		self.m.sync_item_image(self.product)
		self.assertEqual(self.s.find("Item", "ITEM-1")[0].image, second["file_url"])

	def test_migration_keeps_existing_picture_first_and_is_repeatable(self):
		self.product.product_image = "/files/main.jpg"
		self.product.photos = [D(image="/files/second.jpg", caption="Back")]
		self.remember(self.product)
		patch = importlib.import_module("retail_consignor_management.patches.product_photos")
		self.s.add("DocType", name="Consignor Product Photo")

		def ordered_get_all(doctype, **kwargs):
			rows = original(doctype, **kwargs)
			if kwargs.get("order_by") == "idx asc":
				rows = sorted(rows, key=lambda r: r.idx or 0)
			return rows

		original = self.f.get_all
		with mock.patch.object(self.f, "get_all", ordered_get_all):
			patch.execute()
			patch.execute()
		rows = sorted(
			self.s.find("Consignor Product Photo", {"parent": "ART-1"}), key=lambda r: r.idx
		)
		self.assertEqual([r.image for r in rows], ["/files/main.jpg", "/files/second.jpg"])
		self.assertEqual(rows[1].caption, "Back")
		self.assertEqual(self.product.product_image, "/files/main.jpg")

	def test_both_pages_render_the_same_gallery(self):
		from test_portal_dropoff_flow import render

		kwargs = dict(
			can_create_product=True, option_list=[], max_options=3,
			consignor_asset=lambda path: "/assets/retail_consignor_management/" + path,
		)
		edit = render(
			"www/consignor_products_edit.html", product=self.product,
			photos=[{"image": '/files/a"b.jpg', "is_main": True}], **kwargs,
		)
		create = render("www/consignor_products_create.html", **kwargs)
		for page in (edit, create):
			self.assertIn('type="file" accept="image/jpeg', page)
			self.assertIn("multiple", page)
			self.assertIn("consignor_product_photos.js", page)
		self.assertIn("&#34;", edit)
		self.assertIn('data-photos="[]"', create)
		meta = json.loads(
			(__import__("pathlib").Path(__file__).resolve().parents[1]
			 / "retail_consignor_management/retail_consignor_management/doctype/consignor_product/consignor_product.json").read_text()
		)
		order = meta["field_order"]
		self.assertLess(order.index("photos"), order.index("online_tab"))
		self.assertLess(order.index("product_photos_view"), order.index("photos"))


if __name__ == "__main__":
	unittest.main()
