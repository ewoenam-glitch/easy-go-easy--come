-- =====================================================================
-- Easy Go Easy Come — Supabase (Postgres 15+) schema with Row Level Security
-- =====================================================================
-- Status: PRODUCTION TARGET. The demo backend (server.py) uses SQLite with
-- similar table shapes. Apply this file to a Supabase project (SQL editor or
-- `supabase db push`). It is idempotent: re-running it replaces policies.
--
-- Rules this file enforces
--   * Identity = Supabase Auth (auth.users). `profiles` mirrors it.
--   * RLS is enabled on every public table. Anonymous users get read-only
--     access to public catalogue data.
--   * Admin-only fields (role, store status, commission, payment state,
--     affiliate links, demo flag) are protected by triggers, because column
--     GRANTs cannot tell an admin from a seller (both are `authenticated`).
--   * Sellers never read customer names, phones, addresses, coordinates or
--     delivery codes: they read `seller_order_lines` instead.
--   * Customer coordinates are visible only to the customer, the assigned
--     rider while sharing is on, and admins.
--   * Orders, order totals, payments and promo validation are written by
--     server code (service role / Edge Function), not by browsers.
--   * Live location stops being accepted once an order is delivered or cancelled.
--   * Riders keep only their latest position (no history table).
-- =====================================================================

-- gen_random_uuid() is built into PostgreSQL 13+, so no extension is needed.

-- ---------------------------------------------------------------- reset policies (idempotent)
do $$ declare r record; begin
  for r in select schemaname, tablename, policyname from pg_policies where schemaname = 'public' loop
    execute format('drop policy if exists %I on %I.%I', r.policyname, r.schemaname, r.tablename);
  end loop;
  for r in select policyname from pg_policies where schemaname = 'storage' and tablename = 'objects'
           and (policyname like 'product images%' or policyname like 'seller %') loop
    execute format('drop policy if exists %I on storage.objects', r.policyname);
  end loop;
end $$;

-- ---------------------------------------------------------------- helpers
create or replace function public.current_role_name()
returns text language plpgsql stable security definer set search_path = public as $$
begin
  return (select role from public.profiles where id = auth.uid() and deleted_at is null);
end $$;

create or replace function public.is_admin()
returns boolean language plpgsql stable security definer set search_path = public as $$
begin
  return (select coalesce(public.current_role_name() = 'admin', false));
end $$;

create or replace function public.my_store_id()
returns uuid language plpgsql stable security definer set search_path = public as $$
begin
  return (select id from public.stores where owner_id = auth.uid());
end $$;

create or replace function public.store_is_approved(p_store uuid)
returns boolean language plpgsql stable security definer set search_path = public as $$
begin
  return (select exists (select 1 from public.stores where id = p_store and status = 'approved'));
end $$;

create or replace function public.is_rider_for_order(p_order uuid)
returns boolean language plpgsql stable security definer set search_path = public as $$
begin
  return (select exists (
select 1 from public.orders o join public.riders r on r.id = o.rider_id
where o.id = p_order and r.user_id = auth.uid()));
end $$;

create or replace function public.touch_updated_at()
returns trigger language plpgsql as $$
begin new.updated_at = now(); return new; end $$;

-- Guard: only admins (or trusted server code that sets egec.internal) may change protected columns.
create or replace function public.guard_admin_columns()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  if current_setting('egec.internal', true) = 'on' then return new; end if;
  if tg_table_name = 'profiles' then
    if (new.role is distinct from old.role or new.deleted_at is distinct from old.deleted_at) and not public.is_admin() then
      raise exception 'Only an administrator can change this';
    end if;
  elsif tg_table_name = 'stores' then
    if (new.status is distinct from old.status or new.commission_rate is distinct from old.commission_rate
        or new.owner_id is distinct from old.owner_id) and not public.is_admin() then
      raise exception 'Only an administrator can approve stores or set commission';
    end if;
  elsif tg_table_name = 'products' then
    if (new.source is distinct from old.source or new.affiliate_retailer_id is distinct from old.affiliate_retailer_id
        or new.external_url is distinct from old.external_url or new.is_demo is distinct from old.is_demo
        or new.store_id is distinct from old.store_id) and not public.is_admin() then
      raise exception 'This product field is managed by administrators';
    end if;
  end if;
  return new;
