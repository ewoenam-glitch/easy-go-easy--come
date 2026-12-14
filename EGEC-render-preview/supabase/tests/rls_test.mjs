// RLS test for supabase/schema.sql.
// Runs the schema in an in-process Postgres (PGlite) with a stub of Supabase's auth/storage schemas.
// The schema owner is a NON-superuser role, so RLS applies as it does in Supabase (superusers bypass RLS).
// Run: cd supabase/tests && npm install @electric-sql/pglite@0.2 && node rls_test.mjs
import { PGlite } from "@electric-sql/pglite";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const schema = readFileSync(process.env.SCHEMA_PATH || join(here, "..", "schema.sql"), "utf8");

const db = await new PGlite();
let passed = 0, failed = 0;
const ok = (m) => { passed++; console.log("  ✔ " + m); };
const bad = (m, e) => { failed++; console.log("  ✘ " + m + (e ? "  → " + e : "")); };

// ---- Supabase-like environment (stub). auth.uid() reads the JWT subject set per request.
await db.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create role dbowner login;
  grant anon, authenticated to dbowner;
  create schema auth;
  create table auth.users (id uuid primary key, email text, raw_user_meta_data jsonb default '{}'::jsonb);
  create function auth.uid() returns uuid language sql stable as $$
    select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
  create schema storage;
  create table storage.buckets (id text primary key, name text, public boolean default false);
  create table storage.objects (id uuid primary key default gen_random_uuid(), bucket_id text references storage.buckets(id), name text, owner uuid);
  create function storage.foldername(name text) returns text[] language sql immutable as $$
    select (string_to_array(name, '/'))[1:greatest(array_length(string_to_array(name, '/'), 1) - 1, 0)] $$;
  create publication supabase_realtime;
  alter publication supabase_realtime owner to dbowner;
  grant usage on schema public to anon, authenticated;
  grant usage on schema auth to dbowner;
  grant usage, create on schema public to dbowner;
  grant usage on schema storage to anon, authenticated, dbowner;
  grant all on schema storage to dbowner;
  grant select on storage.objects, storage.buckets to anon, authenticated;
  grant all on auth.users, storage.buckets, storage.objects to dbowner;
  alter table auth.users owner to dbowner;
  alter table storage.buckets owner to dbowner;
  alter table storage.objects owner to dbowner;
  grant insert, update, delete on storage.objects to authenticated;
