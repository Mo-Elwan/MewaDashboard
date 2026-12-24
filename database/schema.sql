-- ============================================================================
-- Naama DXP Dashboard — PostgreSQL / Supabase schema
-- ----------------------------------------------------------------------------
-- Target: Supabase (PostgreSQL 15+). Run this file FIRST, then seed.sql.
-- Prerequisites provided by Supabase: schemas auth/storage, roles
-- anon / authenticated / service_role, and auth.users.
-- On plain PostgreSQL create those roles and a stub auth.users first
-- (see database/README.md §10); this file intentionally does not create
-- auth objects or any user, password, token or secret.
--
-- Design rules
--   * Stable TEXT keys compatible with Excel/CSV imports:
--     service_id, filter_id, option_id, source_id, field_id, ...
--     Keys are lowercase slugs and must never be recycled for another meaning.
--   * Display/content data (sections, cards, texts, theme) is separated from
--     measured facts, from identity (Supabase Auth + profiles/roles) and from
--     secrets (never stored here; service-role key lives only on the server).
--   * Facts are period aggregates only. No beneficiary-level PII is stored.
--   * Public (anon) reads see published, non-hidden rows only (RLS).
--     Writes require an authenticated profile with an explicit permission,
--     or the server-side service_role (which bypasses RLS by design).
--   * staging.* is private: no grants for anon/authenticated, RLS on,
--     no policies. Only service_role / direct SQL can touch it.
-- ============================================================================

begin;

-- gen_random_uuid() is core PostgreSQL since v13; no extension is required.
create schema if not exists staging;

-- ----------------------------------------------------------------------------
-- Shared domains
-- ----------------------------------------------------------------------------
do $$ begin
  create domain public.stable_key as text
    check (value ~ '^[a-z0-9][a-z0-9_+.-]*$' and length(value) between 1 and 120);
exception when duplicate_object then null; end $$;

do $$ begin
  create domain public.publication_status as text
    check (value in ('draft','published','archived'));
exception when duplicate_object then null; end $$;

do $$ begin
  create domain public.hex_color as text
    check (value ~ '^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$');
exception when duplicate_object then null; end $$;

do $$ begin
  create domain public.share_ratio as numeric(9,6)
    check (value >= 0 and value <= 1);
exception when duplicate_object then null; end $$;

do $$ begin
  create domain public.pct_value as numeric(9,4)
    check (value >= 0 and value <= 100);
exception when duplicate_object then null; end $$;

-- ============================================================================
-- 1) IDENTITY & AUTHORIZATION  (Supabase Auth owns credentials; never here)
-- ============================================================================