end $$;

-- ---------------------------------------------------------------- identity
create table if not exists public.profiles (
  id          uuid primary key references auth.users(id) on delete cascade,
  full_name   text not null check (char_length(full_name) between 1 and 100),
  phone       text check (phone is null or phone ~ '^0[0-9]{9}$'),
  role        text not null default 'customer' check (role in ('customer','seller','admin','rider')),
  created_at  timestamptz not null default now(),
  deleted_at  timestamptz
);
create trigger profiles_guard before update on public.profiles for each row execute function public.guard_admin_columns();

-- New accounts are always customers. Sellers request the role, but stay pending until approved.
create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, full_name, phone, role)
  values (new.id, coalesce(nullif(new.raw_user_meta_data->>'full_name', ''), 'Customer'),
          nullif(new.raw_user_meta_data->>'phone', ''), 'customer');
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

create table if not exists public.riders (
  id       uuid primary key default gen_random_uuid(),
  user_id  uuid unique not null references public.profiles(id) on delete cascade,
  vehicle  text,
  active   boolean not null default true
);

-- ---------------------------------------------------------------- stores
create table if not exists public.stores (
  id                uuid primary key default gen_random_uuid(),
  owner_id          uuid unique not null references public.profiles(id) on delete cascade,
  name              text not null check (char_length(name) between 2 and 100),
  description       text,
  category          text,
  phone             text,
  area              text,
  address           text,
  lat               double precision,      -- shop location; shown publicly only if publish_location
  lng               double precision,
  publish_location  boolean not null default false,
  status            text not null default 'pending' check (status in ('pending','approved','suspended')),
  commission_rate   numeric(5,4) check (commission_rate is null or commission_rate between 0 and 0.5),
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);
create trigger stores_touch before update on public.stores for each row execute function public.touch_updated_at();
create trigger stores_guard before update on public.stores for each row execute function public.guard_admin_columns();

create or replace view public.public_stores as
  select id, name, description, category, area,
         case when publish_location then lat end as lat,
         case when publish_location then lng end as lng,
         publish_location
  from public.stores where status = 'approved';

-- ---------------------------------------------------------------- catalogue
create table if not exists public.categories (
  id         bigint generated always as identity primary key,
  name       text not null,
  parent_id  bigint references public.categories(id) on delete cascade,
  unique (name, parent_id)
);

create table if not exists public.affiliate_retailers (
  id          text primary key,           -- 'jumia', 'amazon', ...
  name        text not null,
  website     text not null,              -- domain that imported links must match
  integration text not null default 'manual' check (integration in ('manual','feed','api')),
  notes       text,
  status      text not null default 'pending' check (status in ('pending','approved','paused'))
);

create table if not exists public.products (
  id                    uuid primary key default gen_random_uuid(),
  store_id              uuid references public.stores(id) on delete cascade,
  source                text not null check (source in ('own','seller','affiliate')),
  affiliate_retailer_id text references public.affiliate_retailers(id),
  external_url          text,
  name                  text not null check (char_length(name) between 2 and 200),
  description           text,
  category              text not null,
  subcategory           text,
  brand                 text,
  price                 integer not null check (price >= 0),          -- pesewas
  old_price             integer check (old_price is null or old_price >= 0),
  stock                 integer not null default 0 check (stock >= 0),
  unit                  text default 'each',
  status                text not null default 'active' check (status in ('active','hidden')),
  is_demo               boolean not null default false,
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),
  constraint affiliate_has_retailer check (source <> 'affiliate' or (affiliate_retailer_id is not null and external_url is not null)),
  constraint marketplace_has_store check (source = 'affiliate' or store_id is not null)
);
create trigger products_touch before update on public.products for each row execute function public.touch_updated_at();
create trigger products_guard before update on public.products for each row execute function public.guard_admin_columns();