`);
await db.exec(`set role dbowner`);
await db.exec(schema);  // run the real schema as the owner
await db.exec(`reset role`);
// Supabase also gives the schema's owner default privileges; table owners are exempt from RLS only if not FORCEd.

const UUID = {
  cust1: "11111111-1111-4111-8111-111111111111", cust2: "22222222-2222-4222-8222-222222222222",
  seller1: "33333333-3333-4333-8333-333333333333", seller2: "44444444-4444-4444-8444-444444444444",
  seller3: "88888888-8888-4888-8888-888888888888",
  admin: "55555555-5555-4555-8555-555555555555", rider1: "66666666-6666-4666-8666-666666666666",
  rider2: "77777777-7777-4777-8777-777777777777",
};
const STORE1 = "aaaaaaa1-0000-4000-8000-000000000001", STORE2 = "aaaaaaa2-0000-4000-8000-000000000002";
const STORE3 = "aaaaaaa3-0000-4000-8000-000000000003";
const PROD_OK = "bbbbbbb1-0000-4000-8000-000000000001", PROD_PENDING = "bbbbbbb2-0000-4000-8000-000000000002";
const ORDER_OPEN = "ccccccc1-0000-4000-8000-000000000001", ORDER_DONE = "ccccccc2-0000-4000-8000-000000000002";
const RIDER1 = "ddddddd1-0000-4000-8000-000000000001", RIDER2 = "ddddddd2-0000-4000-8000-000000000002";

// Seed as the owner (bypasses RLS on purpose: this is the setup, not the behaviour under test).
await db.exec(`set role dbowner`);
await db.exec(`select set_config('egec.internal', 'on', false)`);   // setup only: lets the seed set roles/status
for (const [k, id] of Object.entries(UUID)) {
  await db.query(`insert into auth.users(id,email,raw_user_meta_data) values($1,$2,$3)`,
    [id, `${k}@test.local`, JSON.stringify({ full_name: k, phone: "0241234567" })]);
}
await db.exec(`
  update public.profiles set role='seller' where id='${UUID.seller1}';
  update public.profiles set role='seller' where id='${UUID.seller2}';
  update public.profiles set role='seller' where id='${UUID.seller3}';
  update public.profiles set role='admin' where id='${UUID.admin}';
  update public.profiles set role='rider' where id in ('${UUID.rider1}','${UUID.rider2}');
  insert into public.riders(id,user_id,vehicle) values ('${RIDER1}','${UUID.rider1}','Motorbike'), ('${RIDER2}','${UUID.rider2}','Bicycle');
  insert into public.stores(id,owner_id,name,status,publish_location,lat,lng,area,commission_rate)
    values ('${STORE1}','${UUID.seller1}','Kofi Foods','approved',false,5.71,-0.08,'Prampram',0.08),
           ('${STORE2}','${UUID.seller2}','Ama Pending','pending',false,5.72,-0.09,'Osu',null),
           ('${STORE3}','${UUID.seller3}','Pending Co','pending',false,5.73,-0.10,'Tema',null);
  insert into public.products(id,store_id,source,name,category,price,stock,status)
    values ('${PROD_OK}','${STORE1}','seller','Palm Oil 1L','Groceries',4500,10,'active'),
           ('${PROD_PENDING}','${STORE3}','seller','Pending Item','Groceries',1000,5,'active');
  insert into public.orders(id,number,customer_id,status,payment_status,delivery_method,subtotal,total,customer_name,customer_phone,address,lat,lng,delivery_code,rider_id,share_active,live_lat,live_lng,live_updated_at)
    values ('${ORDER_OPEN}','EGEC-T-1','${UUID.cust1}','assigned','paid','rider',4500,4500,'Cust One','0241234567','Blue gate',5.7201,-0.0801,'1234','${RIDER1}',false,null,null,null),
           ('${ORDER_DONE}','EGEC-T-2','${UUID.cust1}','delivered','paid','rider',4500,4500,'Cust One','0241234567','Old',5.70,-0.07,'9999','${RIDER2}',false,null,null,null);
  insert into public.order_items(order_id,product_id,store_id,name,qty,unit_price,line_total,commission,seller_payout)
    values ('${ORDER_OPEN}','${PROD_OK}','${STORE1}','Palm Oil 1L',1,4500,4500,360,4140),
           ('${ORDER_DONE}','${PROD_OK}','${STORE1}','Palm Oil 1L',1,4500,4500,360,4140);
  insert into public.rider_positions(rider_id,order_id,lat,lng,accuracy) values ('${RIDER1}','${ORDER_OPEN}',5.72,-0.08,8);
  insert into public.settings(key,value) values ('platform_name','EGEC'), ('commission_pct','10'), ('hub_lat','5.71');
  insert into public.banners(title,active) values ('Hello',true);
  insert into public.affiliate_retailers(id,name,website,status) values ('jumia','Jumia','jumia.com.gh','approved');
  insert into public.promo_codes(code,percent) values ('WELCOME10',10);
  reset role;