create table if not exists public.profiles (
  id            uuid primary key references auth.users(id) on delete cascade,
  display_name  text not null default '',
  department    text not null default '',
  avatar_url    text,                       -- public URL only, never a data: secret
  is_active     boolean not null default true,
  expires_at    timestamptz,
  last_login_at timestamptz,                -- maintained by server code, optional
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
comment on table public.profiles is
  'One row per Supabase Auth user. No passwords/tokens: auth.users owns credentials.';

create table if not exists public.roles (
  role_id     public.stable_key primary key,
  name_ar     text not null,
  name_en     text not null,
  description text not null default '',
  is_system   boolean not null default false,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create table if not exists public.permissions (
  permission_id public.stable_key primary key,   -- e.g. content.write, data.write
  name_ar       text not null,
  name_en       text not null,
  description   text not null default '',
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

create table if not exists public.profile_roles (
  profile_id uuid not null references public.profiles(id) on delete cascade,
  role_id    public.stable_key not null references public.roles(role_id) on delete cascade,
  granted_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (profile_id, role_id)
);

create table if not exists public.role_permissions (
  role_id       public.stable_key not null references public.roles(role_id) on delete cascade,
  permission_id public.stable_key not null references public.permissions(permission_id) on delete cascade,
  created_at    timestamptz not null default now(),
  primary key (role_id, permission_id)
);

-- Per-user overrides on top of roles. effect='deny' always wins over 'allow'.
create table if not exists public.profile_permissions (
  profile_id    uuid not null references public.profiles(id) on delete cascade,
  permission_id public.stable_key not null references public.permissions(permission_id) on delete cascade,
  effect        text not null check (effect in ('allow','deny')),
  granted_by    uuid references public.profiles(id) on delete set null,
  created_at    timestamptz not null default now(),
  primary key (profile_id, permission_id)
);

-- Permission check used by RLS. SECURITY DEFINER so policies can read the
-- grant tables without recursive RLS; search_path is pinned.
create or replace function public.has_permission(p_permission text)
returns boolean
language sql stable security definer set search_path = public
as $$
  select exists (
    select 1 from public.profiles pr
    where pr.id = auth.uid() and pr.is_active
      and (pr.expires_at is null or pr.expires_at > now())
  )
  and not exists (
    select 1 from public.profile_permissions pp
    where pp.profile_id = auth.uid()
      and pp.permission_id = p_permission and pp.effect = 'deny'
  )
  and (
    exists (  -- direct allow
      select 1 from public.profile_permissions pp
      where pp.profile_id = auth.uid()
        and pp.permission_id = p_permission and pp.effect = 'allow'
    )
    or exists (  -- via a role
      select 1
      from public.profile_roles prl
      join public.role_permissions rp on rp.role_id = prl.role_id
      where prl.profile_id = auth.uid() and rp.permission_id = p_permission
    )
    or exists (  -- super admin role grants everything (unless denied above)
      select 1 from public.profile_roles prl
      where prl.profile_id = auth.uid() and prl.role_id = 'super_admin'
    )
  );
$$;

create or replace function public.is_admin()
returns boolean language sql stable security definer set search_path = public
as $$ select public.has_permission('admin.all'); $$;

-- ============================================================================
-- 2) REFERENCE DATA: sources, taxonomy, channels, statuses, demographics
--    Common columns: publication_status / is_hidden gate public reads;
--    is_demo marks simulated seed values that must be replaced by real data.
-- ============================================================================

create table if not exists public.data_sources (
  source_id          public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  description_ar     text not null default '',
  description_en     text not null default '',
  is_builtin         boolean not null default false,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.reporting_periods (
  period_id          public.stable_key primary key,  -- e.g. 2026-01, 2026-q1, 2026-ytd-09
  label_ar           text not null,
  label_en           text not null,
  starts_on          date not null,
  ends_on            date not null,
  grain              text not null default 'month'
                     check (grain in ('day','week','month','quarter','year','custom')),
  is_current         boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (ends_on >= starts_on)
);
create unique index if not exists reporting_periods_one_current
  on public.reporting_periods (is_current) where is_current;

-- Service taxonomy: category (svcCat) x main class x sub class (of a main class)
create table if not exists public.service_categories (
  category_id        public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.service_main_classes (
  main_class_id      public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.service_sub_classes (
  sub_class_id       public.stable_key primary key,
  main_class_id      public.stable_key not null
                     references public.service_main_classes(main_class_id),
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique (sub_class_id, main_class_id)   -- target of the composite FK on services
);
create index if not exists service_sub_classes_main_idx
  on public.service_sub_classes (main_class_id);

create table if not exists public.services (
  service_id         public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  category_id        public.stable_key references public.service_categories(category_id),
  main_class_id      public.stable_key references public.service_main_classes(main_class_id),
  sub_class_id       public.stable_key,
  source_id          public.stable_key references public.data_sources(source_id),
  external_ref       text,               -- id in the source system, if different
  status             text not null default 'active'
                     check (status in ('active','suspended','retired','under_analysis')),
  launched_on        date,               -- availability date (date-filter semantics)
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  -- a sub class can only be used together with its own main class
  foreign key (sub_class_id, main_class_id)
    references public.service_sub_classes(sub_class_id, main_class_id),
  check (sub_class_id is null or main_class_id is not null)
);
create index if not exists services_category_idx on public.services (category_id);
create index if not exists services_main_class_idx on public.services (main_class_id);
create index if not exists services_published_idx on public.services (sort_order)
  where publication_status = 'published' and not is_hidden;

create table if not exists public.channels (
  channel_id         public.stable_key primary key,  -- naama_portal / naama_app / tawakkalna
  name_ar            text not null,
  name_en            text not null,
  short_name_ar      text not null default '',
  short_name_en      text not null default '',
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.request_statuses (
  status_id          public.stable_key primary key,  -- completed/returned/draft/rejected/in_progress
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  is_terminal        boolean not null default false,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- Demographic dimensions (lookup tables; values are aggregates, never persons)
create table if not exists public.beneficiary_categories (
  ben_cat_id         public.stable_key primary key,  -- individuals/business/government/voluntary
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.residency_types (
  residency_id       public.stable_key primary key,  -- citizen/resident/visitor/gcc
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.gender_types (
  gender_id          public.stable_key primary key,  -- male/female (+ future values)
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- Special groups incl. Waqar card holders. Flags let queries derive
-- seniors / PwD / Waqar subsets without parsing ids.
create table if not exists public.special_groups (
  special_group_id   public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  is_senior          boolean not null default false,
  is_pwd             boolean not null default false,
  is_waqar           boolean not null default false,  -- Waqar card holders subset
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.age_groups (
  age_group_id       public.stable_key primary key,  -- 18-25, 26-35, ..., 60+
  name_ar            text not null,
  name_en            text not null,
  min_age            integer check (min_age is null or min_age >= 0),
  max_age            integer check (max_age is null or max_age >= 0),
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (min_age is null or max_age is null or max_age >= min_age)
);

create table if not exists public.nationalities (
  nationality_id     public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  iso_country_code   text check (iso_country_code is null or iso_country_code ~ '^[A-Z]{2}$'),
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.delegation_statuses (
  delegation_status_id public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.delegation_types (
  delegation_type_id public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.license_types (
  license_type_id    public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.license_sectors (
  sector_id          public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  category_id        public.stable_key references public.service_categories(category_id),
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.geo_locations (
  location_id        public.stable_key primary key,  -- e.g. sa-riyadh
  country_ar         text not null,
  country_en         text not null,
  city_ar            text not null default '',
  city_en            text not null default '',
  iso_country_code   text check (iso_country_code is null or iso_country_code ~ '^[A-Z]{2}$'),
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.tech_items (
  tech_id            public.stable_key primary key,  -- device-mobile, os-ios, browser-safari
  kind               text not null check (kind in ('device','os','browser')),
  name_ar            text not null,
  name_en            text not null,
  color              public.hex_color,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- Return / rejection reasons, problem fields, complaint causes.
-- service_id is nullable: null = generic reason, set = the service's top reason
-- as modelled in the current dashboard.
create table if not exists public.return_rejection_reasons (
  reason_id          public.stable_key primary key,
  kind               text not null check (kind in ('return','rejection')),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index if not exists reasons_service_idx
  on public.return_rejection_reasons (service_id, kind);

create table if not exists public.problem_fields (
  field_id           public.stable_key primary key,  -- form field/requirement causing returns
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.complaint_causes (
  cause_id           public.stable_key primary key,
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.lucidya_topics (
  topic_id           public.stable_key primary key,
  name_ar            text not null,
  name_en            text not null,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.surveys (
  survey_id          public.stable_key primary key,
  title_ar           text not null,
  title_en           text not null,
  status             text not null default 'published'
                     check (status in ('draft','published','closed','archived')),
  starts_on          date,
  ends_on            date,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (starts_on is null or ends_on is null or ends_on >= starts_on)
);

create table if not exists public.integrations (
  integration_id     public.stable_key primary key,
  integration_group  text not null check (integration_group in ('external','internal','tools')),
  name_ar            text not null,
  name_en            text not null,
  domain_ar          text not null default '',
  domain_en          text not null default '',
  status             text not null default 'candidate'
                     check (status in ('candidate','in_progress','connected','suspended','retired')),
  sync_method        text not null default '',   -- e.g. Real-time API, CDC Streaming
  source_id          public.stable_key references public.data_sources(source_id),
  owner_team         text not null default '',
  notes_ar           text not null default '',
  notes_en           text not null default '',
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index if not exists integrations_group_idx
  on public.integrations (integration_group, sort_order);

create table if not exists public.under_analysis_services (
  analysis_id        public.stable_key primary key,
  service_id         public.stable_key references public.services(service_id) on delete set null,
  category_id        public.stable_key references public.service_categories(category_id),
  name_ar            text not null,
  name_en            text not null,
  stage_ar           text not null default '',
  stage_en           text not null default '',
  progress_pct       public.pct_value not null default 0,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- ============================================================================
-- 3) FILTERS, DASHBOARD FIELDS (49) & FILTER APPLICABILITY
-- ============================================================================

create table if not exists public.filters (
  filter_id          public.stable_key primary key,
  -- Dashboard v5 ids are camelCase (benCat, svcCat, mainClass, subClass);
  -- SQL/Excel ids are the snake_case equivalents (ben_cat, svc_cat,
  -- main_class, sub_class). Mapping table: database/README.md §6.
  kind               text not null default 'select'
                     check (kind in ('date_range','select','custom')),
  label_ar           text not null,
  label_en           text not null,
  from_label_ar      text not null default '',
  from_label_en      text not null default '',
  to_label_ar        text not null default '',
  to_label_en        text not null default '',
  min_date           date,
  max_date           date,
  default_from       date,
  default_to         date,
  is_builtin         boolean not null default true,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (min_date is null or max_date is null or max_date >= min_date),
  check (default_from is null or default_to is null or default_to >= default_from)
);

create table if not exists public.filter_options (
  filter_id          public.stable_key not null references public.filters(filter_id) on delete cascade,
  option_id          public.stable_key not null,   -- 'all' = no restriction
  label_ar           text not null,
  label_en           text not null,
  weight             numeric(12,6) check (weight is null or weight >= 0),
  -- cascading options, e.g. subClass option belongs to a mainClass option
  parent_filter_id   public.stable_key,
  parent_option_id   public.stable_key,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  primary key (filter_id, option_id),
  foreign key (parent_filter_id, parent_option_id)
    references public.filter_options(filter_id, option_id) on delete cascade,
  check ((parent_filter_id is null) = (parent_option_id is null)),
  check (parent_filter_id is null or parent_filter_id <> filter_id)
);
create index if not exists filter_options_parent_idx
  on public.filter_options (parent_filter_id, parent_option_id);

-- ============================================================================
-- 4) DYNAMIC CONTENT / DISPLAY  (separate from facts, identity and secrets)
-- ============================================================================

create table if not exists public.content_sections (
  section_id         public.stable_key primary key,  -- sec-overview, page-integrations, custom
  page_id            public.stable_key not null default 'dashboard',
  nav_id             text not null default '',
  title_ar           text not null,
  title_en           text not null,
  nav_label_ar       text not null default '',
  nav_label_en       text not null default '',
  description_ar     text not null default '',
  description_en     text not null default '',
  source_label_ar    text not null default '',  -- display override; truth is section_data_sources
  source_label_en    text not null default '',
  icon               text not null default '',
  accent_color       public.hex_color,
  is_custom          boolean not null default false,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

create table if not exists public.section_data_sources (
  section_id public.stable_key not null references public.content_sections(section_id) on delete cascade,
  source_id  public.stable_key not null references public.data_sources(source_id) on delete cascade,
  sort_order integer not null default 0,
  publication_status public.publication_status not null default 'draft',
  is_demo    boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (section_id, source_id)
);

-- The 49 dashboard fields/cards that carry filter-applicability metadata.
create table if not exists public.dashboard_fields (
  field_id           public.stable_key primary key,
  section_id         public.stable_key references public.content_sections(section_id) on delete set null,
  kind               text not null default 'card'
                     check (kind in ('kpi','card','chart','table','list','page','custom')),
  label_ar           text not null,
  label_en           text not null,
  description_ar     text not null default '',
  description_en     text not null default '',
  unit_ar            text not null default '',
  unit_en            text not null default '',
  value_format       text not null default 'number'
                     check (value_format in ('number','percent','ratio','seconds','hours','rating','text')),
  definition_ar      text not null default '',  -- agreed KPI definition (see README open items)
  definition_en      text not null default '',
  is_custom          boolean not null default false,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index if not exists dashboard_fields_section_idx
  on public.dashboard_fields (section_id, sort_order);

create table if not exists public.field_data_sources (
  field_id   public.stable_key not null references public.dashboard_fields(field_id) on delete cascade,
  source_id  public.stable_key not null references public.data_sources(source_id) on delete cascade,
  is_primary boolean not null default false,
  sort_order integer not null default 0,
  publication_status public.publication_status not null default 'draft',
  is_demo    boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (field_id, source_id)
);

-- One row per (field, filter): applies / conditional / not_applicable.
-- Absence of a row means "not yet classified" and must not be read as applies.
create table if not exists public.field_filter_applicability (
  field_id      public.stable_key not null references public.dashboard_fields(field_id) on delete cascade,
  filter_id     public.stable_key not null references public.filters(filter_id) on delete cascade,
  applicability text not null check (applicability in ('applies','conditional','not_applicable')),
  note_ar       text not null default '',
  note_en       text not null default '',
  publication_status public.publication_status not null default 'draft',
  is_demo       boolean not null default false,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  primary key (field_id, filter_id)
);
create index if not exists applicability_filter_idx
  on public.field_filter_applicability (filter_id, applicability);

create table if not exists public.content_cards (
  card_id            public.stable_key primary key,
  section_id         public.stable_key not null references public.content_sections(section_id) on delete cascade,
  field_id           public.stable_key references public.dashboard_fields(field_id) on delete set null,
  kind               text not null default 'card'
                     check (kind in ('kpi','card','chart','table','list','text','custom')),
  title_ar           text not null default '',
  title_en           text not null default '',
  subtitle_ar        text not null default '',
  subtitle_en        text not null default '',
  icon               text not null default '',
  accent_color       public.hex_color,
  display_config     jsonb not null default '{}'::jsonb,  -- layout only, no secrets, no facts
  is_custom          boolean not null default false,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (jsonb_typeof(display_config) = 'object')
);
create index if not exists content_cards_section_idx
  on public.content_cards (section_id, sort_order);

-- Generic editable list/table/chart rows inside a card (dynamic content).
-- Measured values that need filtering belong in fact tables, not here.
create table if not exists public.content_items (
  item_id            public.stable_key primary key,
  card_id            public.stable_key not null references public.content_cards(card_id) on delete cascade,
  parent_item_id     public.stable_key references public.content_items(item_id) on delete cascade,
  item_kind          text not null default 'row'
                     check (item_kind in ('row','point','column','step','link','text','custom')),
  label_ar           text not null default '',
  label_en           text not null default '',
  description_ar     text not null default '',
  description_en     text not null default '',
  value_numeric      numeric,
  value_text_ar      text not null default '',
  value_text_en      text not null default '',
  unit_ar            text not null default '',
  unit_en            text not null default '',
  color              public.hex_color,
  payload            jsonb not null default '{}'::jsonb,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (jsonb_typeof(payload) = 'object'),
  check (parent_item_id is null or parent_item_id <> item_id)
);
create index if not exists content_items_card_idx
  on public.content_items (card_id, sort_order);

-- Editable blocks in header / banner / footer / login screen.
create table if not exists public.content_blocks (
  block_id           public.stable_key primary key,
  placement          text not null check (placement in ('header','banner','footer','login','hero')),
  title_ar           text not null default '',
  title_en           text not null default '',
  body_ar            text not null default '',
  body_en            text not null default '',
  link_url           text check (link_url is null or link_url ~ '^https?://'),
  display_config     jsonb not null default '{}'::jsonb,
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (jsonb_typeof(display_config) = 'object')
);

-- UI strings (i18n + admin literal-text overrides). One row per key+locale.
create table if not exists public.ui_texts (
  text_key           text not null check (length(text_key) between 1 and 200),
  locale             text not null check (locale in ('ar','en')),
  value              text not null,
  context            text not null default '',  -- where it appears / admin override note
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  primary key (text_key, locale)
);

-- Branding / theme / language / export display settings (settings v5 display
-- layer). The key check is a guard rail: credentials must never land here.
create table if not exists public.theme_settings (
  setting_key        text primary key check (length(setting_key) between 1 and 120),
  value              jsonb not null,
  value_type         text not null default 'string'
                     check (value_type in ('string','number','boolean','color','url','object','array')),
  description        text not null default '',
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (setting_key !~* '(password|passwd|secret|token|api[_-]?key|credential)')
);

-- Platform / KPI calculation parameters (PLATFORM_PARAMS in the dashboard).
-- Exactly one typed value column is used, per value_type.
create table if not exists public.platform_params (
  param_id           public.stable_key primary key,
  label_ar           text not null default '',
  label_en           text not null default '',
  value_type         text not null check (value_type in ('number','date','text','boolean')),
  value_numeric      numeric,
  value_date         date,
  value_text         text,
  value_boolean      boolean,
  unit               text not null default '',
  description_ar     text not null default '',
  description_en     text not null default '',
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (
    (value_type = 'number'  and value_numeric is not null and value_date is null and value_text is null and value_boolean is null) or
    (value_type = 'date'    and value_date is not null and value_numeric is null and value_text is null and value_boolean is null) or
    (value_type = 'text'    and value_text is not null and value_numeric is null and value_date is null and value_boolean is null) or
    (value_type = 'boolean' and value_boolean is not null and value_numeric is null and value_date is null and value_text is null)
  )
);

-- Columns of the per-service detailed table (show/hide/order/format).
create table if not exists public.table_column_definitions (
  column_id          public.stable_key primary key,
  field_id           public.stable_key references public.dashboard_fields(field_id) on delete set null,
  label_ar           text not null,
  label_en           text not null,
  value_format       text not null default 'number'
                     check (value_format in ('number','percent','ratio','seconds','hours','rating','text')),
  sort_order         integer not null default 0,
  is_hidden          boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);

-- Versioned settings snapshots (v5 import/export, backups, draft->publish).
-- Payload is the display/content config only; credential keys are rejected.
create table if not exists public.content_snapshots (
  snapshot_id        uuid primary key default gen_random_uuid(),
  label              text not null default '',
  config_version     integer not null default 5 check (config_version > 0),
  status             text not null default 'draft'
                     check (status in ('draft','published','archived','backup')),
  payload            jsonb not null,
  created_by         uuid references public.profiles(id) on delete set null,
  published_at       timestamptz,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (jsonb_typeof(payload) = 'object'),
  check (not (payload ?| array['adminPassword','password','passwd','secret','token','apiKey','serviceRoleKey'])),
  check (status <> 'published' or published_at is not null)
);
create index if not exists content_snapshots_status_idx
  on public.content_snapshots (status, created_at desc);

-- ============================================================================
-- 5) MEASURED FACTS  (period aggregates only; null dimension = "all")
--    Every fact carries source_id + publication_status + is_demo so demo /
--    simulated values can never be mistaken for source-system truth.
-- ============================================================================

-- Fact tables use UNIQUE NULLS NOT DISTINCT (PG15+) instead of a PK,
-- because dimension columns are nullable (null = total across dimension).
-- Headline KPI values per period (field_id = dashboard_fields.field_id).
create table if not exists public.kpi_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  field_id           public.stable_key not null references public.dashboard_fields(field_id),
  service_id         public.stable_key references public.services(service_id),
  channel_id         public.stable_key references public.channels(channel_id),
  status_id          public.stable_key references public.request_statuses(status_id),
  source_id          public.stable_key references public.data_sources(source_id),
  value              numeric not null,
  numerator          numeric check (numerator is null or numerator >= 0),
  denominator        numeric check (denominator is null or denominator > 0),
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, field_id, service_id, channel_id, status_id, source_id)
);
create index if not exists kpi_facts_field_idx on public.kpi_facts (field_id, period_id);

-- One row per service x period: the current SERVICES metrics block.
create table if not exists public.service_period_metrics (
  period_id            public.stable_key not null references public.reporting_periods(period_id),
  service_id           public.stable_key not null references public.services(service_id) on delete cascade,
  source_id            public.stable_key references public.data_sources(source_id),
  requests_total       bigint not null default 0 check (requests_total >= 0),
  requests_completed   bigint not null default 0 check (requests_completed >= 0),
  requests_in_progress bigint not null default 0 check (requests_in_progress >= 0),
  requests_returned    bigint not null default 0 check (requests_returned >= 0),
  requests_rejected    bigint not null default 0 check (requests_rejected >= 0),
  requests_draft       bigint not null default 0 check (requests_draft >= 0),
  visits               bigint not null default 0 check (visits >= 0),          -- Hotjar
  beneficiaries_requested bigint not null default 0 check (beneficiaries_requested >= 0),
  beneficiaries_visited   bigint not null default 0 check (beneficiaries_visited >= 0),
  bounce_rate_pct      public.pct_value,                                        -- Hotjar
  favorites            bigint not null default 0 check (favorites >= 0),
  searches             bigint not null default 0 check (searches >= 0),
  avg_completion_seconds numeric(12,2) check (avg_completion_seconds is null or avg_completion_seconds >= 0),
  total_completion_hours numeric(14,2) check (total_completion_hours is null or total_completion_hours >= 0),
  speed_group          text check (speed_group is null or speed_group in ('fast','slow')),
  avg_rating           numeric(4,2) check (avg_rating is null or (avg_rating >= 0 and avg_rating <= 5)),
  complaints_count     bigint not null default 0 check (complaints_count >= 0),
  lucidya_positive     bigint not null default 0 check (lucidya_positive >= 0),
  lucidya_negative     bigint not null default 0 check (lucidya_negative >= 0),
  lucidya_interactions bigint not null default 0 check (lucidya_interactions >= 0),
  publication_status   public.publication_status not null default 'draft',
  is_demo              boolean not null default false,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, source_id),
  -- status split may not exceed the stated total (tolerates partial imports
  -- where total is loaded before the split, but never an impossible split)
  check (requests_completed + requests_in_progress + requests_returned
         + requests_rejected + requests_draft <= requests_total
         or requests_total = 0)
);
create index if not exists service_metrics_service_idx
  on public.service_period_metrics (service_id, period_id);

-- Requests sliced by any combination of dimensions. This single fact powers
-- status, channel, beneficiary-type and monthly-trend views: use monthly
-- reporting_periods for the trend, channel/status rows for those breakdowns.
-- A null dimension means the row is the total across that dimension; loaders
-- must not mix total rows and sliced rows for the same period+source.
create table if not exists public.request_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  channel_id         public.stable_key references public.channels(channel_id),
  status_id          public.stable_key references public.request_statuses(status_id),
  ben_cat_id         public.stable_key references public.beneficiary_categories(ben_cat_id),
  residency_id       public.stable_key references public.residency_types(residency_id),
  gender_id          public.stable_key references public.gender_types(gender_id),
  special_group_id   public.stable_key references public.special_groups(special_group_id),
  age_group_id       public.stable_key references public.age_groups(age_group_id),
  nationality_id     public.stable_key references public.nationalities(nationality_id),
  source_id          public.stable_key references public.data_sources(source_id),
  request_count      bigint not null check (request_count >= 0),
  beneficiary_count  bigint check (beneficiary_count is null or beneficiary_count >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (
    period_id, service_id, channel_id, status_id, ben_cat_id, residency_id,
    gender_id, special_group_id, age_group_id, nationality_id, source_id)
);
create index if not exists request_facts_period_idx on public.request_facts (period_id, status_id);
create index if not exists request_facts_channel_idx on public.request_facts (period_id, channel_id);
create index if not exists request_facts_service_idx on public.request_facts (service_id, period_id);

-- Monthly trend points / simulation factors (MONTHS in the dashboard).
create table if not exists public.request_trend_points (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  channel_id         public.stable_key references public.channels(channel_id),
  status_id          public.stable_key references public.request_statuses(status_id),
  source_id          public.stable_key references public.data_sources(source_id),
  request_count      bigint check (request_count is null or request_count >= 0),
  trend_factor       numeric(10,6) check (trend_factor is null or trend_factor >= 0),
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, channel_id, status_id, source_id),
  check (request_count is not null or trend_factor is not null)
);

-- Registered beneficiaries sliced by demographics, incl. Waqar holders.
-- Definition (cumulative snapshot vs new in period) must be fixed per
-- dashboard_fields.definition_* before real loading; see README open items.
create table if not exists public.beneficiary_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  ben_cat_id         public.stable_key references public.beneficiary_categories(ben_cat_id),
  residency_id       public.stable_key references public.residency_types(residency_id),
  gender_id          public.stable_key references public.gender_types(gender_id),
  special_group_id   public.stable_key references public.special_groups(special_group_id),
  age_group_id       public.stable_key references public.age_groups(age_group_id),
  nationality_id     public.stable_key references public.nationalities(nationality_id),
  source_id          public.stable_key references public.data_sources(source_id),
  registered_count   bigint check (registered_count is null or registered_count >= 0),
  waqar_count        bigint check (waqar_count is null or waqar_count >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (
    period_id, ben_cat_id, residency_id, gender_id, special_group_id,
    age_group_id, nationality_id, source_id),
  check (registered_count is not null or share_ratio is not null),
  check (waqar_count is null or registered_count is null or waqar_count <= registered_count)
);
create index if not exists beneficiary_facts_period_idx on public.beneficiary_facts (period_id);

create table if not exists public.delegation_facts (
  period_id            public.stable_key not null references public.reporting_periods(period_id),
  delegation_status_id public.stable_key references public.delegation_statuses(delegation_status_id),
  delegation_type_id   public.stable_key references public.delegation_types(delegation_type_id),
  ben_cat_id           public.stable_key references public.beneficiary_categories(ben_cat_id),
  source_id            public.stable_key references public.data_sources(source_id),
  user_count           bigint check (user_count is null or user_count >= 0),
  delegation_count     bigint check (delegation_count is null or delegation_count >= 0),
  share_ratio          public.share_ratio,
  publication_status   public.publication_status not null default 'draft',
  is_demo              boolean not null default false,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now(),
  unique nulls not distinct
    (period_id, delegation_status_id, delegation_type_id, ben_cat_id, source_id),
  check (user_count is not null or delegation_count is not null or share_ratio is not null)
);

create table if not exists public.license_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  license_type_id    public.stable_key references public.license_types(license_type_id),
  sector_id          public.stable_key references public.license_sectors(sector_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  source_id          public.stable_key references public.data_sources(source_id),
  license_count      bigint check (license_count is null or license_count >= 0),
  user_count         bigint check (user_count is null or user_count >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, license_type_id, sector_id, service_id, source_id),
  check (license_count is not null or user_count is not null or share_ratio is not null)
);

create table if not exists public.return_rejection_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  reason_id          public.stable_key not null references public.return_rejection_reasons(reason_id) on delete cascade,
  source_id          public.stable_key references public.data_sources(source_id),
  occurrence_count   bigint not null check (occurrence_count >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, reason_id, source_id)
);
create index if not exists return_rejection_service_idx
  on public.return_rejection_facts (service_id, period_id);

create table if not exists public.problem_field_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  field_id           public.stable_key not null references public.problem_fields(field_id) on delete cascade,
  source_id          public.stable_key references public.data_sources(source_id),
  occurrence_count   bigint check (occurrence_count is null or occurrence_count >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, field_id, source_id)
);

-- Hotjar: geography and technology breakdowns (visits / bounce / share).
create table if not exists public.hotjar_geo_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  location_id        public.stable_key not null references public.geo_locations(location_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  channel_id         public.stable_key references public.channels(channel_id),
  source_id          public.stable_key references public.data_sources(source_id),
  visits             bigint check (visits is null or visits >= 0),
  bounce_rate_pct    public.pct_value,
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, location_id, service_id, channel_id, source_id),
  check (visits is not null or share_ratio is not null)
);

create table if not exists public.hotjar_tech_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  tech_id            public.stable_key not null references public.tech_items(tech_id),
  channel_id         public.stable_key references public.channels(channel_id),  -- null = all channels
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  source_id          public.stable_key references public.data_sources(source_id),
  visits             bigint check (visits is null or visits >= 0),
  share_pct          public.pct_value,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, tech_id, channel_id, service_id, source_id),
  check (visits is not null or share_pct is not null)
);

-- Hotjar journeys: completed vs incomplete funnel per service and period.
create table if not exists public.hotjar_journeys (
  journey_id           public.stable_key primary key,  -- e.g. apiary_ind-completed-2026-ytd-09
  period_id            public.stable_key not null references public.reporting_periods(period_id),
  service_id           public.stable_key not null references public.services(service_id) on delete cascade,
  outcome              text not null check (outcome in ('completed','incomplete')),
  source_id            public.stable_key references public.data_sources(source_id),
  beneficiaries_count  bigint check (beneficiaries_count is null or beneficiaries_count >= 0),
  journey_count        bigint check (journey_count is null or journey_count >= 0),
  usage_count          bigint check (usage_count is null or usage_count >= 0),
  requests_count       bigint check (requests_count is null or requests_count >= 0),
  total_seconds        numeric(12,2) check (total_seconds is null or total_seconds >= 0),
  total_text_ar        text not null default '',
  total_text_en        text not null default '',
  challenge_step_label_ar text not null default '',
  challenge_step_label_en text not null default '',
  dropoff_step_label_ar   text not null default '',
  dropoff_step_label_en   text not null default '',
  detail_ar            text not null default '',
  detail_en            text not null default '',
  publication_status   public.publication_status not null default 'draft',
  is_demo              boolean not null default false,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, outcome, source_id)
);
create index if not exists hotjar_journeys_service_idx
  on public.hotjar_journeys (service_id, period_id, outcome);

create table if not exists public.hotjar_journey_steps (
  journey_id         public.stable_key not null references public.hotjar_journeys(journey_id) on delete cascade,
  step_order         integer not null check (step_order > 0),
  step_id            public.stable_key not null,
  label_ar           text not null,
  label_en           text not null,
  avg_seconds        numeric(12,2) check (avg_seconds is null or avg_seconds >= 0),
  beneficiaries_count bigint check (beneficiaries_count is null or beneficiaries_count >= 0),
  dropoff_count      bigint check (dropoff_count is null or dropoff_count >= 0),
  is_challenge_step  boolean not null default false,
  is_dropoff_point   boolean not null default false,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  primary key (journey_id, step_order),
  unique (journey_id, step_id)
);

-- Lucidya: sentiment per service and/or interest topic.
create table if not exists public.lucidya_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  topic_id           public.stable_key references public.lucidya_topics(topic_id) on delete cascade,
  sentiment          text check (sentiment is null or sentiment in ('positive','negative','neutral')),
  source_id          public.stable_key references public.data_sources(source_id),
  post_count         bigint check (post_count is null or post_count >= 0),
  interaction_count  bigint check (interaction_count is null or interaction_count >= 0),
  share_pct          public.pct_value,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, topic_id, sentiment, source_id),
  check (service_id is not null or topic_id is not null),
  check (post_count is not null or interaction_count is not null or share_pct is not null)
);

create table if not exists public.complaint_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  cause_id           public.stable_key references public.complaint_causes(cause_id) on delete cascade,
  channel_id         public.stable_key references public.channels(channel_id),
  status_id          public.stable_key,  -- complaint status vocabulary, not request status
  source_id          public.stable_key references public.data_sources(source_id),
  complaint_count    bigint not null check (complaint_count >= 0),
  sla_met_count      bigint check (sla_met_count is null or sla_met_count >= 0),
  avg_resolution_hours numeric(12,2) check (avg_resolution_hours is null or avg_resolution_hours >= 0),
  share_ratio        public.share_ratio,
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, cause_id, channel_id, status_id, source_id),
  check (sla_met_count is null or sla_met_count <= complaint_count)
);
create index if not exists complaint_facts_service_idx
  on public.complaint_facts (service_id, period_id);

create table if not exists public.rating_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  channel_id         public.stable_key references public.channels(channel_id),
  source_id          public.stable_key references public.data_sources(source_id),
  avg_rating         numeric(4,2) not null check (avg_rating >= 0 and avg_rating <= 5),
  rating_count       bigint check (rating_count is null or rating_count >= 0),
  distribution       jsonb not null default '{}'::jsonb,  -- {"1":n,...,"5":n}
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, service_id, channel_id, source_id),
  check (jsonb_typeof(distribution) = 'object')
);

create table if not exists public.survey_facts (
  period_id          public.stable_key not null references public.reporting_periods(period_id),
  survey_id          public.stable_key not null references public.surveys(survey_id) on delete cascade,
  service_id         public.stable_key references public.services(service_id) on delete cascade,
  source_id          public.stable_key references public.data_sources(source_id),
  interaction_count  bigint not null default 0 check (interaction_count >= 0),
  response_count     bigint check (response_count is null or response_count >= 0),
  avg_satisfaction   numeric(4,2) check (avg_satisfaction is null or (avg_satisfaction >= 0 and avg_satisfaction <= 5)),
  publication_status public.publication_status not null default 'draft',
  is_demo            boolean not null default false,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique nulls not distinct (period_id, survey_id, service_id, source_id)
);

-- Source synchronisation runs (integration health; no payloads, no secrets).
create table if not exists public.source_sync_runs (
  sync_run_id        uuid primary key default gen_random_uuid(),
  source_id          public.stable_key references public.data_sources(source_id),
  integration_id     public.stable_key references public.integrations(integration_id),
  status             text not null check (status in ('running','succeeded','failed','partial')),
  started_at         timestamptz not null default now(),
  finished_at        timestamptz,
  records_read       bigint check (records_read is null or records_read >= 0),
  records_written    bigint check (records_written is null or records_written >= 0),
  error_summary      text not null default '',
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  check (finished_at is null or finished_at >= started_at),
  check (source_id is not null or integration_id is not null)
);
create index if not exists source_sync_runs_source_idx
  on public.source_sync_runs (source_id, started_at desc);

-- ============================================================================
-- 6) STAGING / IMPORT / AUDIT
--    staging.* is never exposed to anon/authenticated (see grants below).
--    Excel/CSV files land as raw rows, are validated, then upserted into
--    public fact/reference tables by service_role or an admin RPC.
-- ============================================================================

create table if not exists staging.import_batches (
  batch_id        uuid primary key default gen_random_uuid(),
  source_id       public.stable_key references public.data_sources(source_id),
  period_id       public.stable_key references public.reporting_periods(period_id),
  file_name       text not null default '',
  file_sha256     text check (file_sha256 is null or file_sha256 ~ '^[0-9a-f]{64}$'),
  sheet_name      text not null default '',
  target_table    text not null default '',   -- e.g. service_period_metrics
  status          text not null default 'uploaded'
                  check (status in ('uploaded','validating','validated','loading',
                                    'loaded','published','failed','rejected')),
  rows_total      integer not null default 0 check (rows_total >= 0),
  rows_valid      integer not null default 0 check (rows_valid >= 0),
  rows_invalid    integer not null default 0 check (rows_invalid >= 0),
  rows_loaded     integer not null default 0 check (rows_loaded >= 0),
  is_demo         boolean not null default false,
  created_by      uuid references public.profiles(id) on delete set null,
  started_at      timestamptz not null default now(),
  finished_at     timestamptz,
  error_summary   text not null default '',
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  check (rows_valid + rows_invalid <= rows_total or rows_total = 0),
  check (finished_at is null or finished_at >= started_at)
);
create index if not exists import_batches_status_idx
  on staging.import_batches (status, created_at desc);

create table if not exists staging.raw_import_rows (
  batch_id          uuid not null references staging.import_batches(batch_id) on delete cascade,
  row_number        integer not null check (row_number > 0),
  sheet_name        text not null default '',
  payload           jsonb not null,          -- original Excel row, keys = headers
  row_sha256        text check (row_sha256 is null or row_sha256 ~ '^[0-9a-f]{64}$'),
  validation_status text not null default 'pending'
                    check (validation_status in ('pending','valid','invalid','loaded','skipped')),
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  primary key (batch_id, row_number, sheet_name),
  check (jsonb_typeof(payload) = 'object')
);
create index if not exists raw_import_rows_status_idx
  on staging.raw_import_rows (batch_id, validation_status);

create table if not exists staging.import_errors (
  error_id     bigint generated always as identity primary key,
  batch_id     uuid not null references staging.import_batches(batch_id) on delete cascade,
  row_number   integer check (row_number is null or row_number > 0),
  sheet_name   text not null default '',
  column_name  text not null default '',
  error_code   text not null,                -- e.g. unknown_service_id, negative_count
  severity     text not null default 'error' check (severity in ('error','warning')),
  message_ar   text not null default '',
  message_en   text not null default '',
  raw_value    text,
  created_at   timestamptz not null default now()
);
create index if not exists import_errors_batch_idx
  on staging.import_errors (batch_id, severity);

-- Audit trail. Readable only with audit.read; written by triggers (actor =
-- auth.uid()) or service_role. before/after must never contain credentials:
-- audited tables hold no secrets by design.
create table if not exists public.audit_log (
  audit_id     uuid primary key default gen_random_uuid(),
  actor_id     uuid references public.profiles(id) on delete set null,
  action       text not null,                -- insert/update/delete/publish/import/...
  entity_table text not null,
  entity_id    text not null default '',
  batch_id     uuid,                         -- staging.import_batches.batch_id (no FK: private schema)
  before_data  jsonb,
  after_data   jsonb,
  reason       text not null default '',
  created_at   timestamptz not null default now()
);
create index if not exists audit_log_entity_idx
  on public.audit_log (entity_table, entity_id, created_at desc);
create index if not exists audit_log_actor_idx
  on public.audit_log (actor_id, created_at desc);

-- ============================================================================
-- 7) updated_at + audit triggers
-- ============================================================================

create or replace function public.set_updated_at()
returns trigger language plpgsql set search_path = public as $$
begin
  new.updated_at := now();
  return new;
end $$;

-- Attach set_updated_at to every public/staging table that has updated_at.
do $$
declare r record;
begin
  for r in
    select table_schema, table_name
    from information_schema.columns
    where column_name = 'updated_at'
      and table_schema in ('public','staging')
  loop
    execute format('drop trigger if exists trg_set_updated_at on %I.%I',
                   r.table_schema, r.table_name);
    execute format(
      'create trigger trg_set_updated_at before update on %I.%I
         for each row execute function public.set_updated_at()',
      r.table_schema, r.table_name);
  end loop;
end $$;

create or replace function public.audit_row_change()
returns trigger language plpgsql security definer set search_path = public as $$
declare
  v_entity_id text;
begin
  v_entity_id := coalesce(
    (case when tg_op = 'DELETE' then to_jsonb(old) else to_jsonb(new) end)
      ->> coalesce(tg_argv[0], 'id'), '');
  insert into public.audit_log (actor_id, action, entity_table, entity_id,
                                before_data, after_data)
  values (
    auth.uid(),
    lower(tg_op),
    tg_table_schema || '.' || tg_table_name,
    v_entity_id,
    case when tg_op in ('UPDATE','DELETE') then to_jsonb(old) end,
    case when tg_op in ('INSERT','UPDATE') then to_jsonb(new) end
  );
  return case when tg_op = 'DELETE' then old else new end;
end $$;

-- Audit the tables an admin edits by hand. Bulk fact loads are audited at
-- batch level (import_batches + an explicit audit_log row by the loader),
-- not row by row, to avoid flooding the log.
do $$
declare
  t text;
  id_col text;
begin
  foreach t in array array[
    'services','filters','filter_options','dashboard_fields',
    'field_filter_applicability','content_sections','content_cards',
    'content_items','content_blocks','ui_texts','theme_settings',
    'platform_params','data_sources','integrations','profiles',
    'profile_roles','role_permissions','profile_permissions',
    'content_snapshots'
  ] loop
    id_col := case t
      when 'services' then 'service_id'
      when 'filters' then 'filter_id'
      when 'filter_options' then 'option_id'
      when 'dashboard_fields' then 'field_id'
      when 'field_filter_applicability' then 'field_id'
      when 'content_sections' then 'section_id'
      when 'content_cards' then 'card_id'
      when 'content_items' then 'item_id'
      when 'content_blocks' then 'block_id'
      when 'ui_texts' then 'text_key'
      when 'theme_settings' then 'setting_key'
      when 'platform_params' then 'param_id'
      when 'data_sources' then 'source_id'
      when 'integrations' then 'integration_id'
      when 'content_snapshots' then 'snapshot_id'
      else 'id'
    end;
    execute format('drop trigger if exists trg_audit on public.%I', t);
    execute format(
      'create trigger trg_audit after insert or update or delete on public.%I
         for each row execute function public.audit_row_change(%L)', t, id_col);
  end loop;
end $$;

-- ============================================================================
-- 8) CONVENIENCE VIEWS (security_invoker: caller's RLS still applies)
-- ============================================================================

create or replace view public.published_services
  with (security_invoker = true) as
select s.*, c.name_ar as category_ar, c.name_en as category_en,
       m.name_ar as main_class_ar, m.name_en as main_class_en,
       sc.name_ar as sub_class_ar, sc.name_en as sub_class_en
from public.services s
left join public.service_categories c  on c.category_id = s.category_id
left join public.service_main_classes m on m.main_class_id = s.main_class_id
left join public.service_sub_classes sc on sc.sub_class_id = s.sub_class_id
where s.publication_status = 'published' and not s.is_hidden;

create or replace view public.service_metrics_current
  with (security_invoker = true) as
select m.*, s.name_ar as service_ar, s.name_en as service_en,
       s.category_id, s.main_class_id, s.sub_class_id
from public.service_period_metrics m
join public.services s on s.service_id = m.service_id
join public.reporting_periods p on p.period_id = m.period_id and p.is_current
where m.publication_status = 'published';

create or replace view public.request_status_totals
  with (security_invoker = true) as
select f.period_id, f.status_id, st.name_ar, st.name_en,
       sum(f.request_count) as request_count
from public.request_facts f
left join public.request_statuses st on st.status_id = f.status_id
where f.publication_status = 'published'
  and f.service_id is null and f.channel_id is null
  and f.ben_cat_id is null and f.residency_id is null and f.gender_id is null
  and f.special_group_id is null and f.age_group_id is null
  and f.nationality_id is null
group by f.period_id, f.status_id, st.name_ar, st.name_en;

-- ============================================================================
-- 9) ROW LEVEL SECURITY + GRANTS
--    * anon/authenticated SELECT: published & non-hidden rows only.
--    * authenticated writes: explicit permission per area (see seed roles).
--    * service_role bypasses RLS (server only; never ship its key to Vercel
--      client code / NEXT_PUBLIC_* variables).
--    * staging.*: RLS on, zero policies, zero grants to anon/authenticated.
-- ============================================================================

-- 9a. Enable RLS everywhere.
do $$
declare r record;
begin
  for r in
    select schemaname, tablename from pg_tables
    where schemaname in ('public','staging')
  loop
    execute format('alter table %I.%I enable row level security',
                   r.schemaname, r.tablename);
  end loop;
end $$;

-- 9b. Public-read + admin-write policies for reference/content/fact tables.
--     Tables with is_hidden get the hidden check; fact tables do not have it.
do $$
declare
  t text;
  write_perm text;
  read_expr text;
begin
  foreach t in array array[
    -- reference (data.write)
    'data_sources','reporting_periods','service_categories','service_main_classes',
    'service_sub_classes','services','channels','request_statuses',
    'beneficiary_categories','residency_types','gender_types','special_groups',
    'age_groups','nationalities','delegation_statuses','delegation_types',
    'license_types','license_sectors','geo_locations','tech_items',
    'return_rejection_reasons','problem_fields','complaint_causes',
    'lucidya_topics','surveys','integrations','under_analysis_services',
    -- filters & fields (filters.write / content.write)
    'filters','filter_options','dashboard_fields','field_filter_applicability',
    'field_data_sources','section_data_sources',
    -- content/display (content.write)
    'content_sections','content_cards','content_items','content_blocks',
    'ui_texts','theme_settings','platform_params','table_column_definitions',
    -- facts (data.write)
    'kpi_facts','service_period_metrics','request_facts','request_trend_points',
    'beneficiary_facts','delegation_facts','license_facts',
    'return_rejection_facts','problem_field_facts','hotjar_geo_facts',
    'hotjar_tech_facts','hotjar_journeys','hotjar_journey_steps',
    'lucidya_facts','complaint_facts','rating_facts','survey_facts'
  ] loop
    write_perm := case
      when t in ('filters','filter_options','field_filter_applicability')
        then 'filters.write'
      when t in ('content_sections','content_cards','content_items',
                 'content_blocks','ui_texts','theme_settings',
                 'dashboard_fields','field_data_sources','section_data_sources',
                 'table_column_definitions')
        then 'content.write'
      else 'data.write'
    end;
    read_expr := case
      when exists (select 1 from information_schema.columns c
                   where c.table_schema = 'public' and c.table_name = t
                     and c.column_name = 'is_hidden')
        then 'publication_status = ''published'' and not is_hidden'
      else 'publication_status = ''published'''
    end;

    execute format('drop policy if exists %I on public.%I', t || '_public_read', t);
    execute format(
      'create policy %I on public.%I for select to anon, authenticated
         using (%s or public.has_permission(%L))',
      t || '_public_read', t, read_expr, write_perm);

    execute format('drop policy if exists %I on public.%I', t || '_admin_write', t);
    execute format(
      'create policy %I on public.%I for all to authenticated
         using (public.has_permission(%L))
         with check (public.has_permission(%L))',
      t || '_admin_write', t, write_perm, write_perm);
  end loop;
end $$;

-- 9c. Identity tables: self-service read, identity.manage for administration.
drop policy if exists profiles_self_read on public.profiles;
create policy profiles_self_read on public.profiles
  for select to authenticated
  using (id = auth.uid() or public.has_permission('identity.manage'));

drop policy if exists profiles_self_update on public.profiles;
create policy profiles_self_update on public.profiles
  for update to authenticated
  using (id = auth.uid() or public.has_permission('identity.manage'))
  with check (id = auth.uid() or public.has_permission('identity.manage'));

drop policy if exists profiles_admin_insert on public.profiles;
create policy profiles_admin_insert on public.profiles
  for insert to authenticated
  with check (public.has_permission('identity.manage'));

drop policy if exists profiles_admin_delete on public.profiles;
create policy profiles_admin_delete on public.profiles
  for delete to authenticated
  using (public.has_permission('identity.manage'));

-- Roles/permissions catalogues are readable by signed-in users (the admin UI
-- needs labels); grants tables only by identity managers or the owner.
do $$
declare t text;
begin
  foreach t in array array['roles','permissions'] loop
    execute format('drop policy if exists %I on public.%I', t || '_auth_read', t);
    execute format(
      'create policy %I on public.%I for select to authenticated using (true)',
      t || '_auth_read', t);
    execute format('drop policy if exists %I on public.%I', t || '_admin_write', t);
    execute format(
      'create policy %I on public.%I for all to authenticated
         using (public.has_permission(''identity.manage''))
         with check (public.has_permission(''identity.manage''))',
      t || '_admin_write', t);
  end loop;

  foreach t in array array['profile_roles','role_permissions','profile_permissions'] loop
    execute format('drop policy if exists %I on public.%I', t || '_read', t);
    execute format(
      'create policy %I on public.%I for select to authenticated
         using (public.has_permission(''identity.manage'')
                or %s)',
      t || '_read', t,
      case when t = 'role_permissions' then 'true'
           else 'profile_id = auth.uid()' end);
    execute format('drop policy if exists %I on public.%I', t || '_admin_write', t);
    execute format(
      'create policy %I on public.%I for all to authenticated
         using (public.has_permission(''identity.manage''))
         with check (public.has_permission(''identity.manage''))',
      t || '_admin_write', t);
  end loop;
end $$;

-- 9d. Snapshots, sync runs, audit: admin-only, never public.
drop policy if exists content_snapshots_admin on public.content_snapshots;
create policy content_snapshots_admin on public.content_snapshots
  for all to authenticated
  using (public.has_permission('content.write'))
  with check (public.has_permission('content.write'));

drop policy if exists source_sync_runs_admin on public.source_sync_runs;
create policy source_sync_runs_admin on public.source_sync_runs
  for all to authenticated
  using (public.has_permission('data.write'))
  with check (public.has_permission('data.write'));

drop policy if exists audit_log_read on public.audit_log;
create policy audit_log_read on public.audit_log
  for select to authenticated
  using (public.has_permission('audit.read'));

-- Direct inserts only as oneself (audit triggers run as definer and are not
-- subject to this); nobody may update or delete audit rows via the API.
drop policy if exists audit_log_insert_self on public.audit_log;
create policy audit_log_insert_self on public.audit_log
  for insert to authenticated
  with check (actor_id = auth.uid());

-- 9e. Grants. RLS decides row visibility; grants only open the door.
revoke all on all tables in schema public from anon, authenticated;
revoke all on all tables in schema staging from anon, authenticated;
revoke all on schema staging from anon, authenticated;

grant usage on schema public to anon, authenticated;
grant select on all tables in schema public to anon, authenticated;
grant insert, update, delete on all tables in schema public to authenticated;
grant select on public.published_services,
                public.service_metrics_current,
                public.request_status_totals to anon, authenticated;
grant execute on function public.has_permission(text),
                          public.is_admin() to anon, authenticated;

-- Future tables created by later migrations inherit the same baseline.
alter default privileges in schema public
  grant select on tables to anon, authenticated;
alter default privileges in schema public
  grant insert, update, delete on tables to authenticated;

comment on schema staging is
  'Private import staging. Not exposed via PostgREST; service_role / SQL only.';

commit;

-- ============================================================================
-- End of schema.sql — next: seed.sql (demo data), then create the first
-- Supabase Auth user and grant super_admin (see database/README.md §9).
-- ============================================================================