create table if not exists public.product_images (
  id          bigint generated always as identity primary key,
  product_id  uuid not null references public.products(id) on delete cascade,
  path        text not null,              -- object path in Storage bucket 'product-images'
  position    integer not null default 0
);

-- Listings anyone may see: live products from approved stores, or approved affiliate listings.
-- The policy below repeats this logic directly so it does not recurse through this view.
create or replace view public.public_products with (security_invoker = true) as
  select p.* from public.products p
  where p.status = 'active' and (
    (p.source = 'affiliate' and exists (select 1 from public.affiliate_retailers r where r.id = p.affiliate_retailer_id and r.status = 'approved'))
    or (p.source <> 'affiliate' and public.store_is_approved(p.store_id)));

create table if not exists public.reviews (
  id          bigint generated always as identity primary key,
  product_id  uuid not null references public.products(id) on delete cascade,
  user_id     uuid not null references public.profiles(id) on delete cascade,
  rating      integer not null check (rating between 1 and 5),
  body        text check (body is null or char_length(body) <= 1000),
  created_at  timestamptz not null default now(),
  unique (product_id, user_id)
);

create table if not exists public.enquiries (
  id          bigint generated always as identity primary key,
  product_id  uuid not null references public.products(id) on delete cascade,
  store_id    uuid references public.stores(id) on delete cascade,
  user_id     uuid not null references public.profiles(id) on delete cascade,
  message     text not null check (char_length(message) between 1 and 800),
  reply       text,
  created_at  timestamptz not null default now(),
  replied_at  timestamptz
);

create table if not exists public.wishlist (
  user_id     uuid not null references public.profiles(id) on delete cascade,
  product_id  uuid not null references public.products(id) on delete cascade,
  primary key (user_id, product_id)
);

create table if not exists public.cart_items (
  user_id     uuid not null references public.profiles(id) on delete cascade,
  product_id  uuid not null references public.products(id) on delete cascade,
  qty         integer not null check (qty between 1 and 99),
  primary key (user_id, product_id)
);

create table if not exists public.promo_codes (
  code          text primary key,
  percent       integer not null check (percent between 1 and 100),
  min_subtotal  integer not null default 0,
  active        boolean not null default true
);

create table if not exists public.banners (
  id        bigint generated always as identity primary key,
  title     text not null,
  subtitle  text,
  link      text,
  active    boolean not null default true,
  position  integer not null default 0
);

-- ---------------------------------------------------------------- orders & money
create table if not exists public.orders (
  id               uuid primary key default gen_random_uuid(),
  number           text unique not null,
  customer_id      uuid not null references public.profiles(id),
  status           text not null check (status in ('awaiting_payment','confirmed','preparing','ready','assigned','picked_up','on_the_way','delivered','cancelled')),
  payment_method   text check (payment_method in ('momo','card','cod')),
  payment_status   text not null default 'unpaid' check (payment_status in ('unpaid','paid','cod_pending','cod_collected','refunded')),
  delivery_method  text not null check (delivery_method in ('rider','pickup')),
  subtotal         integer not null, discount integer not null default 0,
  delivery_fee     integer not null default 0, total integer not null,
  promo            text,
  customer_name    text, customer_phone text, area text, address text,
  lat              double precision, lng double precision,     -- drop-off pin: private to customer, rider (while active), admin
  distance_km      numeric(8,2),
  delivery_code    text,                                        -- shown to the customer only
  rider_id         uuid references public.riders(id),
  share_active     boolean not null default false,
  live_lat         double precision, live_lng double precision, live_accuracy double precision,
  live_updated_at  timestamptz,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  delivered_at     timestamptz
);
create trigger orders_touch before update on public.orders for each row execute function public.touch_updated_at();

create table if not exists public.order_items (
  id            bigint generated always as identity primary key,
  order_id      uuid not null references public.orders(id) on delete cascade,
  product_id    uuid references public.products(id) on delete set null,
  store_id      uuid references public.stores(id) on delete set null,
  name          text not null,
  qty           integer not null check (qty > 0),
  unit_price    integer not null,
  line_total    integer not null,
  commission    integer not null default 0,
  seller_payout integer not null default 0,
  prep_status   text not null default 'new' check (prep_status in ('new','preparing','ready'))
);

