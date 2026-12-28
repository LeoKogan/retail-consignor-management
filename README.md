# Consignor

ERPNext app for MyStore / Crafted Goods consignors. Consignors log in with
username + password (standard Frappe login) and only see **their** Store Consignor data.

Built on koganyyc01, 2026-08-22 (portal foundation slice).

## Install

On a bench that already has ERPNext:

```bash
bench get-app git@github.com:LeoKogan/Consignor.git
bench --site your-site install-app consignor
bench --site your-site migrate
```

Use a branch if you are testing this slice:

```bash
bench get-app git@github.com:LeoKogan/Consignor.git --branch portal-foundation
```

Do not commit `Connections.ini` or other secrets.

## Login (consignor portal)

1. Staff create a **Store Consignor** (email required).
2. Open the document in Desk, then **Create Portal User**.
   This calls `consignor.portal.create_portal_user`. It creates a **Website User**
   with role **Consignor**, sets `portal_user`, and sends Frappe welcome /
   password-reset email. **No passwords are stored in git.**
3. Consignor opens `/login?redirect-to=/consignor/home` (or `/consignor`, which
   redirects to login). After login they land on `/consignor/home`.
4. Role `Consignor` has `desk_access = 0` (website only).

## Implemented in this slice

- Role **Consignor** (website user), created on install/migrate.
- Store Consignor field `portal_user` (Link to User, unique).
- Row-level permission queries: a Consignor user only reads/writes their own
  Store Consignor, products (`email_id`), drop-offs, sales reports, and returns.
- Portal pages:
  - `/consignor` -> login redirect or `/consignor/home`
  - `/consignor/home` dashboard
  - `/consignor/products` list + create + view
  - `/consignor/dropoffs` list + create + view
  - `/consignor/returns` list + create + view
- DocType **Consignor Return** + **Consignor Return Item**.
- Drop-off **Accept** is an ERPNext **status only**. No Lightspeed/Vend order is
  created when a drop-off is accepted.

## Not implemented yet

- Live sales feed from Vend / Lightspeed / HDM. Later: `HDM-Sales.ps1` writes
  sold qty onto **Consignor Product**.
- Ledger, payments, running balance, payout calculation from `consignor_rate` %.
- Auto-create portal user with a generated password on Store Consignor insert
  (staff must call **Create Portal User**).

## Staff: create a consignor login

1. Desk -> Store Consignor -> set Email -> save.
2. Button **Create Portal User** (or call `consignor.portal.create_portal_user`
   with `store_consignor`).
3. Tell the consignor to check email and open `/login`.

## Fixtures moved from the retail app

`consignor/fixtures/custom_field.json` and `consignor/fixtures/property_setter.json`
were moved here from [`LeoKogan/retail`](https://github.com/LeoKogan/retail):

- Custom Fields: `Item.product_id` (permanent Lightspeed/Shopify product reference),
  `Consignor Product.item`, `Consignor Product.product_id`.
- Property Setters: `Item-main-autoname` (Item named from `item_code`),
  `Item-main-search_fields`, `Consignor Product-vend_product_id-hidden`,
  `Consignor Product-main-search_fields`.

`hooks.py` exports only these records. Their `module` is set to `Consignor`.