`);
await db.exec(`select set_config('egec.internal', 'off', false)`);  // guards active for every test below
await db.exec(`reset role`);

// Helper: run a query as a given role and user. Returns rows or throws.
async function as(role, uid, sql, params = []) {
  await db.exec(`reset role`);
  await db.query(`select set_config('request.jwt.claim.sub', $1, false)`, [uid || ""]);
  await db.exec(`set role ${role}`);
  try { return (await db.query(sql, params)).rows; }
  finally { await db.exec(`reset role`); }
}
async function expectDenied(label, role, uid, sql, params = []) {
  try { const r = await as(role, uid, sql, params); r.length === 0 ? ok(label + " (no rows)") : bad(label, `returned ${r.length} rows`); }
  catch (e) { ok(label + " (blocked: " + e.message.split("\n")[0].slice(0, 60) + ")"); }
}
async function expectRows(label, role, uid, sql, params, n) {
  try { const r = await as(role, uid, sql, params); (r.length === n) ? ok(`${label} (${r.length})`) : bad(label, `expected ${n}, got ${r.length}`); }
  catch (e) { bad(label, e.message.split("\n")[0]); }
}
async function expectError(label, role, uid, sql, params = []) {
  try { await as(role, uid, sql, params); bad(label, "was allowed"); }
  catch (e) { ok(label + " (blocked)"); }
}
async function expectOk(label, role, uid, sql, params = []) {
  try { await as(role, uid, sql, params); ok(label); } catch (e) { bad(label, e.message.split("\n")[0]); }
}
async function rowsAfter(label, role, uid, sql, params, check) {
  try { const r = await as(role, uid, sql, params); check(r) ? ok(label) : bad(label, JSON.stringify(r).slice(0, 200)); }
  catch (e) { bad(label, e.message.split("\n")[0]); }
}

console.log("Identity & roles");
await expectError("customer cannot promote self to seller", "authenticated", UUID.cust1,
  `update public.profiles set role='admin' where id='${UUID.cust1}'`);
await expectOk("customer can change own name/phone", "authenticated", UUID.cust1,
  `update public.profiles set full_name='Cust Renamed', phone='0242223344' where id='${UUID.cust1}'`);
await expectRows("customer sees only their own profile", "authenticated", UUID.cust1,
  `select id from public.profiles`, [], 1);
await expectRows("customer cannot change another user's profile (0 rows changed)", "authenticated", UUID.cust1,
  `update public.profiles set full_name='x' where id='${UUID.cust2}' returning id`, [], 0);
await expectOk("admin can change a user's role", "authenticated", UUID.admin,
  `update public.profiles set role='customer' where id='${UUID.cust2}'`);
await expectOk("admin restores the role", "authenticated", UUID.admin,
  `update public.profiles set role='customer' where id='${UUID.cust2}'`);

console.log("Store approval & commission");
await expectError("seller cannot approve their own store", "authenticated", UUID.seller2,
  `update public.stores set status='approved' where owner_id='${UUID.seller2}'`);
await expectError("seller cannot set their own commission", "authenticated", UUID.seller1,
  `update public.stores set commission_rate=0 where owner_id='${UUID.seller1}'`);
await expectError("seller cannot insert a store already approved", "authenticated", UUID.cust2,
  `insert into public.stores(id,owner_id,name,status) values ('eeeeeee1-0000-4000-8000-000000000001','${UUID.cust2}','Sneaky','approved')`);
await expectOk("seller can edit store name/description", "authenticated", UUID.seller1,
  `update public.stores set name='Kofi Foods Ltd' where owner_id='${UUID.seller1}'`);
await expectOk("admin approves a pending store", "authenticated", UUID.admin,
  `update public.stores set status='approved', commission_rate=0.08 where id='${STORE3}'`);
await expectOk("admin suspends it", "authenticated", UUID.admin,
  `update public.stores set status='suspended' where id='${STORE3}'`);

console.log("Storefront privacy");
await expectDenied("anonymous cannot read the stores table directly", "anon", null, `select lat from public.stores`);
await expectRows("anonymous sees only approved shops via public_stores", "anon", null, `select id from public.public_stores`, [], 1);
await rowsAfter("public_stores hides coordinates when seller did not publish", "anon", null,
  `select lat, lng from public.public_stores where id='${STORE1}'`, [], r => r[0].lat === null && r[0].lng === null);
await expectOk("seller publishes shop location", "authenticated", UUID.seller1,
  `update public.stores set publish_location=true where id='${STORE1}'`);
await rowsAfter("public_stores shows coordinates after the seller publishes", "anon", null,
  `select lat from public.public_stores where id='${STORE1}'`, [], r => r[0].lat === 5.71);
await expectOk("seller hides location again", "authenticated", UUID.seller1,
  `update public.stores set publish_location=false where id='${STORE1}'`);
await expectDenied("customer cannot read another seller's store row", "authenticated", UUID.cust2,
  `select lat from public.stores where id='${STORE1}'`);

console.log("Catalogue visibility");
await expectRows("anonymous sees live products of approved sellers", "anon", null,
  `select id from public.products where id='${PROD_OK}'`, [], 1);
await expectRows("anonymous does not see products of a suspended store", "anon", null,
  `select id from public.products where id='${PROD_PENDING}'`, [], 0);
await expectRows("public_products view hides the suspended store's product", "anon", null,
  `select id from public.public_products where id='${PROD_PENDING}'`, [], 0);
await expectOk("admin re-approves the store", "authenticated", UUID.admin,
  `update public.stores set status='approved' where id='${STORE3}'`);
await expectRows("product reappears once the store is approved again", "anon", null,
  `select id from public.public_products where id='${PROD_PENDING}'`, [], 1);
await expectRows("approved affiliate listing visible", "anon", null,
  `select id from public.affiliate_retailers where id='jumia'`, [], 1);
await expectOk("seller adds a product to an approved store", "authenticated", UUID.seller1,
  `insert into public.products(store_id,source,name,category,price,stock) values ('${STORE1}','seller','Rice 5kg','Groceries',9000,20)`);
await expectError("seller cannot add a product to another store", "authenticated", UUID.seller1,
  `insert into public.products(store_id,source,name,category,price,stock) values ('${STORE2}','seller','Sneak','Groceries',100,1)`);
await expectError("pending seller cannot publish a product", "authenticated", UUID.seller2,
  `insert into public.products(store_id,source,name,category,price,stock) values ('${STORE2}','seller','Pending new','Groceries',100,1)`);
await expectError("pending seller cannot publish under a store that is not theirs", "authenticated", UUID.seller2,
  `insert into public.products(store_id,source,name,category,price,stock) values ('${STORE3}','seller','Sneak 2','Groceries',100,1)`);
await expectError("seller cannot create an affiliate product", "authenticated", UUID.seller1,
  `insert into public.products(store_id,source,name,category,price,stock,affiliate_retailer_id,external_url) values ('${STORE1}','affiliate','X','Groceries',100,1,'jumia','https://www.jumia.com.gh/x')`);
await expectError("seller cannot flag a product as demo", "authenticated", UUID.seller1,
  `insert into public.products(store_id,source,name,category,price,stock,is_demo) values ('${STORE1}','seller','Demo','Groceries',100,1,true)`);
await expectError("seller cannot change a product's source", "authenticated", UUID.seller1,
  `update public.products set source='affiliate' where id='${PROD_OK}'`);
await expectOk("seller edits own product stock", "authenticated", UUID.seller1,
  `update public.products set stock=7 where id='${PROD_OK}'`);
await expectRows("seller 2 cannot edit seller 1's product (no rows updated)", "authenticated", UUID.seller2,
  `update public.products set stock=999 where id='${PROD_OK}' returning id`, [], 0);
await expectOk("admin imports an affiliate listing", "authenticated", UUID.admin,
  `insert into public.products(source,name,category,price,stock,affiliate_retailer_id,external_url) values ('affiliate','Phone X','Electronics & TVs',50000,1,'jumia','https://www.jumia.com.gh/phone-x')`);

console.log("Orders & seller privacy");
await expectRows("customer sees own orders", "authenticated", UUID.cust1,
  `select id from public.orders`, [], 2);
await expectRows("other customer sees none of them", "authenticated", UUID.cust2,
  `select id from public.orders`, [], 0);
await expectRows("seller cannot read the orders table", "authenticated", UUID.seller1,
  `select id from public.orders`, [], 0);
await rowsAfter("seller sees their order lines through seller_order_lines()", "authenticated", UUID.seller1,
  `select name, seller_payout, number from public.seller_order_lines()`, [],
  r => r.length === 2 && r.every(x => x.seller_payout === 4140) && !("customer_phone" in r[0]) && !("address" in r[0]));
await rowsAfter("seller_order_lines never includes customer name, phone or address", "authenticated", UUID.seller1,
  `select * from public.seller_order_lines()`, [],
  r => r.length > 0 && Object.keys(r[0]).every(k => !/phone|address|customer|lat|lng|code/.test(k)));
await expectRows("seller 2 gets no lines from seller 1's store", "authenticated", UUID.seller2,
  `select 1 from public.seller_order_lines()`, [], 0);
await expectRows("assigned rider sees the live job", "authenticated", UUID.rider1,
  `select id from public.orders where id='${ORDER_OPEN}'`, [], 1);
await expectRows("rider does NOT see a finished delivery (privacy)", "authenticated", UUID.rider2,
  `select id from public.orders where id='${ORDER_DONE}'`, [], 0);
await expectRows("rider 2 does not see rider 1's open job", "authenticated", UUID.rider2,
  `select id from public.orders where id='${ORDER_OPEN}'`, [], 0);
await expectError("customer cannot change an order total", "authenticated", UUID.cust1,
  `update public.orders set total=1 where id='${ORDER_OPEN}'`);
await expectError("customer cannot mark their order delivered", "authenticated", UUID.cust1,
  `update public.orders set status='delivered' where id='${ORDER_OPEN}'`);
await expectError("customer cannot insert an order directly", "authenticated", UUID.cust1,
  `insert into public.orders(number,customer_id,status,delivery_method,subtotal,total) values ('X','${UUID.cust1}','confirmed','pickup',1,1)`);
await expectError("customer cannot mark a payment as paid", "authenticated", UUID.cust1,
  `update public.payments set status='success'`);
await expectRows("customer reads their own payments only", "authenticated", UUID.cust2, `select id from public.payments`, [], 0);
await expectError("seller cannot change customer data on items", "authenticated", UUID.seller1,
  `update public.order_items set store_id='${STORE2}'`);

console.log("Live location");
await expectOk("customer starts sharing on an open order", "authenticated", UUID.cust1,
  `update public.orders set share_active=true, live_lat=5.7201, live_lng=-0.0801, live_accuracy=9, live_updated_at=now() where id='${ORDER_OPEN}'`);
await expectRows("customer cannot share on a delivered order (0 rows changed)", "authenticated", UUID.cust1,
  `update public.orders set share_active=true, live_lat=5.70, live_lng=-0.07 where id='${ORDER_DONE}' returning id`, [], 0);
await expectRows("customer cannot share someone else's order (0 rows changed)", "authenticated", UUID.cust2,
  `update public.orders set share_active=true where id='${ORDER_OPEN}' returning id`, [], 0);
await expectRows("rider sees the customer's live spot only via the order, while active", "authenticated", UUID.rider1,
  `select live_lat from public.orders where id='${ORDER_OPEN}' and share_active`, [], 1);
await expectOk("assigned rider updates own position during the job", "authenticated", UUID.rider1,
  `update public.rider_positions set lat=5.7210, lng=-0.0805, accuracy=6 where rider_id='${RIDER1}'`);
await expectRows("rider cannot write another rider's position (0 rows changed)", "authenticated", UUID.rider2,
  `update public.rider_positions set lat=0 where rider_id='${RIDER1}' returning rider_id`, [], 0);
await expectError("rider cannot post a position for a job that is not theirs", "authenticated", UUID.rider2,
  `insert into public.rider_positions(rider_id,order_id,lat,lng) values ('${RIDER2}','${ORDER_OPEN}',0,0)`);
await expectRows("customer can read the assigned rider's position for their order", "authenticated", UUID.cust1,
  `select lat from public.rider_positions`, [], 1);
await expectRows("another customer cannot read that position", "authenticated", UUID.cust2,
  `select lat from public.rider_positions`, [], 0);
await expectRows("no GPS history table exists", "authenticated", UUID.admin,
  `select 1 from information_schema.tables where table_name='delivery_locations'`, [], 0);

console.log("Reviews, wishlist, cart, notifications");
await expectError("customer cannot review without a delivered purchase", "authenticated", UUID.cust2,
  `insert into public.reviews(product_id,user_id,rating) values ('${PROD_OK}','${UUID.cust2}',5)`);
await expectOk("customer reviews after a delivered order", "authenticated", UUID.cust1,
  `insert into public.reviews(product_id,user_id,rating,body) values ('${PROD_OK}','${UUID.cust1}',5,'Great oil')`);
await expectError("customer cannot review as someone else", "authenticated", UUID.cust2,
  `insert into public.reviews(product_id,user_id,rating) values ('${PROD_OK}','${UUID.cust1}',1)`);
await expectOk("customer adds to own wishlist", "authenticated", UUID.cust2,
  `insert into public.wishlist(user_id,product_id) values ('${UUID.cust2}','${PROD_OK}')`);
await expectError("customer cannot write to another's wishlist", "authenticated", UUID.cust2,
  `insert into public.wishlist(user_id,product_id) values ('${UUID.cust1}','${PROD_OK}')`);
await expectOk("customer adds to own cart", "authenticated", UUID.cust2,
  `insert into public.cart_items(user_id,product_id,qty) values ('${UUID.cust2}','${PROD_OK}',2)`);
await expectRows("promo codes are not readable by customers", "authenticated", UUID.cust2,
  `select code from public.promo_codes`, [], 0);
await expectRows("settings are not readable by customers", "authenticated", UUID.cust2,
  `select key from public.settings`, [], 0);
await expectRows("public_settings exposes only public keys", "anon", null,
  `select key from public.public_settings`, [], 1);
await expectDenied("anonymous cannot read settings directly", "anon", null, `select key from public.settings`);
await expectRows("customer sees only their own notifications", "authenticated", UUID.cust2,
  `select id from public.notifications`, [], 0);
await expectDenied("anonymous cannot read audit log", "anon", null, `select id from public.audit_log`);

console.log("Storage (product photos)");
await expectOk("seller uploads into their own store folder", "authenticated", UUID.seller1,
  `insert into storage.objects(bucket_id,name,owner) values ('product-images','${STORE1}/photo1.png','${UUID.seller1}')`);
await expectError("seller cannot upload into another store's folder", "authenticated", UUID.seller1,
  `insert into storage.objects(bucket_id,name,owner) values ('product-images','${STORE2}/evil.png','${UUID.seller1}')`);
await expectError("customer cannot upload product photos", "authenticated", UUID.cust2,
  `insert into storage.objects(bucket_id,name,owner) values ('product-images','${STORE1}/x.png','${UUID.cust2}')`);
await expectRows("anonymous can read product photos", "anon", null,
  `select name from storage.objects where bucket_id='product-images'`, [], 1);

console.log("Account deletion");
await expectOk("customer deletes their account", "authenticated", UUID.cust2, `select public.delete_my_account()`);
await rowsAfter("deleted profile is anonymised", "authenticated", UUID.admin,
  `select full_name, phone, deleted_at is not null as gone from public.profiles where id='${UUID.cust2}'`, [],
  r => r[0].full_name === "Deleted user" && r[0].phone === null && r[0].gone === true);
await expectRows("deleted user's cart and wishlist are removed", "authenticated", UUID.admin,
  `select 1 from public.cart_items where user_id='${UUID.cust2}' union all select 1 from public.wishlist where user_id='${UUID.cust2}'`, [], 0);
await expectOk("customer 1's orders kept but personal fields removed on deletion", "authenticated", UUID.cust1,
  `select public.delete_my_account()`);
await rowsAfter("orders keep totals but lose the customer's phone and address", "authenticated", UUID.admin,
  `select total, customer_phone, address from public.orders where id='${ORDER_DONE}'`, [],
  r => r[0].total === 4500 && r[0].customer_phone === null && r[0].address === null);
await expectError("delete_my_account needs a signed-in user", "anon", null, `select public.delete_my_account()`);

console.log("Admin-only tables");
await expectError("customer cannot change banners", "authenticated", UUID.cust2,
  `insert into public.banners(title) values ('spam')`);
await expectOk("admin edits banners", "authenticated", UUID.admin,
  `insert into public.banners(title) values ('Christmas deals')`);
await expectRows("seller cannot change affiliate retailers (0 rows changed)", "authenticated", UUID.seller1,
  `update public.affiliate_retailers set status='approved' returning id`, [], 0);

console.log(`\n${passed} passed, ${failed} failed`);
await db.close();
process.exit(failed ? 1 : 0);