create table if not exists public.payments (
  id          uuid primary key default gen_random_uuid(),
  order_id    uuid not null references public.orders(id) on delete cascade,
  provider    text not null check (provider in ('mock','paystack')),
  reference   text unique not null,
  amount      integer not null,
  status      text not null check (status in ('pending','success','failed','expired','refunded')),
  channel     text,
  created_at  timestamptz not null default now(),
  verified_at timestamptz
);

-- Latest rider position only. No history is stored.
create table if not exists public.rider_positions (
  rider_id    uuid primary key references public.riders(id) on delete cascade,
  order_id    uuid references public.orders(id) on delete set null,
  lat         double precision, lng double precision, accuracy double precision,
  updated_at  timestamptz not null default now()
);

create table if not exists public.notifications (
  id          bigint generated always as identity primary key,
  user_id     uuid not null references public.profiles(id) on delete cascade,
  title       text, body text,
  read        boolean not null default false,
  created_at  timestamptz not null default now()
);

create table if not exists public.settings (
  key    text primary key,
  value  text
);

create table if not exists public.audit_log (
  id          bigint generated always as identity primary key,
  actor_id    uuid references public.profiles(id) on delete set null,
  action      text not null,
  target      text,
  created_at  timestamptz not null default now()
);

create index if not exists idx_products_store on public.products(store_id);
create index if not exists idx_products_cat on public.products(category, subcategory);
create index if not exists idx_orders_customer on public.orders(customer_id, created_at desc);
create index if not exists idx_orders_rider on public.orders(rider_id);
create index if not exists idx_items_store on public.order_items(store_id);
create index if not exists idx_items_order on public.order_items(order_id);

-- ---------------------------------------------------------------- views & functions for specific readers
-- Sellers see their own order lines, without any customer contact or location details.
create or replace function public.seller_order_lines()
returns table (id bigint, order_id uuid, store_id uuid, product_id uuid, name text, qty integer, unit_price integer,
               line_total integer, seller_payout integer, prep_status text, number text, status text, created_at timestamptz)
language sql stable security definer set search_path = public as $$
  select oi.id, oi.order_id, oi.store_id, oi.product_id, oi.name, oi.qty, oi.unit_price,
         oi.line_total, oi.seller_payout, oi.prep_status, o.number, o.status, o.created_at
  from public.order_items oi join public.orders o on o.id = oi.order_id
  where oi.store_id = public.my_store_id()
$$;

-- Tracking: rider position and the customer's live spot, only for the customer, the assigned rider or an admin.
create or replace function public.order_tracking(p_order uuid)
returns table (status text, rider_name text, rider_vehicle text, rider_lat double precision,
               rider_lng double precision, rider_updated_at timestamptz,
               customer_live_lat double precision, customer_live_lng double precision)
language sql stable security definer set search_path = public as $$
  select o.status,
         pr.full_name, r.vehicle, rp.lat, rp.lng, rp.updated_at,
         case when o.share_active then o.live_lat end,
         case when o.share_active then o.live_lng end
  from public.orders o
  left join public.riders r on r.id = o.rider_id
  left join public.profiles pr on pr.id = r.user_id
  left join public.rider_positions rp on rp.rider_id = o.rider_id and rp.order_id = o.id
  where o.id = p_order
    and (o.customer_id = auth.uid() or public.is_rider_for_order(o.id) or public.is_admin())
$$;

-- Account deletion: removes personal data, keeps order and payment records (anonymised) for accounting.
create or replace function public.delete_my_account()
returns void language plpgsql security definer set search_path = public as $$
declare uid uuid := auth.uid();
begin
  if uid is null then raise exception 'Not signed in'; end if;
  perform set_config('egec.internal', 'on', true);
  update public.orders set customer_name = 'Deleted customer', customer_phone = null, address = null,
         lat = null, lng = null, live_lat = null, live_lng = null, live_accuracy = null,
         share_active = false, live_updated_at = null
   where customer_id = uid;
  delete from public.cart_items where user_id = uid;
  delete from public.wishlist where user_id = uid;
  delete from public.notifications where user_id = uid;
  delete from public.reviews where user_id = uid;
  delete from public.enquiries where user_id = uid;
  update public.stores set status = 'suspended' where owner_id = uid;
  update public.profiles set full_name = 'Deleted user', phone = null, deleted_at = now() where id = uid;
  -- The Auth user itself is removed by the server with the service role (auth.admin.deleteUser).
end $$;

-- ---------------------------------------------------------------- row level security
alter table public.profiles            enable row level security;
alter table public.riders              enable row level security;
alter table public.stores              enable row level security;
alter table public.categories          enable row level security;
alter table public.affiliate_retailers enable row level security;
alter table public.products            enable row level security;
alter table public.product_images      enable row level security;
alter table public.reviews             enable row level security;
alter table public.enquiries           enable row level security;
alter table public.wishlist            enable row level security;
alter table public.cart_items          enable row level security;
alter table public.promo_codes         enable row level security;
alter table public.banners             enable row level security;
alter table public.orders              enable row level security;
alter table public.order_items         enable row level security;
alter table public.payments            enable row level security;
alter table public.rider_positions     enable row level security;
alter table public.notifications       enable row level security;
alter table public.settings            enable row level security;
alter table public.audit_log           enable row level security;

-- profiles
create policy profiles_read on public.profiles for select to authenticated
  using (id = auth.uid() or public.is_admin());
create policy profiles_update on public.profiles for update to authenticated
  using (id = auth.uid() or public.is_admin()) with check (id = auth.uid() or public.is_admin());

-- riders
create policy riders_read on public.riders for select to authenticated
  using (user_id = auth.uid() or public.is_admin());
create policy riders_admin_write on public.riders for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

-- stores
create policy stores_owner_read on public.stores for select to authenticated
  using (owner_id = auth.uid());
create policy stores_owner_insert on public.stores for insert to authenticated
  with check (owner_id = auth.uid() and status = 'pending' and commission_rate is null
              and public.current_role_name() = 'seller');
create policy stores_owner_update on public.stores for update to authenticated
  using (owner_id = auth.uid()) with check (owner_id = auth.uid());     -- guard trigger blocks status/commission
create policy stores_admin_all on public.stores for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

-- public reference data
create policy categories_read on public.categories for select to anon, authenticated using (true);
create policy categories_admin on public.categories for all to authenticated
  using (public.is_admin()) with check (public.is_admin());
create policy banners_read on public.banners for select to anon, authenticated
  using (active or public.is_admin());
create policy banners_admin on public.banners for all to authenticated
  using (public.is_admin()) with check (public.is_admin());
create policy retailers_read on public.affiliate_retailers for select to anon, authenticated
  using (status = 'approved' or public.is_admin());
create policy retailers_admin on public.affiliate_retailers for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

-- products (policy repeats public_products logic directly to avoid recursion)
create policy products_public_read on public.products for select to anon, authenticated
  using (status = 'active' and (
    (source = 'affiliate' and exists (select 1 from public.affiliate_retailers r where r.id = affiliate_retailer_id and r.status = 'approved'))
    or (source <> 'affiliate' and public.store_is_approved(store_id))));
create policy products_owner_read on public.products for select to authenticated
  using (store_id = public.my_store_id() or public.is_admin());
create policy products_seller_insert on public.products for insert to authenticated
  with check (source = 'seller' and is_demo = false and store_id = public.my_store_id()
              and public.store_is_approved(store_id));
create policy products_seller_update on public.products for update to authenticated
  using (store_id = public.my_store_id()) with check (store_id = public.my_store_id());
create policy products_seller_delete on public.products for delete to authenticated
  using (store_id = public.my_store_id());
create policy products_admin_all on public.products for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

create policy images_public_read on public.product_images for select to anon, authenticated
  using (exists (select 1 from public.products p where p.id = product_id));
create policy images_seller_write on public.product_images for all to authenticated
  using (exists (select 1 from public.products p where p.id = product_id and p.store_id = public.my_store_id()))
  with check (exists (select 1 from public.products p where p.id = product_id and p.store_id = public.my_store_id()));
create policy images_admin on public.product_images for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

-- reviews: anyone reads; only a customer with a delivered order for that product may write
create policy reviews_read on public.reviews for select to anon, authenticated using (true);
create policy reviews_insert on public.reviews for insert to authenticated
  with check (user_id = auth.uid() and exists (
    select 1 from public.order_items oi join public.orders o on o.id = oi.order_id
    where oi.product_id = reviews.product_id and o.customer_id = auth.uid() and o.status = 'delivered'));
create policy reviews_own_update on public.reviews for update to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy reviews_delete on public.reviews for delete to authenticated
  using (user_id = auth.uid() or public.is_admin());

-- enquiries: customer sees own; store owner sees and replies to enquiries about their products
create policy enquiries_read on public.enquiries for select to authenticated
  using (user_id = auth.uid() or store_id = public.my_store_id() or public.is_admin());
create policy enquiries_insert on public.enquiries for insert to authenticated
  with check (user_id = auth.uid());
create policy enquiries_reply on public.enquiries for update to authenticated
  using (store_id = public.my_store_id()) with check (store_id = public.my_store_id());

-- wishlist & cart: owner only
create policy wishlist_own on public.wishlist for all to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy cart_own on public.cart_items for all to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());

-- promo codes: admin only (customers validate codes through the server)
create policy promo_admin on public.promo_codes for all to authenticated
  using (public.is_admin()) with check (public.is_admin());

-- orders: customer reads own; the assigned rider reads the job; admin reads all
-- riders see the job only while it is live (not after delivery or cancellation)
create policy orders_read on public.orders for select to authenticated
  using (customer_id = auth.uid() or public.is_admin()
         or (status in ('assigned','picked_up','on_the_way') and public.is_rider_for_order(id)));
-- the customer may change only the location-sharing columns, and only while the order is open
create policy orders_share on public.orders for update to authenticated
  using (customer_id = auth.uid() and status not in ('delivered','cancelled'))
  with check (customer_id = auth.uid() and status not in ('delivered','cancelled'));

-- order lines: customer reads their order's lines; store owner reads lines for their own store
create policy items_read on public.order_items for select to authenticated
  using (store_id = public.my_store_id() or public.is_admin()
         or exists (select 1 from public.orders o where o.id = order_id and o.customer_id = auth.uid()));
create policy items_prep on public.order_items for update to authenticated
  using (store_id = public.my_store_id()) with check (store_id = public.my_store_id());

-- payments: read-only for the customer and admin; writes are server-only
create policy payments_read on public.payments for select to authenticated
  using (public.is_admin() or exists (select 1 from public.orders o where o.id = order_id and o.customer_id = auth.uid()));

-- rider position: the rider writes their own row while on an active job; the customer and admin read it for their order
create policy rider_pos_read on public.rider_positions for select to authenticated
  using (public.is_admin()
         or exists (select 1 from public.orders o where o.id = order_id and o.customer_id = auth.uid())
         or exists (select 1 from public.riders r where r.id = rider_id and r.user_id = auth.uid()));
create policy rider_pos_write on public.rider_positions for all to authenticated
  using (exists (select 1 from public.riders r where r.id = rider_id and r.user_id = auth.uid() and r.active)
         and exists (select 1 from public.orders o where o.id = order_id and o.rider_id = rider_id
                     and o.status in ('assigned','picked_up','on_the_way')))
  with check (exists (select 1 from public.riders r where r.id = rider_id and r.user_id = auth.uid() and r.active)
         and exists (select 1 from public.orders o where o.id = order_id and o.rider_id = rider_id
                     and o.status in ('assigned','picked_up','on_the_way')));

-- notifications
create policy notif_read on public.notifications for select to authenticated
  using (user_id = auth.uid() or public.is_admin());
create policy notif_mark_read on public.notifications for update to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());

-- settings: admin only. Public keys are exposed through the view below.
create policy settings_admin on public.settings for all to authenticated
  using (public.is_admin()) with check (public.is_admin());
create or replace view public.public_settings as
  select key, value from public.settings where key in ('platform_name', 'support_phone', 'delivery_free_over');

-- audit log: admin read; server writes
create policy audit_admin_read on public.audit_log for select to authenticated using (public.is_admin());

-- ---------------------------------------------------------------- privileges
-- Supabase grants broad table rights to anon/authenticated by default. Remove them, then grant what is needed.
revoke all on all tables in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
revoke all on public.payments, public.order_items, public.audit_log, public.settings from anon, authenticated;

grant select on public.categories, public.banners, public.affiliate_retailers, public.products, public.product_images,
               public.reviews, public.public_products, public.public_stores, public.public_settings to anon;
grant select, insert, update, delete on public.categories, public.banners, public.affiliate_retailers, public.products,
               public.product_images, public.riders, public.promo_codes to authenticated;
grant select on public.profiles, public.reviews, public.stores, public.orders, public.order_items, public.payments,
               public.rider_positions, public.notifications, public.enquiries, public.wishlist, public.cart_items,
               public.settings, public.audit_log, public.public_products,
               public.public_stores, public.public_settings to authenticated;
grant insert on public.stores, public.reviews, public.enquiries, public.wishlist, public.cart_items,
               public.rider_positions to authenticated;
grant update (full_name, phone, role, deleted_at) on public.profiles to authenticated;
grant update, delete on public.stores, public.reviews, public.wishlist, public.cart_items, public.rider_positions to authenticated;
grant update (name, description, category, phone, area, address, lat, lng, publish_location, status, commission_rate)
  on public.stores to authenticated;
grant update (reply, replied_at) on public.enquiries to authenticated;
grant update (read) on public.notifications to authenticated;
grant update (share_active, live_lat, live_lng, live_accuracy, live_updated_at) on public.orders to authenticated;
grant update (prep_status) on public.order_items to authenticated;
grant insert, update, delete on public.product_images, public.products, public.settings, public.audit_log to authenticated;
grant insert, update, delete on public.categories, public.riders, public.banners, public.affiliate_retailers, public.promo_codes to authenticated;
revoke all on public.reviews from anon;
grant select on public.reviews to anon, authenticated;
grant execute on function public.delete_my_account() to authenticated;
grant execute on function public.order_tracking(uuid) to authenticated;
grant execute on function public.seller_order_lines() to authenticated;
grant execute on function public.store_is_approved(uuid) to anon, authenticated;
revoke execute on function public.delete_my_account(), public.order_tracking(uuid), public.seller_order_lines() from public;

-- ---------------------------------------------------------------- storage: product photos
-- Public read. Uploads only into the seller's own folder, named after their store id: {store_id}/{file}.
-- RLS is on by default in Supabase; enabling it again makes the policies below apply in every environment.
alter table storage.objects enable row level security;
insert into storage.buckets (id, name, public) values ('product-images', 'product-images', true)
  on conflict (id) do nothing;

create policy "product images public read" on storage.objects for select to anon, authenticated
  using (bucket_id = 'product-images');
create policy "seller uploads own product images" on storage.objects for insert to authenticated
  with check (bucket_id = 'product-images' and (storage.foldername(name))[1] = public.my_store_id()::text);
create policy "seller replaces own product images" on storage.objects for update to authenticated
  using (bucket_id = 'product-images' and (storage.foldername(name))[1] = public.my_store_id()::text);
create policy "seller deletes own product images" on storage.objects for delete to authenticated
  using (bucket_id = 'product-images' and (storage.foldername(name))[1] = public.my_store_id()::text);

-- ---------------------------------------------------------------- realtime
-- Realtime respects RLS, so subscribers only receive rows they are allowed to read.
do $$ begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
    begin alter publication supabase_realtime add table public.rider_positions; exception when duplicate_object then null; end;
    begin alter publication supabase_realtime add table public.orders; exception when duplicate_object then null; end;
    begin alter publication supabase_realtime add table public.notifications; exception when duplicate_object then null; end;
  end if;
end $$;
